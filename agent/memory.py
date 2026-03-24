"""
AI Memory Compressor
The LLM's context window fills up quickly when every tick sends a full game
state JSON. This module implements a multi-tier memory system:

  Tier 1 – Working memory (last N ticks, full fidelity, always included)
  Tier 2 – Episode summary  (AI-generated narrative of the last N minutes)
  Tier 3 – Session facts    (persistent facts: location of trainers, vendor
                             stock, dungeon layout, useful item serials, etc.)

The compressor also detects and removes redundant/repetitive entries from
the action history before they are sent to the LLM.

Additionally, it provides a GOALS system: the agent can set short-term goals
(e.g. "reach the dungeon entrance", "kill 10 orcs", "buy reagents") which
persist across ticks and are injected into every prompt.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("uo.memory")


# ---------------------------------------------------------------------------
# Goal tracking
# ---------------------------------------------------------------------------

@dataclass
class Goal:
    text:       str
    priority:   int   = 1          # 1=low … 5=critical
    created_at: float = field(default_factory=time.time)
    completed:  bool  = False
    deadline:   Optional[float] = None   # unix timestamp or None

    def is_expired(self) -> bool:
        if self.deadline and time.time() > self.deadline:
            return True
        return False

    def to_dict(self) -> dict:
        return {
            "goal":      self.text,
            "priority":  self.priority,
            "completed": self.completed,
        }


class GoalManager:
    def __init__(self):
        self._goals: List[Goal] = []

    def add(self, text: str, priority: int = 1,
            deadline_seconds: Optional[float] = None) -> Goal:
        deadline = time.time() + deadline_seconds if deadline_seconds else None
        g = Goal(text=text, priority=priority, deadline=deadline)
        self._goals.append(g)
        logger.info(f"Goal added [{priority}]: {text}")
        return g

    def complete(self, text: str):
        for g in self._goals:
            if g.text.lower() == text.lower():
                g.completed = True
                logger.info(f"Goal completed: {text}")

    def prune(self):
        """Remove completed and expired goals."""
        self._goals = [g for g in self._goals
                       if not g.completed and not g.is_expired()]

    def active(self) -> List[Goal]:
        self.prune()
        return sorted([g for g in self._goals if not g.completed],
                      key=lambda g: -g.priority)

    def to_prompt_block(self) -> str:
        goals = self.active()
        if not goals:
            return ""
        lines = ["=== CURRENT GOALS ==="]
        for g in goals:
            star = "★" * g.priority
            lines.append(f"  {star} {g.text}")
        return "\n".join(lines)

    def to_list(self) -> List[dict]:
        return [g.to_dict() for g in self.active()]


# ---------------------------------------------------------------------------
# Session fact store
# ---------------------------------------------------------------------------

class FactStore:
    """
    Key-value store for persistent session facts.
    The AI can set facts; they persist for the whole session and are
    injected into every prompt as a compact block.

    Examples:
      facts["healer_location"] = "(1000, 1200) — Britain Healer"
      facts["reagent_vendor"] = "(500, 600) — sells all reagents"
      facts["dungeon_entrance"] = "(2100, 1300) — Despise entrance"
    """

    def __init__(self):
        self._facts: Dict[str, str] = {}

    def set(self, key: str, value: str):
        self._facts[key] = value
        logger.debug(f"Fact set: {key} = {value}")

    def get(self, key: str, default: str = "") -> str:
        return self._facts.get(key, default)

    def delete(self, key: str):
        self._facts.pop(key, None)

    def clear(self):
        self._facts.clear()

    def to_prompt_block(self) -> str:
        if not self._facts:
            return ""
        lines = ["=== SESSION FACTS ==="]
        for k, v in self._facts.items():
            lines.append(f"  {k}: {v}")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return dict(self._facts)


# ---------------------------------------------------------------------------
# Action history deduplicator
# ---------------------------------------------------------------------------

def deduplicate_history(history: List[Dict]) -> List[Dict]:
    """
    Remove consecutive duplicate actions from LLM conversation history.
    E.g. 20 consecutive {"action": "wait"} entries → keep only 2.
    Also collapses repeated move sequences.
    """
    if not history:
        return history

    result = []
    run_action = None
    run_count  = 0
    MAX_RUN    = 2   # max consecutive identical actions to keep

    for entry in history:
        action = None
        if entry.get("role") == "user":
            # Try to extract the action from the game state message
            result.append(entry)
            continue
        if entry.get("role") == "assistant":
            content = entry.get("content", "")
            # Try to parse JSON action
            try:
                start = content.find("{")
                end   = content.rfind("}") + 1
                if start >= 0 and end > start:
                    action = json.loads(content[start:end]).get("action", "")
            except Exception:
                pass

        if action and action == run_action:
            run_count += 1
            if run_count <= MAX_RUN:
                result.append(entry)
        else:
            run_action = action
            run_count  = 1
            result.append(entry)

    return result


# ---------------------------------------------------------------------------
# Episode summariser
# ---------------------------------------------------------------------------

class EpisodeSummariser:
    """
    Every N ticks, calls the LLM to summarise what happened recently.
    The summary replaces the raw history in the context window, keeping
    the prompt compact.
    """

    def __init__(self, api_base: str, model: str,
                 summarise_every: int = 20,
                 max_summary_tokens: int = 300):
        self.api_base         = api_base.rstrip("/")
        self.model            = model
        self.summarise_every  = summarise_every
        self.max_summary_tokens = max_summary_tokens
        self._tick_count      = 0
        self._episode_summary = ""
        self._session         = None

    async def maybe_summarise(self, recent_decisions: List[dict]) -> str:
        """
        Called each tick. Every `summarise_every` ticks, generates a new
        episode summary. Returns the current summary (or empty string).
        """
        self._tick_count += 1
        if self._tick_count % self.summarise_every != 0:
            return self._episode_summary
        if not recent_decisions:
            return self._episode_summary

        try:
            summary = await self._call_summariser(recent_decisions)
            if summary:
                self._episode_summary = summary
                logger.info(f"Episode summary updated ({len(summary)} chars)")
        except Exception as e:
            logger.warning(f"Summariser error: {e}")

        return self._episode_summary

    async def _call_summariser(self, decisions: List[dict]) -> str:
        try:
            import aiohttp
        except ImportError:
            return ""

        prompt = (
            "Summarise the following recent UO game actions in 2–4 sentences. "
            "Focus on what happened: combat, loot, movement, spells cast. "
            "Be concise. Do not list every action — give the narrative gist.\n\n"
            + json.dumps(decisions[-30:], indent=1)
        )

        async with aiohttp.ClientSession() as session:
            resp = await session.post(
                f"{self.api_base}/chat/completions",
                json={
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": self.max_summary_tokens,
                    "temperature": 0.3,
                },
                timeout=aiohttp.ClientTimeout(total=15),
            )
            if resp.status != 200:
                return ""
            data = await resp.json()
            return data["choices"][0]["message"]["content"].strip()

    @property
    def summary(self) -> str:
        return self._episode_summary

    def reset(self):
        self._episode_summary = ""
        self._tick_count = 0


# ---------------------------------------------------------------------------
# Full memory system
# ---------------------------------------------------------------------------

class MemorySystem:
    """
    Aggregates goals, facts, episode summary, and action history
    into a compact context block injected into every AI prompt.
    """

    def __init__(self, api_base: str = "http://localhost:11434/v1",
                 model: str = "mistral",
                 summarise_every: int = 20):
        self.goals     = GoalManager()
        self.facts     = FactStore()
        self.summariser = EpisodeSummariser(
            api_base=api_base,
            model=model,
            summarise_every=summarise_every,
        )
        self._decision_log: List[dict] = []
        self._max_log = 200

    def record_decision(self, action: dict, result: str, success: bool):
        self._decision_log.append({
            "t":       round(time.time()),
            "action":  action.get("action", ""),
            "detail":  str(action),
            "result":  result,
            "ok":      success,
        })
        if len(self._decision_log) > self._max_log:
            self._decision_log.pop(0)

    async def build_memory_block(self) -> str:
        """
        Returns a compact string block to prepend to the AI prompt.
        """
        parts = []

        # Goals
        goals_block = self.goals.to_prompt_block()
        if goals_block:
            parts.append(goals_block)

        # Persistent facts
        facts_block = self.facts.to_prompt_block()
        if facts_block:
            parts.append(facts_block)

        # Episode summary
        summary = await self.summariser.maybe_summarise(self._decision_log)
        if summary:
            parts.append(f"=== RECENT EPISODE SUMMARY ===\n  {summary}")

        return "\n\n".join(parts)

    def parse_agent_memory_updates(self, response: str):
        """
        Optionally allow the agent to embed memory updates in its response.
        Format (in a comment block, ignored by executor):
          // set_fact healer_location (1000, 1200) Britain
          // add_goal Kill 10 orcs priority=2
          // complete_goal Reach the dungeon
        """
        for line in response.split("\n"):
            line = line.strip()
            if line.startswith("// set_fact "):
                parts = line[12:].split(maxsplit=1)
                if len(parts) == 2:
                    self.facts.set(parts[0], parts[1])
            elif line.startswith("// add_goal "):
                rest = line[12:]
                priority = 1
                if "priority=" in rest:
                    try:
                        p_str = rest.split("priority=")[1].split()[0]
                        priority = int(p_str)
                        rest = rest.replace(f"priority={p_str}", "").strip()
                    except Exception:
                        pass
                self.goals.add(rest.strip(), priority=priority)
            elif line.startswith("// complete_goal "):
                self.goals.complete(line[17:].strip())

    @property
    def recent_decisions(self) -> List[dict]:
        return self._decision_log[-50:]
