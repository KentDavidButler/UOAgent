"""
Gump AI Responder
Integrates the AI agent with the gump system so the agent can read
dialog boxes and decide how to respond to them.

Two modes:
  1. Rule-based (fast): handles known gump patterns immediately
     - Resurrection menus → click Resurrect
     - "Are you sure?" confirmations → click OK
     - Vendor context menus → route to buy/sell
     - Skill training menus → click the skill to train
     - Context menus (right-click) → select best option

  2. AI-delegated (slow): sends unknown gumps to the LLM with gump
     context injected into the prompt, and maps the response to a
     gump_response action.

The responder is called from the game loop _tick when a gump is open.
"""

import logging
from typing import Any, Dict, List, Optional

from game.gumps import Gump, GumpManager, GumpButton
from game.journal import Journal, JournalCategory

logger = logging.getLogger("uo.gump_ai")


# ---------------------------------------------------------------------------
# Known gump patterns (rule-based)
# ---------------------------------------------------------------------------

class GumpPattern:
    """A named pattern that matches a gump and produces an action."""

    def __init__(self, name: str):
        self.name = name

    def matches(self, gump: Gump) -> bool:
        raise NotImplementedError

    def respond(self, gump: Gump, state) -> Optional[Dict]:
        raise NotImplementedError


class ResurrectionPattern(GumpPattern):
    """Handles resurrection offer gumps."""

    KEYWORDS = {"resurrect", "resurrection", "self resurrection"}

    def __init__(self):
        super().__init__("Resurrection")

    def matches(self, gump: Gump) -> bool:
        text = gump.all_text().lower()
        return any(kw in text for kw in self.KEYWORDS)

    def respond(self, gump: Gump, state) -> Optional[Dict]:
        if not state.player.is_dead:
            return None   # Don't resurrect if not dead
        b = gump.find_button_by_label("Resurrect")
        if not b:
            # Try button ID 1 (standard resurrection gump)
            b = gump.button(1)
        if b:
            return {
                "action":    "gump_response",
                "serial":    gump.serial,
                "gump_id":   gump.gump_id,
                "button_id": b.button_id,
            }
        return None


class ConfirmationPattern(GumpPattern):
    """Handles Yes/No and OK/Cancel confirmation dialogs."""

    CONFIRM_LABELS = {"yes", "ok", "okay", "confirm", "accept", "agree"}
    DENY_LABELS    = {"no", "cancel", "decline", "reject", "deny"}

    def __init__(self, prefer_confirm: bool = True):
        super().__init__("Confirmation")
        self.prefer_confirm = prefer_confirm

    def matches(self, gump: Gump) -> bool:
        labels = {b.label.lower() for b in gump.buttons if b.label}
        has_confirm = bool(labels & self.CONFIRM_LABELS)
        has_deny    = bool(labels & self.DENY_LABELS)
        return has_confirm and has_deny

    def respond(self, gump: Gump, state) -> Optional[Dict]:
        target_labels = self.CONFIRM_LABELS if self.prefer_confirm else self.DENY_LABELS
        for b in gump.buttons:
            if b.label.lower() in target_labels:
                return {
                    "action":    "gump_response",
                    "serial":    gump.serial,
                    "gump_id":   gump.gump_id,
                    "button_id": b.button_id,
                }
        return None


class VendorContextPattern(GumpPattern):
    """Handles vendor right-click context menus."""

    def __init__(self):
        super().__init__("Vendor Context")

    def matches(self, gump: Gump) -> bool:
        text = gump.all_text().lower()
        return "vendor" in text or ("buy" in text and "sell" in text)

    def respond(self, gump: Gump, state) -> Optional[Dict]:
        # Prefer "Buy" over "Sell" as default
        b = gump.find_button_by_label("Buy")
        if not b:
            b = gump.find_button_by_label("Sell")
        if b:
            return {
                "action":    "gump_response",
                "serial":    gump.serial,
                "gump_id":   gump.gump_id,
                "button_id": b.button_id,
            }
        return None


class SkillTrainingPattern(GumpPattern):
    """Handles NPC skill training menus."""

    TRAIN_KEYWORDS = {"train", "learn", "teach"}

    def __init__(self, preferred_skills: List[str] = None):
        super().__init__("Skill Training")
        self.preferred_skills = [s.lower() for s in (preferred_skills or [])]

    def matches(self, gump: Gump) -> bool:
        text = gump.all_text().lower()
        return any(kw in text for kw in self.TRAIN_KEYWORDS)

    def respond(self, gump: Gump, state) -> Optional[Dict]:
        # Find a button matching a preferred skill
        for skill in self.preferred_skills:
            b = gump.find_button_by_label(skill)
            if b:
                return {
                    "action":    "gump_response",
                    "serial":    gump.serial,
                    "gump_id":   gump.gump_id,
                    "button_id": b.button_id,
                }
        # Otherwise close
        return {"action": "close_gump",
                "serial": gump.serial, "gump_id": gump.gump_id}


class CloseUnknownPattern(GumpPattern):
    """Fallback: close gumps we don't recognise after a delay."""

    def __init__(self, close_after_ticks: int = 3):
        super().__init__("Close Unknown")
        self._seen: Dict[int, int] = {}   # gump_id → tick count
        self.close_after = close_after_ticks

    def matches(self, gump: Gump) -> bool:
        return True   # matches anything as fallback

    def respond(self, gump: Gump, state) -> Optional[Dict]:
        gid = gump.gump_id
        self._seen[gid] = self._seen.get(gid, 0) + 1
        if self._seen[gid] >= self.close_after:
            self._seen.pop(gid, None)
            return {"action": "close_gump",
                    "serial": gump.serial, "gump_id": gump.gump_id}
        return None


# ---------------------------------------------------------------------------
# Gump AI Responder
# ---------------------------------------------------------------------------

class GumpAIResponder:
    """
    Processes open gumps each tick and returns an action dict or None.

    Priority order:
      1. Resurrection (urgent — player is dead)
      2. User-configured rule patterns
      3. AI delegation (if LLM available)
      4. Close unknown after N ticks
    """

    def __init__(self,
                 gump_manager: GumpManager,
                 journal: Optional[Journal] = None,
                 preferred_skills: List[str] = None,
                 use_ai_for_unknown: bool = True):
        self.gumps    = gump_manager
        self.journal  = journal
        self.use_ai   = use_ai_for_unknown
        self._ai_handled: set = set()   # gump_ids delegated to AI this session

        self._patterns: List[GumpPattern] = [
            ResurrectionPattern(),
            ConfirmationPattern(prefer_confirm=True),
            VendorContextPattern(),
            SkillTrainingPattern(preferred_skills or []),
        ]
        self._fallback = CloseUnknownPattern(close_after_ticks=4)

    def add_pattern(self, pattern: GumpPattern):
        self._patterns.insert(0, pattern)   # prepend for priority

    def evaluate(self, state) -> Optional[Dict]:
        """
        Called each tick. Returns an action dict if a gump needs handling,
        or None if nothing to do.
        """
        open_gumps = self.gumps.open_gumps
        if not open_gumps:
            return None

        # Process highest-priority gump first (resurrection takes precedence)
        for gump in open_gumps:
            # Check resurrection first regardless of order
            res_pattern = self._patterns[0]
            if isinstance(res_pattern, ResurrectionPattern):
                if res_pattern.matches(gump):
                    action = res_pattern.respond(gump, state)
                    if action:
                        self._log_response(gump, "Resurrection", action)
                        return action

        # Try all patterns on the first gump
        gump = open_gumps[0]
        for pattern in self._patterns:
            if isinstance(pattern, ResurrectionPattern):
                continue   # already handled above
            if pattern.matches(gump):
                action = pattern.respond(gump, state)
                if action:
                    self._log_response(gump, pattern.name, action)
                    return action

        # AI delegation note (the caller/bridge injects gump context automatically)
        if self.use_ai and gump.gump_id not in self._ai_handled:
            self._ai_handled.add(gump.gump_id)
            logger.debug(f"Delegating gump {hex(gump.gump_id)} to AI agent")
            if self.journal:
                self.journal.add(JournalCategory.SYSTEM,
                                 f"Open gump: {gump.all_text()[:100]}")
            # Return None — the AI will see the gump context in its next prompt
            return None

        # Fallback: close after N ticks
        action = self._fallback.respond(gump, state)
        if action:
            self._log_response(gump, "CloseUnknown", action)
        return action

    def _log_response(self, gump: Gump, pattern: str, action: Dict):
        logger.info(f"Gump responder [{pattern}]: {hex(gump.gump_id)} → "
                    f"button {action.get('button_id', '?')}")
        if self.journal:
            self.journal.add(JournalCategory.SYSTEM,
                             f"[Gump:{pattern}] {gump.all_text()[:60]}")

    def gump_context_for_agent(self) -> Optional[str]:
        """
        Return a compact string describing all open gumps for the AI prompt.
        Returns None if no gumps are open.
        """
        open_gumps = self.gumps.open_gumps
        if not open_gumps:
            return None

        lines = ["=== OPEN GUMPS (respond with gump_response action) ==="]
        for g in open_gumps:
            lines.append(f"  Gump {hex(g.gump_id)} serial={hex(g.serial)}")
            text = g.all_text()
            if text:
                lines.append(f"    Text: {text[:120]}")
            for b in g.buttons[:8]:
                if b.label:
                    lines.append(f"    [Button {b.button_id}] {b.label}")
            for c in g.checkboxes[:4]:
                state = "checked" if c.checked else "unchecked"
                lines.append(f"    [Checkbox {c.switch_id}] {state} — {c.label}")

        lines.append(
            '  Respond: {"action":"gump_response","serial":"0x...","gump_id":"0x...",'
            '"button_id":N}'
        )
        return "\n".join(lines)
