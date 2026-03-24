"""
Combat Statistics Tracker Plugin
Tracks detailed per-session and per-fight combat metrics:
  - DPS (damage per second)
  - Kill/death ratio
  - Most killed monsters
  - Loot value per hour
  - Spell cast frequency
  - Damage sources

Exposed via:
  - Journal entries
  - REST API (/api/combat_stats) via fact store injection
  - Session manager stat recording
  - Console 'stats' command (injected via plugin)
"""

import time
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from utils.plugins import BasePlugin
from game.journal import JournalCategory

logger = logging.getLogger("uo.combat_stats")


# ---------------------------------------------------------------------------
# Fight record
# ---------------------------------------------------------------------------

@dataclass
class FightRecord:
    target_name:   str
    target_serial: int
    start_time:    float = field(default_factory=time.time)
    end_time:      Optional[float] = None
    damage_dealt:  int = 0
    damage_taken:  int = 0
    spells_cast:   int = 0
    outcome:       str = "ongoing"   # "kill", "fled", "died", "ongoing"

    @property
    def duration(self) -> float:
        end = self.end_time or time.time()
        return max(0.01, end - self.start_time)

    @property
    def dps(self) -> float:
        return self.damage_dealt / self.duration

    @property
    def dtps(self) -> float:
        """Damage taken per second."""
        return self.damage_taken / self.duration

    def finish(self, outcome: str):
        self.end_time = time.time()
        self.outcome = outcome

    def to_dict(self) -> dict:
        return {
            "target":        self.target_name,
            "duration_s":    round(self.duration, 1),
            "damage_dealt":  self.damage_dealt,
            "damage_taken":  self.damage_taken,
            "dps":           round(self.dps, 1),
            "spells_cast":   self.spells_cast,
            "outcome":       self.outcome,
        }


# ---------------------------------------------------------------------------
# Session-level combat stats
# ---------------------------------------------------------------------------

class CombatStats:
    def __init__(self):
        self.session_start   = time.time()
        self.kills           = 0
        self.deaths          = 0
        self.total_damage_dealt = 0
        self.total_damage_taken = 0
        self.total_spells    = 0
        self.total_loot_value= 0
        self.kill_counts: Dict[str, int] = defaultdict(int)
        self.spell_counts: Dict[str, int] = defaultdict(int)
        self.fights: List[FightRecord] = []
        self._current_fight: Optional[FightRecord] = None

    @property
    def uptime(self) -> float:
        return time.time() - self.session_start

    @property
    def kd_ratio(self) -> float:
        return self.kills / max(self.deaths, 1)

    @property
    def dps_avg(self) -> float:
        total_dur = sum(f.duration for f in self.fights if f.outcome != "ongoing")
        if total_dur < 0.001:
            return 0.0
        return self.total_damage_dealt / total_dur

    @property
    def loot_gp_per_hour(self) -> float:
        h = self.uptime / 3600
        return self.total_loot_value / max(h, 0.001)

    @property
    def kills_per_hour(self) -> float:
        h = self.uptime / 3600
        return self.kills / max(h, 0.001)

    def start_fight(self, target_name: str, target_serial: int) -> FightRecord:
        if self._current_fight and self._current_fight.outcome == "ongoing":
            self._current_fight.finish("fled")
        fight = FightRecord(target_name=target_name, target_serial=target_serial)
        self.fights.append(fight)
        if len(self.fights) > 500:
            self.fights.pop(0)
        self._current_fight = fight
        return fight

    def end_fight(self, outcome: str):
        if self._current_fight:
            self._current_fight.finish(outcome)
            if outcome == "kill":
                self.kills += 1
                self.kill_counts[self._current_fight.target_name] += 1
            self._current_fight = None

    def record_damage_dealt(self, amount: int, spell: str = ""):
        self.total_damage_dealt += amount
        if self._current_fight:
            self._current_fight.damage_dealt += amount
        if spell:
            self.spell_counts[spell] += 1

    def record_damage_taken(self, amount: int):
        self.total_damage_taken += amount
        if self._current_fight:
            self._current_fight.damage_taken += amount

    def record_spell(self, spell_name: str):
        self.total_spells += 1
        self.spell_counts[spell_name] += 1
        if self._current_fight:
            self._current_fight.spells_cast += 1

    def record_loot(self, value: int):
        self.total_loot_value += value

    def top_kills(self, n: int = 5) -> List[tuple]:
        return sorted(self.kill_counts.items(), key=lambda x: -x[1])[:n]

    def top_spells(self, n: int = 5) -> List[tuple]:
        return sorted(self.spell_counts.items(), key=lambda x: -x[1])[:n]

    def recent_fights(self, n: int = 10) -> List[dict]:
        return [f.to_dict() for f in self.fights[-n:]]

    def summary(self) -> dict:
        return {
            "session_uptime":    f"{int(self.uptime//3600):02d}h"
                                 f"{int(self.uptime%3600//60):02d}m",
            "kills":             self.kills,
            "deaths":            self.deaths,
            "kd_ratio":          round(self.kd_ratio, 2),
            "kills_per_hour":    round(self.kills_per_hour, 1),
            "avg_dps":           round(self.dps_avg, 1),
            "total_damage_dealt":self.total_damage_dealt,
            "total_damage_taken":self.total_damage_taken,
            "total_spells":      self.total_spells,
            "loot_gp_per_hour":  round(self.loot_gp_per_hour, 0),
            "total_loot_value":  self.total_loot_value,
            "top_kills":         self.top_kills(),
            "top_spells":        self.top_spells(),
            "recent_fights":     self.recent_fights(5),
        }

    def report_string(self) -> str:
        s = self.summary()
        top_kills_str = ", ".join(f"{n}×{m}" for m, n in s["top_kills"]) or "none"
        top_spells_str = ", ".join(f"{sp}×{n}" for sp, n in s["top_spells"]) or "none"
        return (
            f"=== Combat Report ({s['session_uptime']}) ===\n"
            f"  Kills: {s['kills']}  Deaths: {s['deaths']}  "
            f"K/D: {s['kd_ratio']}\n"
            f"  Kills/hr: {s['kills_per_hour']}  "
            f"Avg DPS: {s['avg_dps']}\n"
            f"  Damage dealt: {s['total_damage_dealt']}  "
            f"Taken: {s['total_damage_taken']}\n"
            f"  Loot: {s['total_loot_value']}gp total  "
            f"({s['loot_gp_per_hour']:.0f}/hr)\n"
            f"  Top kills: {top_kills_str}\n"
            f"  Top spells: {top_spells_str}"
        )


# ---------------------------------------------------------------------------
# Plugin integration
# ---------------------------------------------------------------------------

class CombatStatsPlugin(BasePlugin):
    """
    Integrates CombatStats with the plugin system.
    Automatically hooks into combat, death, loot, and spell events.
    """

    name        = "Combat Statistics"
    version     = "1.0.0"
    description = "Tracks detailed combat metrics per session"
    author      = "uo_agent"

    def on_load(self):
        self.stats = CombatStats()
        self._report_interval = 300   # log a report every 5 minutes
        self._last_report = time.time()
        self.log(f"Combat stats tracking started")

    def on_combat_start(self, serial: int, name: str):
        self.stats.start_fight(name, serial)

    def on_death(self, serial: int, name: str):
        if self.state and serial == self.state.player.serial:
            self.stats.deaths += 1
            self.stats.end_fight("died")
            self.log(f"Player died (total deaths: {self.stats.deaths})")
            if self.journal:
                self.journal.add(JournalCategory.DEATH,
                                 f"[Stats] Deaths this session: {self.stats.deaths}")
        else:
            self.stats.end_fight("kill")
            if self.journal:
                self.journal.add(JournalCategory.COMBAT,
                                 f"[Stats] Kill #{self.stats.kills}: {name}")

    def on_combat_end(self):
        if self.stats._current_fight:
            self.stats.end_fight("fled")

    def on_item_looted(self, item, corpse_name: str):
        from game.items import ItemValueDB
        db = ItemValueDB()
        value = db.estimate_value(item.graphic, item.name, item.amount)
        self.stats.record_loot(value)

    def on_agent_action(self, action: dict, success: bool, message: str):
        if action.get("action") == "cast_spell" and success:
            spell = action.get("spell", "unknown")
            self.stats.record_spell(str(spell))

    def on_game_state(self, state):
        # Periodic report
        now = time.time()
        if now - self._last_report >= self._report_interval:
            self._last_report = now
            report = self.stats.report_string()
            logger.info(report)
            # Inject summary into facts so AI can see it
            if hasattr(state, 'journal') and state.journal:
                state.journal.add(JournalCategory.SYSTEM,
                                  f"[Stats] K:{self.stats.kills} "
                                  f"D:{self.stats.deaths} "
                                  f"DPS:{self.stats.dps_avg:.1f} "
                                  f"Loot:{self.stats.total_loot_value}gp")

    def on_unload(self):
        self.log(self.stats.report_string())
