"""
UO Headless Client — Main Entry Point

Handles:
  - TCP connection to UO login / game server
  - Login handshake and character selection
  - Optional login-server encryption (LoginCrypt)
  - Async read loop → packet parser
  - Async game loop → AI agent decision → command execution
  - Operator console (interactive terminal)
  - Web dashboard (http://localhost:8765)
  - Pathfinding support
"""

import asyncio
import struct
import logging
import time
import sys
from typing import Optional

from game.state import GameState
from client.packets import (
    build_login_packet, build_server_select,
    build_char_select,
)
from client.parser import PacketParser
from client.executor import CommandExecutor
from client.crypto import generate_seed, make_login_crypt, make_game_crypt, NullCrypt
from agent.bridge import AgentBridge
from agent.memory import MemorySystem
from game.journal import Journal, JournalCategory
from game.party import Party, parse_party_packet
from game.vendor import VendorManager
from game.gumps import GumpManager, parse_gump_packet, build_gump_response
from game.tactics import TacticsEngine, TacticsConfig, TacticsOutcome
from game.training import SkillTrainer
from utils.pathfinder import Pathfinder, PathWalker
from utils.console import OperatorConsole
from utils.dashboard import Dashboard
from utils.macros import MacroLibrary, MacroPlayer, MacroRecorder
from utils.plugins import PluginManager
from utils.api import RestAPI

logger = logging.getLogger("uo.client")


# ---------------------------------------------------------------------------
# UO Client
# ---------------------------------------------------------------------------
class UOClient:
    """
    Headless Ultima Online client driven by an autonomous AI agent.
    """

    def __init__(self, config: dict):
        self.config = config
        self.state = GameState()
        self.parser = PacketParser(self.state)
        self.executor: Optional[CommandExecutor] = None
        self.agent = AgentBridge(
            api_base=config.get("agent_api_base", "http://localhost:11434/v1"),
            model=config.get("agent_model", "mistral"),
            max_tokens=config.get("agent_max_tokens", 256),
            temperature=config.get("agent_temperature", 0.2),
            decision_interval=config.get("decision_interval", 2.0),
            memory_system=None,   # set after MemorySystem is created below
        )
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._running = False
        self._game_server_info: Optional[tuple] = None  # (ip, port)

        # Crypto
        login_host = config.get("login_host", "127.0.0.1")
        self._seed = generate_seed(login_host)
        encryption = config.get("encryption", False)
        self._login_crypt = make_login_crypt(self._seed, enabled=encryption)
        self._game_crypt  = NullCrypt()

        # Journal, party, vendor
        self.journal = Journal(max_entries=config.get("journal_max_entries", 500))
        self.party   = Party()
        self.vendor  = VendorManager()
        self.state.journal = self.journal
        self.state.party   = self.party
        self.state.vendor  = self.vendor

        # Combat tactics engine
        tactics_cfg = TacticsConfig(
            critical_hp_pct  = config.get("tactics_critical_hp",  20.0),
            low_hp_pct       = config.get("tactics_low_hp",       40.0),
            flee_hp_pct      = config.get("tactics_flee_hp",      15.0),
            auto_cure_poison = config.get("tactics_auto_cure",    True),
            auto_war_mode    = config.get("tactics_auto_war",     True),
            auto_accept_party= config.get("tactics_auto_party",   False),
        )
        self.tactics = TacticsEngine(config=tactics_cfg, journal=self.journal)

        # Macro system
        self.macro_library  = MacroLibrary(config.get("macro_dir", "macros"))
        self.macro_player   = MacroPlayer(lambda: self.executor)
        self.macro_recorder = MacroRecorder()

        # Plugin manager
        self.plugins = PluginManager(config.get("plugin_dir", "plugins"))

        # Pathfinding
        self.pathfinder = Pathfinder()
        self.path_walker = PathWalker()

        # Operator console
        self.console = OperatorConsole(
            state=self.state,
            executor_getter=lambda: self.executor,
            agent_bridge=self.agent,
        )

        # Web dashboard
        self.dashboard = Dashboard(
            state=self.state,
            executor_getter=lambda: self.executor,
            host=config.get("dashboard_host", "localhost"),
            port=config.get("dashboard_port", 8765),
        )

        # Memory system (goals + facts + episode summariser)
        self.memory = MemorySystem(
            api_base=config.get("agent_api_base", "http://localhost:11434/v1"),
            model=config.get("agent_model", "mistral"),
            summarise_every=config.get("memory_summarise_every", 20),
        )
        self.agent.memory = self.memory   # wire after creation

        # Gump manager
        self.gumps = GumpManager()

        # Skill trainer
        self.trainer = SkillTrainer(
            executor_getter=lambda: self.executor,
            state_getter=lambda: self.state,
            journal=self.journal,
        )
        training_plan = config.get("training_plan", {})
        if training_plan:
            self.trainer.add_goals(training_plan)

        # REST API
        self.api = RestAPI(
            state_getter=lambda: self.state,
            executor_getter=lambda: self.executor,
            console_getter=lambda: self.console,
            memory_getter=lambda: self.memory,
            macro_lib_getter=lambda: self.macro_library,
            macro_player_getter=lambda: self.macro_player,
            trainer_getter=lambda: self.trainer,
            plugin_manager_getter=lambda: self.plugins,
            host=config.get("api_host", "localhost"),
            port=config.get("api_port", 8766),
        )

        # State tracking for plugin events
        self._was_dead = False
        self._was_in_combat = False

        # Wire parser hooks for external systems
        self.parser._on_target_cursor  = self._on_target_cursor
        self.parser._gump_manager      = self.gumps
        self.parser._vendor_manager    = self.vendor
        self.parser._party             = self.party
        self.parser._journal           = self.journal
        self.parser._plugin_manager    = self.plugins

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _encrypt_send(self, data: bytes):
        self._writer.write(self._login_crypt.encrypt(data))

    def _game_send(self, data: bytes):
        self._writer.write(self._game_crypt.encrypt(data))

    async def connect_login(self):
        host = self.config["login_host"]
        port = self.config.get("login_port", 2593)
        logger.info(f"Connecting to login server {host}:{port}")
        self._reader, self._writer = await asyncio.open_connection(host, port)
        self.state.connected = True

        # Send seed (always plaintext)
        seed_bytes = struct.pack(">I", self._seed)
        self._writer.write(seed_bytes)
        await self._writer.drain()

        # Send account login (may be encrypted)
        login_pkt = build_login_packet(
            self.config["account"],
            self.config["password"]
        )
        self._encrypt_send(login_pkt)
        await self._writer.drain()
        logger.info(f"Login packet sent (seed={hex(self._seed)}, "
                    f"encryption={'on' if self.config.get('encryption') else 'off'})")

    async def connect_game(self, ip: str, port: int):
        logger.info(f"Connecting to game server {ip}:{port}")
        if self._writer:
            self._writer.close()
            await self._writer.wait_closed()
        self._reader, self._writer = await asyncio.open_connection(ip, port)
        self.executor = CommandExecutor(self.state, self._writer)

        # Game server seed (always plaintext)
        self._writer.write(struct.pack(">I", self._seed))
        await self._writer.drain()

        # Send character select
        self._writer.write(build_char_select(
            slot=self.config.get("character_slot", 0),
            char_name=self.config.get("character_name", ""),
        ))
        await self._writer.drain()
        logger.info("Character select sent")

    # ------------------------------------------------------------------
    # Read loop
    # ------------------------------------------------------------------
    async def _read_loop(self):
        """Continuously read bytes from server and feed into parser."""
        logger.info("Read loop started")
        while self._running:
            try:
                data = await asyncio.wait_for(self._reader.read(4096), timeout=30.0)
                if not data:
                    logger.warning("Server closed connection")
                    self._running = False
                    break
                self.parser.feed(data)
            except asyncio.TimeoutError:
                # Send keepalive ping
                if self.executor:
                    await self.executor.ping()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Read error: {e}", exc_info=True)
                self._running = False
                break

    # ------------------------------------------------------------------
    # Login handshake loop (runs until we get relayed to game server)
    # ------------------------------------------------------------------
    async def _login_loop(self) -> tuple:
        """
        Read packets until we get a relay (0x8C) packet.
        Returns (game_ip_str, game_port).
        """
        logger.info("Waiting for server list / relay...")
        relay_ip = None
        relay_port = None

        # Monkey-patch parser to capture relay info
        original_relay = self.parser._relay_server
        relay_event = asyncio.Event()

        def relay_hook(d):
            nonlocal relay_ip, relay_port
            original_relay(d)
            ip_bytes = d[1:5]
            port = struct.unpack_from(">H", d, 5)[0]
            relay_ip = ".".join(str(b) for b in ip_bytes)
            relay_port = port
            relay_event.set()

        self.parser._relay_server = relay_hook

        # Read until relay or server list
        server_list_event = asyncio.Event()
        original_server_list = self.parser._server_list

        def server_list_hook(d):
            original_server_list(d)
            server_list_event.set()

        self.parser._server_list = server_list_hook

        timeout = 10.0
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                data = await asyncio.wait_for(self._reader.read(4096), timeout=2.0)
                if not data:
                    raise ConnectionError("Login server disconnected")
                self.parser.feed(data)
            except asyncio.TimeoutError:
                pass

            if relay_event.is_set():
                logger.info(f"Relay received: {relay_ip}:{relay_port}")
                return relay_ip, relay_port

            if server_list_event.is_set():
                # Select first server
                logger.info("Server list received, selecting server 0")
                self._writer.write(build_server_select(0))
                await self._writer.drain()
                server_list_event.clear()

        raise TimeoutError("Did not receive relay from login server")

    # ------------------------------------------------------------------
    # Game loop
    # ------------------------------------------------------------------
    async def _game_loop(self):
        """Main AI-driven game loop."""
        logger.info("Game loop started — waiting for world entry...")
        interval = self.config.get("decision_interval", 2.0)

        # Load UO map data for true pathfinding (optional)
        mul_dir = self.config.get("mul_dir", "")
        if mul_dir:
            from game.mapdata import UOStaticMap
            uo_map = UOStaticMap()
            map_id = self.state.player.map_id or 0
            if uo_map.load(mul_dir, map_id):
                self.pathfinder = __import__(
                    "utils.pathfinder", fromlist=["Pathfinder"]
                ).Pathfinder(static_map=uo_map)
                logger.info(f"Pathfinder using full UO map data (map {map_id})")

        # Wait for login complete
        deadline = asyncio.get_event_loop().time() + 15.0
        while not self.state.logged_in:
            await asyncio.sleep(0.2)
            if asyncio.get_event_loop().time() > deadline:
                logger.error("Timed out waiting for login complete")
                return

        logger.info(f"Logged in as {self.state.player.name} at "
                    f"({self.state.player.x},{self.state.player.y})")

        # Open backpack to populate inventory
        if self.executor:
            await asyncio.sleep(1.0)
            await self.executor.open_backpack()

        await self.agent.start()

        while self._running:
            loop_start = asyncio.get_event_loop().time()

            # Push state to dashboard
            try:
                self.dashboard.push_state()
            except Exception:
                pass

            # Check console pause flag
            if not self.console.paused:
                try:
                    await self._tick()
                except Exception as e:
                    logger.error(f"Game tick error: {e}", exc_info=True)

            elapsed = asyncio.get_event_loop().time() - loop_start
            sleep_time = max(0.0, interval - elapsed)
            await asyncio.sleep(sleep_time)

    async def _tick(self):
        """Single decision tick — tactics → plugins → pathfinding → AI."""
        if not self.executor:
            return

        if self.state.player.is_dead:
            if not self._was_dead:
                self._was_dead = True
                self.plugins.dispatch_player_death()
                self.journal.death(self.state.player.name, self.state.player.serial)
            await self.executor.say("Please resurrect me!")
            await asyncio.sleep(5.0)
            return

        # Detect resurrection
        if self._was_dead and not self.state.player.is_dead:
            self._was_dead = False
            self.plugins.dispatch_player_resurrect()
            self.journal.system("Player resurrected")

        # ── Dispatch plugin pre_action override ──────────────────────
        self.plugins.dispatch_game_state(self.state)
        plugin_action = self.plugins.dispatch_pre_action(self.state)
        if plugin_action:
            result = await self.executor.execute(plugin_action)
            self.plugins.dispatch_agent_action(plugin_action, result.success, result.message)
            self.console.record_decision(plugin_action, result.message)
            self.dashboard.push_decision(plugin_action, result.message, result.success)
            return

        # ── Macro playback check ─────────────────────────────────────
        if self.macro_player.is_playing:
            return   # macro player runs independently

        # ── Tactics engine ────────────────────────────────────────────
        decision = self.tactics.evaluate(self.state)
        if decision.outcome == TacticsOutcome.WAIT:
            return
        if decision.outcome == TacticsOutcome.EXECUTE and decision.action:
            result = await self.executor.execute(decision.action)
            self.journal.add(JournalCategory.COMBAT,
                             f"[Tactics] {decision.reason} → {result.message}")
            self.console.record_decision(decision.action, result.message)
            self.dashboard.push_decision(decision.action, result.message, result.success)
            return

        # ── Pathfinding continuation ──────────────────────────────────
        if self.path_walker.has_path:
            next_dir = self.path_walker.next_step()
            if next_dir is not None:
                from client.packets import DIRECTION_NAMES
                dir_name = DIRECTION_NAMES.get(next_dir, "north").lower()
                await self.executor.move(dir_name)
                return
            else:
                self.path_walker.clear()

        # ── AI agent decision ─────────────────────────────────────────
        action = await self.agent.get_action(self.state)
        if action is None:
            logger.warning("No action from agent, skipping tick")
            return

        if action.get("action") == "navigate":
            await self._handle_navigate(action)
            return

        result = await self.executor.execute(action)
        self.plugins.dispatch_agent_action(action, result.success, result.message)
        self.console.record_decision(action, result.message)
        self.dashboard.push_decision(action, result.message, result.success)
        self.memory.record_decision(action, result.message, result.success)

        # Journal the action
        self.journal.add(
            JournalCategory.SYSTEM,
            f"[AI] {action.get('action','')} → {result.message}"
        )

        # Track combat state changes for plugins
        in_combat = len(self.state.get_attackers()) > 0
        if in_combat and not self._was_in_combat:
            attackers = self.state.get_attackers()
            if attackers:
                t = attackers[0]
                self.plugins.dispatch_combat_start(t.serial, t.name)
        elif not in_combat and self._was_in_combat:
            self.plugins.dispatch_combat_end()
        self._was_in_combat = in_combat

        if result.success:
            logger.info(f"✓ {result.message}")
        else:
            logger.warning(f"✗ {result.message}")

    async def _handle_navigate(self, action: dict):
        """Compute A* path to a goal and start walking."""
        gx = action.get("x", self.state.player.x)
        gy = action.get("y", self.state.player.y)
        start = (self.state.player.x, self.state.player.y)
        goal  = (int(gx), int(gy))
        blocked = {(m.x, m.y) for m in self.state.mobiles.values() if not m.is_dead}
        steps = self.pathfinder.find(start, goal, blocked)
        if steps:
            self.path_walker.set_path(steps, goal)
            logger.info(f"Pathfinding: {len(steps)} steps to ({gx},{gy})")
        else:
            logger.warning(f"No path found to ({gx},{gy})")

    # ------------------------------------------------------------------
    # Target cursor callback
    # ------------------------------------------------------------------
    def _on_target_cursor(self, target_id: int, target_type: int):
        """Called when server sends a target cursor request."""
        logger.debug(f"Target cursor pending: id={target_id} type={target_type}")
        # The game loop / executor will handle it on next spell cast

    # ------------------------------------------------------------------
    # Keepalive
    # ------------------------------------------------------------------
    async def _keepalive_loop(self):
        """Send a ping every 20 seconds to prevent server timeout."""
        while self._running:
            await asyncio.sleep(20)
            if self.executor and self._running:
                await self.executor.ping()

    # ------------------------------------------------------------------
    # Public: run
    # ------------------------------------------------------------------
    async def run(self):
        self._running = True
        try:
            # Load plugins before connecting
            self.plugins.discover_and_load(
                client=self, state=self.state, journal=self.journal
            )

            await self.connect_login()
            relay_ip, relay_port = await self._login_loop()
            await self.connect_game(relay_ip, relay_port)
            self.journal.system(f"Connected to {relay_ip}:{relay_port}")

            # Start dashboard and REST API
            if self.config.get("dashboard", True):
                await self.dashboard.start()
            if self.config.get("api", True):
                await self.api.start()

            # Start skill trainer if plan configured
            if self.trainer._goals and self.config.get("auto_train", False):
                await self.trainer.start()

            # Spawn tasks
            read_task       = asyncio.create_task(self._read_loop())
            game_task       = asyncio.create_task(self._game_loop())
            keepalive_task  = asyncio.create_task(self._keepalive_loop())
            tasks = [read_task, game_task, keepalive_task]

            # Operator console (only if stdin is a tty)
            if self.config.get("console", True) and sys.stdin.isatty():
                console_task = asyncio.create_task(self.console.run())
                tasks.append(console_task)

            await asyncio.gather(*tasks)

        except KeyboardInterrupt:
            logger.info("Shutdown requested")
        except Exception as e:
            logger.error(f"Fatal error: {e}", exc_info=True)
        finally:
            self._running = False
            self.plugins.unload_all()
            self.trainer.stop()
            await self.agent.stop()
            await self.dashboard.stop()
            await self.api.stop()
            self.console.stop()
            if self._writer:
                self._writer.close()
            logger.info("Client stopped")

    # ------------------------------------------------------------------
    # Status report (useful for debugging / monitoring)
    # ------------------------------------------------------------------
    def status_report(self) -> str:
        p = self.state.player
        lines = [
            f"=== UO Agent Status ===",
            f"Player:  {p.name} ({hex(p.serial)})",
            f"Pos:     ({p.x},{p.y},{p.z}) map={p.map_id}",
            f"HP:      {p.hits}/{p.max_hits} ({p.hits_pct:.0f}%)",
            f"Mana:    {p.mana}/{p.max_mana} ({p.mana_pct:.0f}%)",
            f"Stamina: {p.stamina}/{p.max_stamina}",
            f"Dead:    {p.is_dead}",
            f"Mobiles: {len(self.state.mobiles)} in world",
            f"Nearby:  {len(self.state.get_nearby_mobiles())}",
            f"Attackers: {len(self.state.get_attackers())}",
            f"Corpses: {len(self.state.get_nearby_corpses())} nearby",
        ]
        return "\n".join(lines)
