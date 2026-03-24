"""
Plugin Architecture
Allows third-party code to hook into the UO agent without modifying core files.

A plugin is a Python module placed in the `plugins/` directory that defines
a class inheriting from `BasePlugin`. Plugins are auto-discovered and loaded
at startup.

Plugin hooks:
  on_load()              Called once when the plugin is registered
  on_game_state(state)   Called each tick with the current game state
  on_packet(pid, data)   Called for every server packet received
  on_speech(name, text)  Called when any mobile speaks
  on_death(serial, name) Called when any mobile (including player) dies
  on_skill_gain(name, old, new) Called when a skill increases
  on_item_looted(item)   Called when an item is looted
  on_agent_action(action, result) Called after the AI executes any action
  on_pre_action(state)   Called before AI is consulted; can return an override action dict or None
"""

import importlib
import importlib.util
import inspect
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from game.state import GameState, Item

logger = logging.getLogger("uo.plugins")


# ---------------------------------------------------------------------------
# Base plugin class
# ---------------------------------------------------------------------------

class BasePlugin:
    """
    Base class for all UO agent plugins.
    Override any methods you need. Unimplemented hooks are no-ops.

    Attributes set by the PluginManager after load:
        client  – reference to the UOClient instance
        state   – reference to the GameState instance
        journal – reference to the Journal instance (if available)
    """

    # Metadata (set in subclass)
    name:        str = "Unnamed Plugin"
    version:     str = "0.1.0"
    description: str = ""
    author:      str = ""

    def __init__(self):
        self.client  = None
        self.state   = None
        self.journal = None
        self.enabled = True

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def on_load(self):
        """Called once after the plugin is instantiated and wired up."""
        pass

    def on_unload(self):
        """Called when the plugin is disabled or the client shuts down."""
        pass

    # ------------------------------------------------------------------
    # Game state hooks
    # ------------------------------------------------------------------

    def on_game_state(self, state: "GameState"):
        """
        Called every decision tick with the full game state.
        Use for passive monitoring (tracking kills, timing events, etc.).
        """
        pass

    def on_pre_action(self, state: "GameState") -> Optional[Dict[str, Any]]:
        """
        Called BEFORE the AI agent is consulted each tick.
        Return a dict action to override the AI, or None to pass through.

        Example — auto-bandage when low on HP:
            if state.player.hits_pct < 40:
                return {"action": "use_skill", "skill": "Healing"}
        """
        return None

    def on_agent_action(self, action: Dict[str, Any], success: bool, message: str):
        """Called after the AI executes an action (result is available)."""
        pass

    # ------------------------------------------------------------------
    # Event hooks
    # ------------------------------------------------------------------

    def on_packet(self, pid: int, data: bytes):
        """Raw packet hook — called for every server packet."""
        pass

    def on_speech(self, speaker_name: str, text: str, serial: int = 0):
        """Called when any mobile says something."""
        pass

    def on_system_message(self, text: str):
        """Called when the server sends a system/overhead message."""
        pass

    def on_death(self, serial: int, name: str):
        """Called when any mobile dies (including the player)."""
        pass

    def on_player_death(self):
        """Convenience hook called specifically when the player character dies."""
        pass

    def on_player_resurrect(self):
        """Called when the player transitions from dead → alive."""
        pass

    def on_skill_gain(self, skill_name: str, old_value: float, new_value: float):
        """Called when any skill increases."""
        pass

    def on_item_looted(self, item: "Item", from_corpse_name: str):
        """Called when an item is successfully looted."""
        pass

    def on_combat_start(self, target_serial: int, target_name: str):
        """Called when the player begins attacking a mobile."""
        pass

    def on_combat_end(self):
        """Called when the player stops being in combat (no attackers)."""
        pass

    def on_level_up(self, stat_name: str, old_val: int, new_val: int):
        """Called when a stat increases (STR/DEX/INT)."""
        pass

    def on_party_invite(self, inviter_serial: int):
        """Called when a party invite is received."""
        pass

    def on_vendor_open(self, vendor_serial: int, vendor_name: str):
        """Called when a vendor gump opens."""
        pass

    # ------------------------------------------------------------------
    # Helper: send to console log
    # ------------------------------------------------------------------

    def log(self, message: str, level: str = "info"):
        fn = getattr(logger, level, logger.info)
        fn(f"[{self.name}] {message}")


# ---------------------------------------------------------------------------
# Plugin manager
# ---------------------------------------------------------------------------

class PluginManager:
    """
    Discovers, loads, and dispatches hooks to all active plugins.
    """

    def __init__(self, plugin_dir: str = "plugins"):
        self._plugins: List[BasePlugin] = []
        self._plugin_dir = Path(plugin_dir)
        self._plugin_dir.mkdir(exist_ok=True)
        # Write an empty __init__.py so plugins can import each other
        init = self._plugin_dir / "__init__.py"
        if not init.exists():
            init.write_text("# UO Agent plugins\n")

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def discover_and_load(self, client=None, state=None, journal=None) -> int:
        """
        Scan plugin_dir for .py files and load any BasePlugin subclasses found.
        Returns the number of plugins successfully loaded.
        """
        count = 0
        for path in sorted(self._plugin_dir.glob("*.py")):
            if path.stem.startswith("_"):
                continue
            try:
                count += self._load_file(path, client, state, journal)
            except Exception as e:
                logger.error(f"Failed to load plugin {path.name}: {e}", exc_info=True)
        logger.info(f"Loaded {count} plugin(s) from {self._plugin_dir}")
        return count

    def _load_file(self, path: Path, client, state, journal) -> int:
        spec = importlib.util.spec_from_file_location(
            f"plugins.{path.stem}", path
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[f"plugins.{path.stem}"] = module
        spec.loader.exec_module(module)

        count = 0
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, BasePlugin) and obj is not BasePlugin:
                try:
                    plugin = obj()
                    self._wire(plugin, client, state, journal)
                    plugin.on_load()
                    self._plugins.append(plugin)
                    logger.info(f"Plugin loaded: {plugin.name} v{plugin.version}")
                    count += 1
                except Exception as e:
                    logger.error(f"Error instantiating {name}: {e}", exc_info=True)
        return count

    def register(self, plugin: BasePlugin, client=None, state=None, journal=None):
        """Register a plugin instance directly (for programmatic use)."""
        self._wire(plugin, client, state, journal)
        plugin.on_load()
        self._plugins.append(plugin)
        logger.info(f"Plugin registered: {plugin.name}")

    def _wire(self, plugin: BasePlugin, client, state, journal):
        plugin.client  = client
        plugin.state   = state
        plugin.journal = journal

    def unload_all(self):
        for p in self._plugins:
            try:
                p.on_unload()
            except Exception as e:
                logger.warning(f"Plugin {p.name} on_unload error: {e}")
        self._plugins.clear()

    @property
    def plugins(self) -> List[BasePlugin]:
        return [p for p in self._plugins if p.enabled]

    # ------------------------------------------------------------------
    # Hook dispatchers
    # ------------------------------------------------------------------

    def dispatch_game_state(self, state):
        for p in self.plugins:
            try: p.on_game_state(state)
            except Exception as e: logger.warning(f"{p.name}.on_game_state: {e}")

    def dispatch_pre_action(self, state) -> Optional[Dict[str, Any]]:
        """Returns the first non-None action from any plugin."""
        for p in self.plugins:
            try:
                result = p.on_pre_action(state)
                if result is not None:
                    logger.debug(f"Plugin {p.name} overrode action: {result}")
                    return result
            except Exception as e:
                logger.warning(f"{p.name}.on_pre_action: {e}")
        return None

    def dispatch_agent_action(self, action: dict, success: bool, message: str):
        for p in self.plugins:
            try: p.on_agent_action(action, success, message)
            except Exception as e: logger.warning(f"{p.name}.on_agent_action: {e}")

    def dispatch_packet(self, pid: int, data: bytes):
        for p in self.plugins:
            try: p.on_packet(pid, data)
            except Exception as e: logger.warning(f"{p.name}.on_packet: {e}")

    def dispatch_speech(self, speaker: str, text: str, serial: int = 0):
        for p in self.plugins:
            try: p.on_speech(speaker, text, serial)
            except Exception as e: logger.warning(f"{p.name}.on_speech: {e}")

    def dispatch_death(self, serial: int, name: str):
        for p in self.plugins:
            try: p.on_death(serial, name)
            except Exception as e: logger.warning(f"{p.name}.on_death: {e}")

    def dispatch_player_death(self):
        for p in self.plugins:
            try: p.on_player_death()
            except Exception as e: logger.warning(f"{p.name}.on_player_death: {e}")

    def dispatch_player_resurrect(self):
        for p in self.plugins:
            try: p.on_player_resurrect()
            except Exception as e: logger.warning(f"{p.name}.on_player_resurrect: {e}")

    def dispatch_skill_gain(self, skill_name: str, old_val: float, new_val: float):
        for p in self.plugins:
            try: p.on_skill_gain(skill_name, old_val, new_val)
            except Exception as e: logger.warning(f"{p.name}.on_skill_gain: {e}")

    def dispatch_item_looted(self, item, corpse_name: str):
        for p in self.plugins:
            try: p.on_item_looted(item, corpse_name)
            except Exception as e: logger.warning(f"{p.name}.on_item_looted: {e}")

    def dispatch_combat_start(self, serial: int, name: str):
        for p in self.plugins:
            try: p.on_combat_start(serial, name)
            except Exception as e: logger.warning(f"{p.name}.on_combat_start: {e}")

    def dispatch_combat_end(self):
        for p in self.plugins:
            try: p.on_combat_end()
            except Exception as e: logger.warning(f"{p.name}.on_combat_end: {e}")

    def dispatch_vendor_open(self, serial: int, name: str):
        for p in self.plugins:
            try: p.on_vendor_open(serial, name)
            except Exception as e: logger.warning(f"{p.name}.on_vendor_open: {e}")

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    def list_plugins(self) -> List[dict]:
        return [
            {
                "name":        p.name,
                "version":     p.version,
                "description": p.description,
                "author":      p.author,
                "enabled":     p.enabled,
            }
            for p in self._plugins
        ]
