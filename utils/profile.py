"""
Character Profile Persistence
Saves and loads character state between sessions so the AI agent
remembers skills, goals, facts, and session history across restarts.

Saved data:
  - Player name, serial, last known position
  - All skill values and lock states
  - Equipment serials and names
  - Agent memory: goals, session facts
  - Kill/death/loot totals (cumulative across sessions)
  - Known vendor locations
  - Macro library manifest
  - Free-form notes (agent can write these)

File: profiles/<character_name>.json
"""

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("uo.profile")


# ---------------------------------------------------------------------------
# Profile data
# ---------------------------------------------------------------------------

@dataclass
class CumulativeStats:
    """Lifetime stats accumulated across all sessions."""
    total_kills:   int   = 0
    total_deaths:  int   = 0
    total_gold:    int   = 0
    total_sessions:int   = 0
    total_playtime:float = 0.0   # seconds
    first_seen:    float = field(default_factory=time.time)
    last_seen:     float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "total_kills":    self.total_kills,
            "total_deaths":   self.total_deaths,
            "total_gold":     self.total_gold,
            "total_sessions": self.total_sessions,
            "total_playtime_hours": round(self.total_playtime / 3600, 2),
            "first_seen": time.strftime("%Y-%m-%d", time.localtime(self.first_seen)),
            "last_seen":  time.strftime("%Y-%m-%d", time.localtime(self.last_seen)),
        }


@dataclass
class CharacterProfile:
    # Identity
    name:        str   = ""
    serial:      int   = 0
    shard:       str   = ""

    # Last known state
    last_x:      int   = 0
    last_y:      int   = 0
    last_z:      int   = 0
    last_map:    int   = 0
    last_hits:   int   = 0
    last_mana:   int   = 0

    # Skills (skill_name → value)
    skills:      Dict[str, float] = field(default_factory=dict)
    skill_locks: Dict[str, int]   = field(default_factory=dict)  # 0=up,1=dn,2=lock

    # Cumulative stats
    stats:       CumulativeStats  = field(default_factory=CumulativeStats)

    # Agent memory (persisted)
    goals:       List[Dict]       = field(default_factory=list)
    facts:       Dict[str, str]   = field(default_factory=dict)
    notes:       List[str]        = field(default_factory=list)

    # Known vendor locations: [{name, x, y, items}]
    vendors:     List[Dict]       = field(default_factory=list)

    # Saved: unix timestamp
    saved_at:    float            = field(default_factory=time.time)
    profile_version: int          = 2

    def to_dict(self) -> dict:
        return {
            "profile_version": self.profile_version,
            "saved_at":  time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.saved_at)),
            "identity":  {
                "name":   self.name,
                "serial": hex(self.serial) if self.serial else "0x0",
                "shard":  self.shard,
            },
            "last_state": {
                "x": self.last_x, "y": self.last_y, "z": self.last_z,
                "map": self.last_map,
                "hits": self.last_hits, "mana": self.last_mana,
            },
            "skills":      self.skills,
            "skill_locks": self.skill_locks,
            "stats":       self.stats.to_dict(),
            "agent_memory": {
                "goals":  self.goals,
                "facts":  self.facts,
                "notes":  self.notes,
            },
            "vendors":     self.vendors,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CharacterProfile":
        p = cls()
        identity    = d.get("identity", {})
        last_state  = d.get("last_state", {})
        agent_mem   = d.get("agent_memory", {})
        raw_stats   = d.get("stats", {})

        p.name   = identity.get("name", "")
        p.shard  = identity.get("shard", "")
        serial_s = identity.get("serial", "0x0")
        try:
            p.serial = int(serial_s, 16) if isinstance(serial_s, str) else int(serial_s)
        except (ValueError, TypeError):
            p.serial = 0

        p.last_x    = last_state.get("x", 0)
        p.last_y    = last_state.get("y", 0)
        p.last_z    = last_state.get("z", 0)
        p.last_map  = last_state.get("map", 0)
        p.last_hits = last_state.get("hits", 0)
        p.last_mana = last_state.get("mana", 0)

        p.skills      = d.get("skills", {})
        p.skill_locks = d.get("skill_locks", {})

        p.stats = CumulativeStats(
            total_kills=raw_stats.get("total_kills", 0),
            total_deaths=raw_stats.get("total_deaths", 0),
            total_gold=raw_stats.get("total_gold", 0),
            total_sessions=raw_stats.get("total_sessions", 0),
            total_playtime=raw_stats.get("total_playtime_hours", 0) * 3600,
        )

        p.goals   = agent_mem.get("goals", [])
        p.facts   = agent_mem.get("facts", {})
        p.notes   = agent_mem.get("notes", [])
        p.vendors = d.get("vendors", [])
        p.profile_version = d.get("profile_version", 1)
        return p


# ---------------------------------------------------------------------------
# Profile manager
# ---------------------------------------------------------------------------

class ProfileManager:
    """
    Loads and saves character profiles.
    Integrates with GameState, MemorySystem, and SessionStats.
    """

    def __init__(self, profile_dir: str = "profiles"):
        self.profile_dir = Path(profile_dir)
        self.profile_dir.mkdir(exist_ok=True)
        self._profile: Optional[CharacterProfile] = None
        self._session_start = time.time()

    @property
    def profile(self) -> Optional[CharacterProfile]:
        return self._profile

    def profile_path(self, char_name: str, shard: str = "") -> Path:
        safe_name = "".join(c for c in char_name if c.isalnum() or c in "-_")
        if shard:
            safe_shard = "".join(c for c in shard if c.isalnum() or c in "-_")
            filename = f"{safe_name}_{safe_shard}.json"
        else:
            filename = f"{safe_name}.json"
        return self.profile_dir / filename

    # ------------------------------------------------------------------
    # Load
    # ------------------------------------------------------------------

    def load(self, char_name: str, shard: str = "") -> CharacterProfile:
        path = self.profile_path(char_name, shard)
        if path.exists():
            try:
                with open(path) as f:
                    data = json.load(f)
                profile = CharacterProfile.from_dict(data)
                logger.info(f"Profile loaded: {char_name} "
                            f"({profile.stats.total_sessions} sessions, "
                            f"{profile.stats.total_kills} lifetime kills)")
                self._profile = profile
                return profile
            except Exception as e:
                logger.warning(f"Failed to load profile {path}: {e} — creating new")

        profile = CharacterProfile(name=char_name, shard=shard)
        self._profile = profile
        logger.info(f"New profile created for {char_name}")
        return profile

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------

    def save(self, state=None, memory=None, session_stats=None) -> bool:
        if not self._profile:
            return False

        p = self._profile
        p.saved_at = time.time()

        # Sync from live state
        if state:
            player = state.player
            p.name     = player.name or p.name
            p.serial   = player.serial or p.serial
            p.last_x   = player.x
            p.last_y   = player.y
            p.last_z   = player.z
            p.last_map = player.map_id
            p.last_hits = player.hits
            p.last_mana = player.mana
            # Skills
            for skill in state.skills.values():
                p.skills[skill.name]      = skill.base
                p.skill_locks[skill.name] = skill.lock

        # Sync memory
        if memory:
            p.goals = [g.to_dict() for g in memory.goals.active()]
            p.facts = dict(memory.facts._facts)

        # Sync session stats
        if session_stats:
            p.stats.total_kills   += session_stats.kills
            p.stats.total_deaths  += session_stats.deaths
            p.stats.total_gold    += session_stats.gold_earned
            p.stats.total_sessions += 1
            p.stats.total_playtime += time.time() - self._session_start
            p.stats.last_seen = time.time()

        # Write
        try:
            path = self.profile_path(p.name, p.shard)
            tmp  = path.with_suffix(".tmp")
            with open(tmp, "w") as f:
                json.dump(p.to_dict(), f, indent=2)
            tmp.replace(path)
            logger.info(f"Profile saved: {path}")
            return True
        except Exception as e:
            logger.error(f"Failed to save profile: {e}")
            return False

    # ------------------------------------------------------------------
    # Memory restoration
    # ------------------------------------------------------------------

    def restore_to_memory(self, memory) -> int:
        """Restore persisted goals and facts to the MemorySystem. Returns count."""
        if not self._profile or not memory:
            return 0
        restored = 0
        for goal_d in self._profile.goals:
            text = goal_d.get("text") or goal_d.get("goal", "")
            if text and not goal_d.get("completed"):
                memory.goals.add(text, priority=goal_d.get("priority", 1))
                restored += 1
        for key, val in self._profile.facts.items():
            memory.facts.set(key, val)
            restored += 1
        logger.info(f"Restored {restored} goals/facts from profile")
        return restored

    # ------------------------------------------------------------------
    # Notes API
    # ------------------------------------------------------------------

    def add_note(self, note: str):
        if self._profile:
            timestamp = time.strftime("%Y-%m-%d %H:%M")
            self._profile.notes.append(f"[{timestamp}] {note}")
            if len(self._profile.notes) > 200:
                self._profile.notes.pop(0)

    def add_vendor(self, name: str, x: int, y: int,
                   items: List[str] = None, serial: int = 0):
        if not self._profile:
            return
        # Update existing or add new
        for v in self._profile.vendors:
            if v.get("name") == name:
                v.update({"x": x, "y": y, "items": items or [], "serial": hex(serial)})
                return
        self._profile.vendors.append({
            "name": name, "x": x, "y": y,
            "items": items or [],
            "serial": hex(serial),
        })

    # ------------------------------------------------------------------
    # List profiles
    # ------------------------------------------------------------------

    def list_profiles(self) -> List[dict]:
        profiles = []
        for path in sorted(self.profile_dir.glob("*.json")):
            try:
                with open(path) as f:
                    d = json.load(f)
                identity = d.get("identity", {})
                stats    = d.get("stats", {})
                profiles.append({
                    "file":         path.name,
                    "character":    identity.get("name", "?"),
                    "shard":        identity.get("shard", "?"),
                    "kills":        stats.get("total_kills", 0),
                    "deaths":       stats.get("total_deaths", 0),
                    "sessions":     stats.get("total_sessions", 0),
                    "playtime_hrs": stats.get("total_playtime_hours", 0),
                    "last_seen":    stats.get("last_seen", "?"),
                })
            except Exception:
                pass
        return profiles
