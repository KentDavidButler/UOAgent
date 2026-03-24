"""
Webhook Notification System
Sends real-time alerts to Discord, Slack, or any generic webhook URL
when important in-game events occur.

Supported platforms:
  - Discord (webhook URL, rich embeds with color coding)
  - Slack (incoming webhook, Block Kit formatting)
  - Generic (plain JSON POST)

Configurable events:
  - Player death
  - Player resurrection
  - Skill gain milestone (every N points)
  - Kill milestone (every N kills)
  - Loot milestone (every N gp)
  - Agent errors / disconnects
  - Custom events from plugins

Config (in config.json):
{
  "webhooks": {
    "discord_url": "https://discord.com/api/webhooks/...",
    "slack_url":   "https://hooks.slack.com/services/...",
    "generic_url": "https://my-server.com/uo-events",
    "events": {
      "player_death":      true,
      "player_resurrect":  true,
      "skill_milestone":   10.0,
      "kill_milestone":    10,
      "loot_milestone":    10000,
      "disconnect":        true
    },
    "character_name": "Thrall",
    "shard_name":     "UO Forever"
  }
}
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional

logger = logging.getLogger("uo.webhooks")

try:
    import aiohttp as _aiohttp
    _HAS_AIOHTTP = True
except ImportError:
    _aiohttp = None
    _HAS_AIOHTTP = False


# ---------------------------------------------------------------------------
# Event types
# ---------------------------------------------------------------------------

class WebhookEvent(Enum):
    PLAYER_DEATH      = auto()
    PLAYER_RESURRECT  = auto()
    SKILL_MILESTONE   = auto()
    KILL_MILESTONE    = auto()
    LOOT_MILESTONE    = auto()
    DISCONNECT        = auto()
    RECONNECT         = auto()
    CUSTOM            = auto()


# Discord embed colors
DISCORD_COLORS = {
    WebhookEvent.PLAYER_DEATH:     0xE53935,   # red
    WebhookEvent.PLAYER_RESURRECT: 0x43A047,   # green
    WebhookEvent.SKILL_MILESTONE:  0x1E88E5,   # blue
    WebhookEvent.KILL_MILESTONE:   0xFF6F00,   # amber
    WebhookEvent.LOOT_MILESTONE:   0xF9A825,   # gold
    WebhookEvent.DISCONNECT:       0x757575,   # grey
    WebhookEvent.RECONNECT:        0x00ACC1,   # cyan
    WebhookEvent.CUSTOM:           0x8E24AA,   # purple
}


# ---------------------------------------------------------------------------
# Webhook payload builders
# ---------------------------------------------------------------------------

def _discord_payload(event: WebhookEvent, title: str, description: str,
                     fields: List[Dict] = None,
                     char_name: str = "", shard: str = "") -> dict:
    embed = {
        "title":       title,
        "description": description,
        "color":       DISCORD_COLORS.get(event, 0x888888),
        "timestamp":   time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "footer":      {"text": f"{char_name} on {shard}".strip(" on ")},
    }
    if fields:
        embed["fields"] = fields
    return {"embeds": [embed]}


def _slack_payload(title: str, description: str,
                   char_name: str = "", shard: str = "") -> dict:
    return {
        "blocks": [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": f"⚔ {title}"},
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": description},
            },
            {
                "type": "context",
                "elements": [{"type": "mrkdwn",
                              "text": f"_{char_name}_ on _{shard}_"}],
            },
        ]
    }


# ---------------------------------------------------------------------------
# Notifier
# ---------------------------------------------------------------------------

class WebhookNotifier:
    """
    Async webhook notification manager.
    Queue-based to avoid blocking the game loop.
    """

    def __init__(self, config: dict):
        cfg = config.get("webhooks", {})
        self.discord_url  = cfg.get("discord_url", "")
        self.slack_url    = cfg.get("slack_url", "")
        self.generic_url  = cfg.get("generic_url", "")
        self.char_name    = cfg.get("character_name", "Player")
        self.shard_name   = cfg.get("shard_name", "Unknown Shard")
        self.events_cfg   = cfg.get("events", {})

        # Milestones
        self._skill_milestone  = float(cfg.get("events", {}).get("skill_milestone", 10.0))
        self._kill_milestone   = int(cfg.get("events", {}).get("kill_milestone", 10))
        self._loot_milestone   = int(cfg.get("events", {}).get("loot_milestone", 10000))

        # Tracking
        self._last_skill_report: Dict[str, float] = {}
        self._kill_count   = 0
        self._loot_total   = 0
        self._last_kill_report  = 0
        self._last_loot_report  = 0

        self._queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._task: Optional[asyncio.Task] = None
        self._session = None
        self._enabled = bool(self.discord_url or self.slack_url or self.generic_url)

        if self._enabled:
            logger.info(f"Webhooks enabled: "
                        f"discord={'✓' if self.discord_url else '✗'} "
                        f"slack={'✓' if self.slack_url else '✗'} "
                        f"generic={'✓' if self.generic_url else '✗'}")

    async def start(self):
        if not self._enabled or not _HAS_AIOHTTP:
            return
        self._session = _aiohttp.ClientSession()
        self._task = asyncio.create_task(self._worker())

    async def stop(self):
        if self._task:
            self._task.cancel()
        if self._session:
            await self._session.close()

    def notify(self, event: WebhookEvent, title: str, description: str,
               fields: List[Dict] = None):
        """Queue a notification (non-blocking)."""
        if not self._enabled:
            return
        try:
            self._queue.put_nowait((event, title, description, fields or []))
        except asyncio.QueueFull:
            logger.warning("Webhook queue full — notification dropped")

    # ------------------------------------------------------------------
    # Event helpers (called by plugin hooks)
    # ------------------------------------------------------------------

    def on_player_death(self, location: str = ""):
        if not self.events_cfg.get("player_death", True):
            return
        self.notify(
            WebhookEvent.PLAYER_DEATH,
            f"☠ {self.char_name} has died!",
            f"Your character died{f' at {location}' if location else ''}.",
        )

    def on_player_resurrect(self):
        if not self.events_cfg.get("player_resurrect", True):
            return
        self.notify(
            WebhookEvent.PLAYER_RESURRECT,
            f"✨ {self.char_name} resurrected",
            "Back from the dead and ready to fight.",
        )

    def on_skill_gain(self, skill_name: str, old_val: float, new_val: float):
        if not self.events_cfg.get("skill_milestone", 0):
            return
        last = self._last_skill_report.get(skill_name, 0.0)
        milestone = self._skill_milestone
        # Report every milestone points (e.g. every 10.0 points)
        if new_val - last >= milestone:
            self._last_skill_report[skill_name] = new_val
            self.notify(
                WebhookEvent.SKILL_MILESTONE,
                f"📈 Skill Milestone: {skill_name}",
                f"**{skill_name}** reached **{new_val:.1f}**!",
                fields=[{"name": "Previous", "value": f"{old_val:.1f}", "inline": True},
                        {"name": "Current",  "value": f"{new_val:.1f}", "inline": True}],
            )

    def on_kill(self, target_name: str, kill_total: int):
        if not self.events_cfg.get("kill_milestone", 0):
            return
        self._kill_count = kill_total
        milestone = self._kill_milestone
        if kill_total > 0 and kill_total % milestone == 0 and kill_total != self._last_kill_report:
            self._last_kill_report = kill_total
            self.notify(
                WebhookEvent.KILL_MILESTONE,
                f"⚔ Kill Milestone: {kill_total} kills",
                f"Just slew **{target_name}** — {kill_total} total kills this session!",
            )

    def on_loot_milestone(self, total_gp: int, item_name: str = ""):
        if not self.events_cfg.get("loot_milestone", 0):
            return
        milestone = self._loot_milestone
        prev_bracket = self._last_loot_report // milestone
        curr_bracket = total_gp // milestone
        if curr_bracket > prev_bracket:
            self._last_loot_report = total_gp
            self.notify(
                WebhookEvent.LOOT_MILESTONE,
                f"💰 Loot Milestone: {total_gp:,} gp",
                f"Accumulated **{total_gp:,} gold** this session!"
                + (f" (last: {item_name})" if item_name else ""),
            )

    def on_disconnect(self):
        if not self.events_cfg.get("disconnect", True):
            return
        self.notify(
            WebhookEvent.DISCONNECT,
            f"🔌 {self.char_name} disconnected",
            "Lost connection to the server. Attempting to reconnect…",
        )

    def on_reconnect(self, attempt: int):
        if not self.events_cfg.get("disconnect", True):
            return
        self.notify(
            WebhookEvent.RECONNECT,
            f"🔄 {self.char_name} reconnected",
            f"Successfully reconnected (attempt #{attempt}).",
        )

    def custom(self, title: str, description: str, fields: List[Dict] = None):
        self.notify(WebhookEvent.CUSTOM, title, description, fields)

    # ------------------------------------------------------------------
    # Worker
    # ------------------------------------------------------------------

    async def _worker(self):
        while True:
            try:
                event, title, description, fields = await self._queue.get()
                await self._send_all(event, title, description, fields)
                self._queue.task_done()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Webhook worker error: {e}")

    async def _send_all(self, event: WebhookEvent, title: str,
                         description: str, fields: List[Dict]):
        tasks = []
        if self.discord_url:
            payload = _discord_payload(event, title, description, fields,
                                        self.char_name, self.shard_name)
            tasks.append(self._post(self.discord_url, payload))
        if self.slack_url:
            payload = _slack_payload(title, description,
                                      self.char_name, self.shard_name)
            tasks.append(self._post(self.slack_url, payload))
        if self.generic_url:
            payload = {
                "event":    event.name,
                "title":    title,
                "description": description,
                "character": self.char_name,
                "shard":    self.shard_name,
                "timestamp": time.time(),
            }
            tasks.append(self._post(self.generic_url, payload))
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _post(self, url: str, payload: dict):
        if not self._session:
            return
        try:
            async with self._session.post(
                url, json=payload,
                timeout=_aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status not in (200, 204):
                    logger.warning(f"Webhook POST failed: {resp.status} → {url[:60]}")
        except Exception as e:
            logger.debug(f"Webhook POST error: {e}")


# ---------------------------------------------------------------------------
# Plugin integration
# ---------------------------------------------------------------------------

from utils.plugins import BasePlugin
from game.journal import JournalCategory


class WebhookPlugin(BasePlugin):
    """Integrates WebhookNotifier with the plugin event system."""

    name        = "Webhook Notifier"
    version     = "1.0.0"
    description = "Sends Discord/Slack/webhook alerts for key game events"
    author      = "uo_agent"

    def on_load(self):
        cfg = self.client.config if self.client else {}
        self.notifier = WebhookNotifier(cfg if isinstance(cfg, dict) else {})
        self._kill_total = 0
        self._loot_total = 0
        if self.notifier._enabled:
            self.log("Webhook notifications active")

    async def _start_async(self):
        await self.notifier.start()

    def on_player_death(self):
        if self.state:
            loc = (f"{self.state.player.x},{self.state.player.y}"
                   f" map{self.state.player.map_id}")
        else:
            loc = ""
        self.notifier.on_player_death(loc)

    def on_player_resurrect(self):
        self.notifier.on_player_resurrect()

    def on_skill_gain(self, skill_name: str, old_val: float, new_val: float):
        self.notifier.on_skill_gain(skill_name, old_val, new_val)

    def on_death(self, serial: int, name: str):
        # Track kills (non-player deaths)
        if self.state and serial != self.state.player.serial:
            self._kill_total += 1
            self.notifier.on_kill(name, self._kill_total)

    def on_item_looted(self, item, corpse_name: str):
        from game.items import ItemValueDB
        db = ItemValueDB()
        value = db.estimate_value(item.graphic, item.name, item.amount)
        self._loot_total += value
        self.notifier.on_loot_milestone(self._loot_total, item.name)

    def on_unload(self):
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self.notifier.stop())
        except Exception:
            pass
