"""
Operator Console
Provides a live interactive terminal so a human operator can:
  - Pause / resume the AI agent
  - Inject one-off commands manually
  - Print current game state
  - Change the AI model or decision interval at runtime
  - Send chat messages as the player

Runs as an asyncio background task alongside the game loop.
"""

import asyncio
import json
import logging
import sys
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from client.executor import CommandExecutor
    from game.state import GameState

logger = logging.getLogger("uo.console")


HELP_TEXT = """
┌─────────────────────────────────────────────────────┐
│             UO Agent — Operator Console             │
└─────────────────────────────────────────────────────┘
Commands:
  status            Print current player status
  mobiles           List nearby mobiles
  backpack          List backpack contents
  equipment         List equipped items
  skills            List skills
  spellbook         List known spells

  pause             Pause AI agent decisions
  resume            Resume AI agent decisions
  step              Execute one AI decision manually
  interval <secs>   Set decision interval (e.g. interval 3.5)

  move <dir>        Move one step (n/ne/e/se/s/sw/w/nw)
  attack <serial>   Attack a mobile by hex serial
  cast <spell>      Cast a spell by name
  heal              Cast heal on self
  loot              Loot nearest corpse
  say <text>        Say something in game
  war               Toggle war mode

  cmd <json>        Execute raw JSON command
                    e.g. cmd {"action":"move","direction":"north"}

  history           Print recent AI decision history
  clear             Clear decision history
  help              Show this help
  quit / exit       Disconnect and exit
"""


class OperatorConsole:
    """
    Async readline loop that lets an operator control the client
    interactively while the AI agent runs in parallel.
    """

    def __init__(self,
                 state: "GameState",
                 executor_getter,   # callable -> CommandExecutor
                 agent_bridge):
        self.state = state
        self._executor_getter = executor_getter
        self.agent = agent_bridge
        self.paused = False
        self._history = []          # list of (action, result) tuples
        self._running = False

    @property
    def executor(self) -> Optional["CommandExecutor"]:
        return self._executor_getter()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def record_decision(self, action: dict, result_msg: str):
        """Called by game loop to record AI decisions."""
        self._history.append((action, result_msg))
        if len(self._history) > 50:
            self._history.pop(0)

    async def run(self):
        """Main console loop. Should be run as an asyncio task."""
        self._running = True
        loop = asyncio.get_event_loop()

        print("\n[Console] Operator console ready. Type 'help' for commands.\n")

        while self._running:
            try:
                # Read line without blocking the event loop
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                await self._handle(line)
            except asyncio.CancelledError:
                break
            except EOFError:
                break
            except Exception as e:
                print(f"[Console] Error: {e}")

    def stop(self):
        self._running = False

    # ------------------------------------------------------------------
    # Command parser
    # ------------------------------------------------------------------

    async def _handle(self, line: str):
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower() if parts else ""
        args = parts[1] if len(parts) > 1 else ""

        handlers = {
            "help":      self._cmd_help,
            "status":    self._cmd_status,
            "mobiles":   self._cmd_mobiles,
            "backpack":  self._cmd_backpack,
            "equipment": self._cmd_equipment,
            "skills":    self._cmd_skills,
            "spellbook": self._cmd_spellbook,
            "pause":     self._cmd_pause,
            "resume":    self._cmd_resume,
            "step":      self._cmd_step,
            "interval":  self._cmd_interval,
            "move":      self._cmd_move,
            "attack":    self._cmd_attack,
            "cast":      self._cmd_cast,
            "heal":      self._cmd_heal,
            "loot":      self._cmd_loot,
            "say":       self._cmd_say,
            "war":       self._cmd_war,
            "cmd":       self._cmd_raw,
            "history":   self._cmd_history,
            "clear":     self._cmd_clear,
            "quit":      self._cmd_quit,
            "exit":      self._cmd_quit,
        }

        handler = handlers.get(cmd)
        if handler:
            await handler(args)
        else:
            print(f"[Console] Unknown command: {cmd!r}. Type 'help'.")

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    async def _cmd_help(self, _):
        print(HELP_TEXT)

    async def _cmd_status(self, _):
        p = self.state.player
        print(f"""
─── Player Status ────────────────────────────────────
  Name:    {p.name}  ({hex(p.serial)})
  Pos:     ({p.x}, {p.y}, {p.z})  map={p.map_id}
  HP:      {p.hits}/{p.max_hits}  ({p.hits_pct:.0f}%)
  Mana:    {p.mana}/{p.max_mana}  ({p.mana_pct:.0f}%)
  Stamina: {p.stamina}/{p.max_stamina}
  STR/DEX/INT: {p.str_}/{p.dex}/{p.int_}
  Gold:    {p.gold}   Weight: {p.weight}/{p.max_weight}
  Dead:    {p.is_dead}   Poisoned: {p.is_poisoned}
  War Mode: {p.in_war_mode}
  Agent:   {'PAUSED' if self.paused else 'RUNNING'}
──────────────────────────────────────────────────────""")

    async def _cmd_mobiles(self, _):
        mobs = self.state.get_nearby_mobiles(radius=20)
        if not mobs:
            print("[Console] No mobiles nearby.")
            return
        print(f"\n─── Nearby Mobiles ({len(mobs)}) ─────")
        for m in mobs:
            dist = m.distance_to(self.state.player.x, self.state.player.y)
            atk = " *** ATTACKING ***" if m.is_attacking_player else ""
            print(f"  {m.name:<24} {m.notoriety_label:<12} {m.alignment:<8} "
                  f"HP:{m.hits_pct:5.1f}%  dist:{dist}  {hex(m.serial)}{atk}")
        print()

    async def _cmd_backpack(self, _):
        items = self.state.backpack_items()
        if not items:
            print("[Console] Backpack is empty (or not yet loaded — try 'open backpack').")
            return
        print(f"\n─── Backpack ({len(items)} items) ─────────────")
        for item in items:
            print(f"  {item.name or '(unnamed)':<30} x{item.amount:<5} {hex(item.serial)}")
        print()

    async def _cmd_equipment(self, _):
        items = self.state.equipped_items()
        if not items:
            print("[Console] No items equipped.")
            return
        print(f"\n─── Equipment ─────────────────────────────────")
        for item in items:
            print(f"  [{item.layer_name:<15}] {item.name or hex(item.graphic):<30} {hex(item.serial)}")
        print()

    async def _cmd_skills(self, _):
        skills = self.state.skill_summary()
        if not skills:
            print("[Console] No skill data yet.")
            return
        print(f"\n─── Skills ────────────────────────────────────")
        for s in sorted(skills, key=lambda x: -x["value"]):
            bar_len = int(s["value"] / 5)
            bar = "█" * bar_len + "░" * (20 - bar_len)
            print(f"  {s['name']:<28} {bar}  {s['value']:6.1f}")
        print()

    async def _cmd_spellbook(self, _):
        sb = self.state.spellbook
        if not sb:
            print("[Console] No spellbook data. Double-click your spellbook in-game.")
            return
        spells = sb.known_spells_info()
        print(f"\n─── Spellbook ({len(spells)} spells) ───────────────────")
        by_circle = {}
        for sp in spells:
            c = sp.get("circle", 0)
            by_circle.setdefault(c, []).append(sp)
        for circle in sorted(by_circle):
            print(f"  Circle {circle}:")
            for sp in by_circle[circle]:
                school = sp.get("school", "")
                print(f"    {sp['name']:<30}  [{school}]  id={sp['id']}")
        print()

    async def _cmd_pause(self, _):
        self.paused = True
        print("[Console] AI agent PAUSED.")

    async def _cmd_resume(self, _):
        self.paused = False
        print("[Console] AI agent RESUMED.")

    async def _cmd_step(self, _):
        """Force one AI decision even if paused."""
        if not self.executor:
            print("[Console] Executor not ready.")
            return
        old = self.paused
        self.paused = True
        print("[Console] Requesting one AI decision...")
        action = await self.agent.get_action(self.state)
        if action:
            result = await self.executor.execute(action)
            print(f"[Console] Action: {action}")
            print(f"[Console] Result: {result.message}")
            self.record_decision(action, result.message)
        else:
            print("[Console] Agent returned no action.")
        self.paused = old

    async def _cmd_interval(self, args):
        try:
            secs = float(args.strip())
            self.agent.decision_interval = secs
            print(f"[Console] Decision interval set to {secs}s")
        except (ValueError, AttributeError):
            print("[Console] Usage: interval <seconds>")

    async def _cmd_move(self, args):
        if not self.executor:
            return
        direction = args.strip() or "north"
        result = await self.executor.move(direction)
        print(f"[Console] {result.message}")

    async def _cmd_attack(self, args):
        if not self.executor:
            return
        try:
            serial = int(args.strip(), 16)
            result = await self.executor.attack(serial)
            print(f"[Console] {result.message}")
        except ValueError:
            result = await self.executor.attack_nearest_enemy()
            print(f"[Console] {result.message}")

    async def _cmd_cast(self, args):
        if not self.executor:
            return
        result = await self.executor.cast_spell_by_name(args.strip())
        print(f"[Console] {result.message}")

    async def _cmd_heal(self, _):
        if not self.executor:
            return
        result = await self.executor.cast_spell_by_name(
            "greater heal",
            target_serial=self.state.player.serial
        )
        print(f"[Console] {result.message}")

    async def _cmd_loot(self, _):
        if not self.executor:
            return
        result = await self.executor.loot_all_from_nearest_corpse()
        print(f"[Console] {result.message}")

    async def _cmd_say(self, args):
        if not self.executor:
            return
        result = await self.executor.say(args)
        print(f"[Console] {result.message}")

    async def _cmd_war(self, _):
        if not self.executor:
            return
        new_mode = not self.state.war_mode
        result = await self.executor.set_war_mode(new_mode)
        print(f"[Console] {result.message}")

    async def _cmd_raw(self, args):
        if not self.executor:
            return
        try:
            action = json.loads(args)
            result = await self.executor.execute(action)
            print(f"[Console] {result.message}")
        except json.JSONDecodeError as e:
            print(f"[Console] JSON error: {e}")

    async def _cmd_history(self, _):
        if not self._history:
            print("[Console] No decision history.")
            return
        print(f"\n─── Last {min(10, len(self._history))} AI decisions ──────────")
        for action, result in self._history[-10:]:
            print(f"  {action}  →  {result}")
        print()

    async def _cmd_clear(self, _):
        self._history.clear()
        print("[Console] History cleared.")

    async def _cmd_quit(self, _):
        print("[Console] Shutting down...")
        self._running = False
        # Signal parent to stop
        raise KeyboardInterrupt
