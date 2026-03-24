"""
AI Agent Bridge
Formats game state as a rich prompt, sends it to a locally running LLM
(via OpenAI-compatible API), and parses the response into commands.

Supports:
  - ollama  (http://localhost:11434/v1)
  - LM Studio (http://localhost:1234/v1)
  - Any OpenAI-compatible endpoint
"""

import json
import logging
import asyncio
try:
    import aiohttp
    _AIOHTTP = True
except ImportError:
    aiohttp = None  # type: ignore
    _AIOHTTP = False
from typing import Any, Dict, List, Optional, Tuple

from game.state import GameState
from client.packets import SPELLS

logger = logging.getLogger("uo.agent")

# ---------------------------------------------------------------------------
# System prompt injected once at start of every context window
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
You are an autonomous AI agent controlling a character in Ultima Online (UO), \
a classic MMORPG. Your job is to keep your character alive, defeat enemies, \
collect loot, and make smart decisions based on the game state you are given.

You will receive a JSON object describing the current game state each turn. \
Based on this information, you must respond with EXACTLY one JSON object \
representing the next action to take.

## Available actions

### Movement
{"action": "move", "direction": "<n|ne|e|se|s|sw|w|nw>"}
{"action": "run",  "direction": "<n|ne|e|se|s|sw|w|nw>"}

### Combat
{"action": "war_mode", "enabled": true}
{"action": "attack", "target_serial": "0x..."}
{"action": "attack_nearest"}   -- attack nearest evil/criminal mobile

### Spellcasting
{"action": "cast_spell", "spell": "<spell name or id>"}
{"action": "cast_spell", "spell": "heal"}
{"action": "cast_spell", "spell": "greater heal", "target_serial": "0x..."}
{"action": "cast_spell", "spell": "fireball", "target_serial": "0x..."}

### Equipment
{"action": "equip",   "item_serial": "0x..."}
{"action": "unequip", "layer": "<right hand|chest armor|helm|...>"}

### Looting
{"action": "loot_nearest"}   -- open nearest corpse and take everything
{"action": "open_corpse", "corpse_serial": "0x..."}

### Interaction
{"action": "use_item",  "item_serial": "0x..."}
{"action": "use_skill", "skill": "<skill name>"}
{"action": "say",  "text": "..."}
{"action": "open_backpack"}

### Navigation (pathfinding)
{"action": "navigate", "x": 1234, "y": 5678}  -- A* walk to tile coordinates

### Extended spell schools (Necromancy, Chivalry, Bushido, Ninjitsu, Spellweaving, Mysticism)
{"action": "cast_spell", "spell": "animate dead"}
{"action": "cast_spell", "spell": "greater heal", "target_serial": "0x..."}
{"action": "cast_spell", "spell": "confidence"}    -- Bushido self-buff
{"action": "cast_spell", "spell": "divine fury"}   -- Chivalry
{"action": "cast_spell", "spell": "animal form"}   -- Ninjitsu

## Decision rules
1. If you are DEAD: do nothing aggressive. Walk to the nearest healer.
2. If you are poisoned AND have cure/arch cure in your spellbook: cast Cure on yourself,
    or if your healing and anatomy are over 80% and you have bandages, use bandages on yourself
    or if you have cure/greater cure potions, drink one to try to cure yourself.
3. If hits < 30%: cast Heal or Greater Heal on yourself (target_serial = player serial)
    or if you have bandages try using bandages on yourself.
4. If enemies are attacking you and you are not in war mode: enable war mode first.
5. If mana < 20% and you are in combat: use Meditation skill if you have it.
6. After combat, check for nearby corpses and loot them.
7. Prefer targeted offensive spells (Fireball, Energy Bolt) in combat if Magery > 80.
8. Otherwise, engage with melee weapons already equipped.
9. Always respond with ONLY the JSON action object — no explanation, no markdown.
"""

# ---------------------------------------------------------------------------
# Agent bridge
# ---------------------------------------------------------------------------

class AgentBridge:
    """
    Connects to a local LLM and drives UO gameplay decisions.
    """

    def __init__(self,
                 api_base: str = "http://localhost:11434/v1",
                 model: str = "uo-assistant",
                 max_tokens: int = 256,
                 temperature: float = 0.2,
                 decision_interval: float = 2.0,
                 memory_system=None):
        self.api_base = api_base.rstrip("/")
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.decision_interval = decision_interval
        self.memory = memory_system   # optional MemorySystem reference
        self._session: Optional[aiohttp.ClientSession] = None
        self._history: List[Dict] = []
        self._max_history = 6

    async def start(self):
        if not _AIOHTTP:
            logger.warning("aiohttp not installed — agent bridge running in offline mode")
            return
        self._session = aiohttp.ClientSession()
        logger.info(f"Agent bridge started → {self.api_base} model={self.model}")

    async def stop(self):
        if self._session:
            await self._session.close()
            self._session = None

    # ------------------------------------------------------------------
    # State -> prompt
    # ------------------------------------------------------------------
    def _build_user_message(self, state: GameState,
                             memory_block: str = "") -> str:
        ctx = state.to_context_dict()
        lines = [
            "=== CURRENT GAME STATE ===",
            json.dumps(ctx, indent=2),
            "",
        ]

        # Inject memory (goals, facts, episode summary)
        if memory_block:
            lines.insert(0, memory_block)
            lines.insert(1, "")

        p = state.player
        # Alerts / urgency hints
        alerts = []
        if p.is_dead:
            alerts.append("⚠ YOU ARE DEAD. You cannot act. Wait for resurrection.")
        if p.is_poisoned:
            alerts.append("⚠ YOU ARE POISONED.")
        if p.hits_pct < 30:
            alerts.append(f"⚠ LOW HEALTH: {p.hits}/{p.max_hits}")
        if p.mana_pct < 20:
            alerts.append(f"⚠ LOW MANA: {p.mana}/{p.max_mana}")

        attackers = state.get_attackers()
        if attackers:
            names = ", ".join(m.name for m in attackers)
            alerts.append(f"⚠ YOU ARE BEING ATTACKED BY: {names}")

        corpses = state.get_nearby_corpses()
        if corpses and not attackers:
            alerts.append(f"ℹ Nearby corpse(s): {', '.join(c.name for c in corpses)}")

        if state.target_id is not None:
            alerts.append("ℹ A TARGET CURSOR IS PENDING — respond with action 'target'.")

        if alerts:
            lines.append("=== ALERTS ===")
            lines.extend(alerts)
            lines.append("")

        lines.append("Respond with ONLY a valid JSON action object.")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # LLM call
    # ------------------------------------------------------------------
    async def _call_llm(self, user_message: str) -> str:
        if not _AIOHTTP:
            logger.error("aiohttp not installed — cannot call LLM. Run: pip install aiohttp")
            return ""
        if not self._session:
            await self.start()

        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        # Append recent history
        for entry in self._history[-self._max_history:]:
            messages.append(entry)
        messages.append({"role": "user", "content": user_message})

        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }

        url = f"{self.api_base}/chat/completions"
        try:
            async with self._session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    logger.error(f"LLM API error {resp.status}: {text[:200]}")
                    return ""
                data = await resp.json()
                content = data["choices"][0]["message"]["content"]
                # Add to history
                self._history.append({"role": "user", "content": user_message})
                self._history.append({"role": "assistant", "content": content})
                if len(self._history) > self._max_history * 2:
                    self._history = self._history[-self._max_history * 2:]
                return content
        except asyncio.TimeoutError:
            logger.error("LLM request timed out")
            return ""
        except Exception as e:
            logger.error(f"LLM request failed: {e}")
            return ""

    # ------------------------------------------------------------------
    # Response parsing
    # ------------------------------------------------------------------
    def _parse_action(self, response: str) -> Optional[Dict[str, Any]]:
        """Extract a JSON action dict from the LLM response."""
        if not response.strip():
            return None

        # Strip markdown code fences if present
        text = response.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.startswith("```")]
            text = "\n".join(lines).strip()

        # Try to find JSON object
        start = text.find("{")
        end   = text.rfind("}") + 1
        if start == -1 or end == 0:
            logger.warning(f"No JSON found in LLM response: {text[:100]}")
            return None

        json_str = text[start:end]
        try:
            return json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.warning(f"JSON parse error: {e} — text: {json_str[:100]}")
            return None

    # ------------------------------------------------------------------
    # Public: get next action
    # ------------------------------------------------------------------
    async def get_action(self, state: GameState) -> Optional[Dict[str, Any]]:
        """
        Given the current game state, ask the LLM what to do next.
        Returns a command dict or None if the LLM couldn't decide.
        """
        # Build memory block (async — may trigger episode summarisation)
        memory_block = ""
        if self.memory:
            memory_block = await self.memory.build_memory_block()

        user_msg = self._build_user_message(state, memory_block)
        logger.debug("Querying LLM...")
        raw = await self._call_llm(user_msg)
        logger.debug(f"LLM raw response: {raw[:200]}")

        # Let memory system parse any embedded memory updates
        if self.memory and raw:
            self.memory.parse_agent_memory_updates(raw)

        action = self._parse_action(raw)
        if action:
            logger.info(f"Agent decided: {action}")
        else:
            logger.warning("Agent returned no valid action")
        return action

    # ------------------------------------------------------------------
    # Dead-player fallback action
    # ------------------------------------------------------------------
    @staticmethod
    def dead_player_action() -> Dict[str, Any]:
        """When the player is dead, return a safe no-op or help request."""
        return {"action": "say", "text": "Kal Ort Por"}
