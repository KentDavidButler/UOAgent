"""
Journal System
Captures and categorises every in-game event: speech, combat messages,
system text, skill gains, deaths, logins, vendor transactions, etc.

The journal is the AI agent's "memory" of recent events. It is included
in the context payload so the agent can reference what just happened
(e.g. "a vendor said X", "a skill went up", "I was resurrected").

Events are stored in a fixed-size ring-buffer and can be filtered by
category, speaker, or time window.
"""

import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Deque, Iterator, List, Optional


# ---------------------------------------------------------------------------
# Event categories
# ---------------------------------------------------------------------------

class JournalCategory(Enum):
    SPEECH       = auto()   # player / NPC speech
    SYSTEM       = auto()   # system / server messages
    COMBAT       = auto()   # damage, misses, special moves
    SKILL_GAIN   = auto()   # skill increased
    STAT_CHANGE  = auto()   # stat changed
    DEATH        = auto()   # player or mobile died
    LOOT         = auto()   # item picked up / looted
    VENDOR       = auto()   # vendor buy / sell messages
    QUEST        = auto()   # quest / context clue messages
    MAGIC        = auto()   # spell cast / fizzle / interrupted
    MOVEMENT     = auto()   # notable movement events
    DEBUG        = auto()   # internal debug messages


CAT_NAMES = {c: c.name.title() for c in JournalCategory}


# ---------------------------------------------------------------------------
# Journal entry
# ---------------------------------------------------------------------------

@dataclass
class JournalEntry:
    timestamp: float
    category:  JournalCategory
    text:      str
    speaker:   str = ""          # who said / caused it
    serial:    int = 0           # associated mobile/item serial
    x: int = 0
    y: int = 0

    @property
    def age(self) -> float:
        return time.time() - self.timestamp

    def to_dict(self) -> dict:
        return {
            "cat":     self.category.name,
            "text":    self.text,
            "speaker": self.speaker,
            "age_s":   round(self.age, 1),
        }

    def __str__(self) -> str:
        ts = time.strftime("%H:%M:%S", time.localtime(self.timestamp))
        speaker_prefix = f"[{self.speaker}] " if self.speaker else ""
        return f"{ts} [{self.category.name}] {speaker_prefix}{self.text}"


# ---------------------------------------------------------------------------
# Journal (ring-buffer with filters)
# ---------------------------------------------------------------------------

class Journal:
    """
    Central event log. Thread-safe via deque.

    Usage:
        journal.add(JournalCategory.SPEECH, "Hail traveller!", speaker="Guard Bob")
        recent = journal.recent(60)          # last 60 seconds
        combat = journal.by_category(JournalCategory.COMBAT, limit=20)
    """

    def __init__(self, max_entries: int = 500):
        self._entries: Deque[JournalEntry] = deque(maxlen=max_entries)

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    def add(self, category: JournalCategory, text: str,
            speaker: str = "", serial: int = 0,
            x: int = 0, y: int = 0) -> JournalEntry:
        entry = JournalEntry(
            timestamp=time.time(),
            category=category,
            text=text,
            speaker=speaker,
            serial=serial,
            x=x, y=y,
        )
        self._entries.append(entry)
        return entry

    def system(self, text: str) -> JournalEntry:
        return self.add(JournalCategory.SYSTEM, text)

    def speech(self, speaker: str, text: str, serial: int = 0) -> JournalEntry:
        return self.add(JournalCategory.SPEECH, text, speaker=speaker, serial=serial)

    def combat(self, text: str, serial: int = 0) -> JournalEntry:
        return self.add(JournalCategory.COMBAT, text, serial=serial)

    def skill_gain(self, skill_name: str, old_val: float, new_val: float) -> JournalEntry:
        text = f"{skill_name} increased from {old_val:.1f} to {new_val:.1f}"
        return self.add(JournalCategory.SKILL_GAIN, text)

    def magic(self, text: str, serial: int = 0) -> JournalEntry:
        return self.add(JournalCategory.MAGIC, text, serial=serial)

    def death(self, name: str, serial: int = 0) -> JournalEntry:
        return self.add(JournalCategory.DEATH, f"{name} has died.", serial=serial)

    def loot(self, item_name: str, from_: str = "") -> JournalEntry:
        text = f"Looted {item_name}" + (f" from {from_}" if from_ else "")
        return self.add(JournalCategory.LOOT, text)

    def vendor(self, text: str) -> JournalEntry:
        return self.add(JournalCategory.VENDOR, text)

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def recent(self, seconds: float = 30, limit: int = 50) -> List[JournalEntry]:
        """Return entries from the last N seconds, newest first."""
        cutoff = time.time() - seconds
        return [e for e in reversed(self._entries)
                if e.timestamp >= cutoff][:limit]

    def by_category(self, category: JournalCategory,
                    limit: int = 20) -> List[JournalEntry]:
        return [e for e in reversed(self._entries)
                if e.category == category][:limit]

    def by_speaker(self, speaker: str, limit: int = 20) -> List[JournalEntry]:
        sl = speaker.lower()
        return [e for e in reversed(self._entries)
                if e.speaker.lower() == sl][:limit]

    def search(self, keyword: str, limit: int = 20) -> List[JournalEntry]:
        kl = keyword.lower()
        return [e for e in reversed(self._entries)
                if kl in e.text.lower()][:limit]

    def contains_recent(self, keyword: str, seconds: float = 10) -> bool:
        """Check if a keyword appears in any recent entry."""
        cutoff = time.time() - seconds
        kl = keyword.lower()
        return any(kl in e.text.lower()
                   for e in reversed(self._entries)
                   if e.timestamp >= cutoff)

    def last_speech_from(self, speaker: str) -> Optional[JournalEntry]:
        sl = speaker.lower()
        for e in reversed(self._entries):
            if e.category == JournalCategory.SPEECH and e.speaker.lower() == sl:
                return e
        return None

    def for_agent_context(self, seconds: float = 45,
                          max_entries: int = 25) -> List[dict]:
        """Summarise recent journal for the AI context payload."""
        return [e.to_dict() for e in self.recent(seconds, max_entries)]

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[JournalEntry]:
        return iter(self._entries)

    def clear(self):
        self._entries.clear()

    def dump(self, n: int = 20) -> str:
        lines = []
        for e in list(self._entries)[-n:]:
            lines.append(str(e))
        return "\n".join(lines)
