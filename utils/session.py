"""
Reconnection & Session Manager
Handles automatic reconnection when the server drops the connection,
preserves session state across reconnects, and tracks uptime/session stats.

Features:
  - Exponential backoff with jitter (2s → 4s → 8s → … → 120s cap)
  - Configurable max retry count (None = infinite)
  - Session state preservation (player position, skills, equipment)
  - Per-session statistics (uptime, kills, loot, deaths)
  - Login sequence replay (same seed, account, character slot)
  - Hook callbacks: on_disconnect, on_reconnect, on_give_up
"""

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("uo.session")


# ---------------------------------------------------------------------------
# Session statistics
# ---------------------------------------------------------------------------

@dataclass
class SessionStats:
    session_start:    float = field(default_factory=time.time)
    total_connects:   int   = 0
    total_disconnects:int   = 0
    last_connect:     float = 0.0
    last_disconnect:  float = 0.0
    kills:            int   = 0
    deaths:           int   = 0
    gold_earned:      int   = 0
    items_looted:     int   = 0
    spells_cast:      int   = 0
    damage_dealt:     int   = 0
    damage_taken:     int   = 0
    distance_walked:  int   = 0   # tiles
    reconnect_count:  int   = 0

    @property
    def uptime(self) -> float:
        return time.time() - self.session_start

    @property
    def uptime_str(self) -> str:
        s = int(self.uptime)
        h, s = divmod(s, 3600)
        m, s = divmod(s, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    @property
    def kd_ratio(self) -> float:
        return self.kills / max(self.deaths, 1)

    def to_dict(self) -> dict:
        return {
            "uptime":         self.uptime_str,
            "kills":          self.kills,
            "deaths":         self.deaths,
            "kd_ratio":       round(self.kd_ratio, 2),
            "gold_earned":    self.gold_earned,
            "items_looted":   self.items_looted,
            "spells_cast":    self.spells_cast,
            "damage_dealt":   self.damage_dealt,
            "damage_taken":   self.damage_taken,
            "distance_walked":self.distance_walked,
            "reconnects":     self.reconnect_count,
            "connects":       self.total_connects,
        }


# ---------------------------------------------------------------------------
# Backoff calculator
# ---------------------------------------------------------------------------

class ExponentialBackoff:
    """
    Exponential backoff with full jitter.
    Sequence: base, base*2, base*4, …, cap
    Each value is jittered by ±25%.
    """

    def __init__(self, base: float = 2.0, cap: float = 120.0,
                 multiplier: float = 2.0, jitter: float = 0.25):
        self.base       = base
        self.cap        = cap
        self.multiplier = multiplier
        self.jitter     = jitter
        self._current   = base
        self._attempt   = 0

    def next(self) -> float:
        delay = min(self._current, self.cap)
        j = delay * self.jitter
        delay = delay + random.uniform(-j, j)
        self._current = min(self._current * self.multiplier, self.cap)
        self._attempt += 1
        return max(0.1, delay)

    def reset(self):
        self._current = self.base
        self._attempt = 0

    @property
    def attempt(self) -> int:
        return self._attempt


# ---------------------------------------------------------------------------
# Saved player snapshot (preserved across reconnects)
# ---------------------------------------------------------------------------

@dataclass
class PlayerSnapshot:
    """Last-known player state, used to detect drift after reconnect."""
    x:         int   = 0
    y:         int   = 0
    z:         int   = 0
    map_id:    int   = 0
    hits:      int   = 0
    max_hits:  int   = 0
    mana:      int   = 0
    max_mana:  int   = 0
    stamina:   int   = 0
    gold:      int   = 0
    name:      str   = ""
    captured_at: float = 0.0

    @classmethod
    def from_player(cls, player) -> "PlayerSnapshot":
        return cls(
            x=player.x, y=player.y, z=player.z, map_id=player.map_id,
            hits=player.hits, max_hits=player.max_hits,
            mana=player.mana, max_mana=player.max_mana,
            stamina=player.stamina, gold=player.gold,
            name=player.name, captured_at=time.time(),
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "pos":  {"x": self.x, "y": self.y, "z": self.z, "map": self.map_id},
            "hp":   f"{self.hits}/{self.max_hits}",
            "mana": self.mana,
            "gold": self.gold,
        }


# ---------------------------------------------------------------------------
# Session manager
# ---------------------------------------------------------------------------

class SessionManager:
    """
    Wraps the UOClient.run() loop with automatic reconnection.

    Usage:
        manager = SessionManager(config, client_factory)
        await manager.run()
    """

    def __init__(self,
                 config: dict,
                 client_factory: Callable,   # () -> UOClient
                 max_retries: Optional[int] = None,
                 on_connect: Optional[Callable] = None,
                 on_disconnect: Optional[Callable] = None,
                 on_give_up: Optional[Callable] = None):
        self.config          = config
        self._factory        = client_factory
        self.max_retries     = max_retries   # None = infinite
        self.stats           = SessionStats()
        self.backoff         = ExponentialBackoff(
            base=config.get("reconnect_delay", 3.0),
            cap=config.get("reconnect_max_delay", 120.0),
        )
        self._on_connect    = on_connect
        self._on_disconnect = on_disconnect
        self._on_give_up    = on_give_up
        self._running       = False
        self._client        = None
        self._snapshot: Optional[PlayerSnapshot] = None

    @property
    def client(self):
        return self._client

    def stop(self):
        self._running = False
        if self._client:
            self._client._running = False

    def save_snapshot(self):
        if self._client and self._client.state.player.serial:
            self._snapshot = PlayerSnapshot.from_player(self._client.state.player)
            logger.info(f"Snapshot saved: {self._snapshot.name} @ "
                        f"({self._snapshot.x},{self._snapshot.y})")

    # ------------------------------------------------------------------
    # Main reconnect loop
    # ------------------------------------------------------------------

    async def run(self):
        self._running = True
        attempt = 0

        while self._running:
            if self.max_retries is not None and attempt > self.max_retries:
                logger.error(f"Max retries ({self.max_retries}) reached — giving up")
                if self._on_give_up:
                    self._on_give_up()
                break

            if attempt > 0:
                delay = self.backoff.next()
                logger.info(f"Reconnecting in {delay:.1f}s "
                            f"(attempt {attempt}/{self.max_retries or '∞'})")
                await asyncio.sleep(delay)

            self._client = self._factory(self.config)
            self.stats.total_connects += 1
            self.stats.last_connect = time.time()

            if attempt > 0:
                self.stats.reconnect_count += 1
                logger.info(f"Reconnect attempt #{self.stats.reconnect_count}")
                if self._on_connect:
                    self._on_connect(attempt)

            try:
                logger.info("Starting client session...")
                await self._client.run()
            except Exception as e:
                logger.error(f"Client session ended with error: {e}")
            finally:
                self.save_snapshot()
                self.stats.total_disconnects += 1
                self.stats.last_disconnect = time.time()
                if self._on_disconnect:
                    self._on_disconnect()

            if not self._running:
                break

            attempt += 1

        logger.info(f"Session ended. Stats: {self.stats.to_dict()}")

    # ------------------------------------------------------------------
    # Stat tracking helpers (called by plugins/client)
    # ------------------------------------------------------------------

    def record_kill(self):
        self.stats.kills += 1

    def record_death(self):
        self.stats.deaths += 1

    def record_loot(self, item_count: int = 1, gold: int = 0):
        self.stats.items_looted += item_count
        self.stats.gold_earned  += gold

    def record_spell(self):
        self.stats.spells_cast += 1

    def record_damage_dealt(self, dmg: int):
        self.stats.damage_dealt += dmg

    def record_damage_taken(self, dmg: int):
        self.stats.damage_taken += dmg

    def record_move(self, tiles: int = 1):
        self.stats.distance_walked += tiles
