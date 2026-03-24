"""
Speech Pattern Responder
Monitors the journal for in-game speech and triggers automatic responses
to well-known NPC dialog patterns.

Patterns handled:
  - Healer resurrection offer ("I can restore your life")
  - Bank / guard speech ("thou art a criminal")
  - Quest NPC greetings (configurable keyword→response table)
  - Other player requests ("help", "heal me", "trade?")
  - Vendor greetings ("what dost thou seek?")

Each pattern is a (speaker_filter, text_regex, response) tuple.
Responses can be:
  - A string to say in reply
  - An action dict
  - A callable(speaker, text, state) → str|dict|None
"""

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Pattern, Union

from utils.plugins import BasePlugin
from game.journal import Journal, JournalCategory

logger = logging.getLogger("uo.speech")

Response = Union[str, Dict[str, Any], Callable]


# ---------------------------------------------------------------------------
# Pattern definition
# ---------------------------------------------------------------------------

@dataclass
class SpeechPattern:
    name:           str
    text_pattern:   str               # regex matched against speech text
    response:       Response          # str, action dict, or callable
    speaker_filter: Optional[str] = None   # regex for speaker name (None=any)
    cooldown:       float = 5.0        # seconds before same pattern fires again
    max_range:      int   = 10         # tiles — only respond if speaker is close
    _last_fired:    float = field(default=0.0, init=False, repr=False)
    _compiled:      Optional[re.Pattern] = field(default=None, init=False, repr=False)
    _compiled_spkr: Optional[re.Pattern] = field(default=None, init=False, repr=False)

    def __post_init__(self):
        self._compiled = re.compile(self.text_pattern, re.IGNORECASE)
        if self.speaker_filter:
            self._compiled_spkr = re.compile(self.speaker_filter, re.IGNORECASE)

    def matches(self, speaker: str, text: str) -> bool:
        if self._compiled_spkr and not self._compiled_spkr.search(speaker):
            return False
        return bool(self._compiled.search(text))

    def on_cooldown(self) -> bool:
        return time.time() - self._last_fired < self.cooldown

    def fire(self, speaker: str, text: str, state) -> Optional[Any]:
        self._last_fired = time.time()
        if callable(self.response):
            return self.response(speaker, text, state)
        return self.response


# ---------------------------------------------------------------------------
# Built-in patterns
# ---------------------------------------------------------------------------

def _build_builtin_patterns() -> List[SpeechPattern]:
    return [
        # Healer offers resurrection
        SpeechPattern(
            name="Healer Resurrect Offer",
            text_pattern=r"(restore thy life|resurrect|i can heal thee)",
            response={"action": "say", "text": "Please resurrect me!"},
            cooldown=30.0,
        ),
        # Guards yell halt
        SpeechPattern(
            name="Guard Halt",
            text_pattern=r"\bhalt\b",
            speaker_filter=r"guard|watchman|militia",
            response={"action": "say", "text": "I yield!"},
            cooldown=15.0,
        ),
        # Banker
        SpeechPattern(
            name="Banker Balance",
            text_pattern=r"balance|account",
            speaker_filter=r"banker|teller",
            response={"action": "say", "text": "balance"},
            cooldown=10.0,
        ),
        # Another player asks for help
        SpeechPattern(
            name="Player Help Request",
            text_pattern=r"\bhelp\b|\bheal me\b",
            response=lambda spk, txt, st: (
                {"action": "cast_spell", "spell": "heal",
                 "target_serial": _find_speaker_serial(spk, st)}
                if _find_speaker_serial(spk, st) and
                   st.spellbook and st.spellbook.has_spell(4)
                else None
            ),
            cooldown=10.0,
            max_range=5,
        ),
        # Vendor greeting
        SpeechPattern(
            name="Vendor Greeting",
            text_pattern=r"(what dost thou seek|browse my wares|hello travell|what can i do)",
            response={"action": "double_click", "serial": "self"},   # open vendor
            cooldown=20.0,
        ),
        # Generic NPC farewell — dismiss
        SpeechPattern(
            name="NPC Farewell Ack",
            text_pattern=r"\bfare\s*well\b|\bsafe travels\b|\bgoodbye\b",
            response={"action": "say", "text": "Farewell!"},
            cooldown=30.0,
        ),
    ]


def _find_speaker_serial(name: str, state) -> Optional[int]:
    """Find the serial of a mobile by name."""
    nl = name.lower()
    for mob in state.mobiles.values():
        if mob.name.lower() == nl:
            return mob.serial
    return None


# ---------------------------------------------------------------------------
# Responder
# ---------------------------------------------------------------------------

class SpeechResponder:
    """
    Checks incoming speech against registered patterns and queues responses.
    Call check(speaker, text, state) each time a speech event arrives.
    """

    def __init__(self, journal: Optional[Journal] = None):
        self.journal  = journal
        self._patterns: List[SpeechPattern] = _build_builtin_patterns()
        self._pending: List[Dict] = []   # queued action dicts

    def add_pattern(self, pattern: SpeechPattern):
        self._patterns.append(pattern)

    def add_simple(self, text_regex: str, response: str,
                   speaker_filter: str = None, cooldown: float = 5.0):
        """Convenience: add a simple text→say pattern."""
        self._patterns.append(SpeechPattern(
            name=f"Custom: {text_regex[:30]}",
            text_pattern=text_regex,
            response={"action": "say", "text": response},
            speaker_filter=speaker_filter,
            cooldown=cooldown,
        ))

    def check(self, speaker: str, text: str, state,
              speaker_x: int = 0, speaker_y: int = 0) -> Optional[Dict]:
        """
        Check a speech event against all patterns.
        Returns an action dict if a pattern fires, else None.
        Side-effects: queues the action internally.
        """
        px, py = state.player.x, state.player.y
        dist = max(abs(speaker_x - px), abs(speaker_y - py)) if (speaker_x or speaker_y) else 0

        for pat in self._patterns:
            if pat.on_cooldown():
                continue
            if dist > pat.max_range and (speaker_x or speaker_y):
                continue
            if not pat.matches(speaker, text):
                continue

            result = pat.fire(speaker, text, state)
            if result is None:
                continue

            if isinstance(result, str):
                result = {"action": "say", "text": result}

            logger.info(f"Speech pattern [{pat.name}] fired: {speaker!r} said {text[:40]!r}")
            if self.journal:
                self.journal.add(
                    JournalCategory.SPEECH,
                    f"[SpeechBot:{pat.name}] responding to {speaker}",
                )
            self._pending.append(result)
            return result   # return first match only

        return None

    def pop_pending(self) -> Optional[Dict]:
        """Pop and return the next queued action, or None."""
        return self._pending.pop(0) if self._pending else None

    def has_pending(self) -> bool:
        return len(self._pending) > 0

    def clear_pending(self):
        self._pending.clear()


# ---------------------------------------------------------------------------
# Plugin integration
# ---------------------------------------------------------------------------

class SpeechResponderPlugin(BasePlugin):
    """Hooks the SpeechResponder into the plugin system."""

    name        = "Speech Responder"
    version     = "1.0.0"
    description = "Responds automatically to NPC and player speech patterns"

    def on_load(self):
        journal = getattr(self.client, 'journal', None) if self.client else None
        self.responder = SpeechResponder(journal=journal)

        # Load custom patterns from config
        if self.client:
            for pat_cfg in self.client.config.get("speech_patterns", []):
                self.responder.add_simple(
                    text_regex=pat_cfg.get("match", ""),
                    response=pat_cfg.get("reply", "Hail!"),
                    speaker_filter=pat_cfg.get("speaker"),
                    cooldown=pat_cfg.get("cooldown", 10.0),
                )
        self.log(f"Speech responder active with {len(self.responder._patterns)} patterns")

    def on_speech(self, speaker: str, text: str, serial: int = 0):
        if not self.state:
            return
        mob = self.state.mobiles.get(serial)
        sx = mob.x if mob else 0
        sy = mob.y if mob else 0
        self.responder.check(speaker, text, self.state, sx, sy)

    def on_pre_action(self, state) -> Optional[Dict]:
        return self.responder.pop_pending()
