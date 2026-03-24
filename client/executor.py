"""
Command Executor
Translates structured commands from the AI agent into UO protocol packets
and sends them via the network connection.
"""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from game.state import GameState
from client.packets import (
    Direction, Layer, SPELL_NAME_TO_ID, SPELLS,
    build_walk_request, build_double_click, build_single_click,
    build_attack_request, build_wear_item, build_pickup_item,
    build_drop_item, build_target_response, build_cast_spell_macro,
    build_speech, build_ping,
)

logger = logging.getLogger("uo.executor")


class CommandResult:
    def __init__(self, success: bool, message: str = ""):
        self.success = success
        self.message = message

    def __repr__(self):
        return f"CommandResult(success={self.success}, msg={self.message!r})"


class CommandExecutor:
    """
    Translates high-level agent commands to raw UO packets.

    All send_* methods are async and write directly to the asyncio writer.
    Commands are rate-limited per UO server expectations.
    """

    WALK_DELAY   = 0.15   # seconds between walk packets
    ACTION_DELAY = 0.25   # seconds between general actions
    SPELL_DELAY  = 0.5    # seconds between spells

    def __init__(self, state: GameState, writer: asyncio.StreamWriter):
        self.state = state
        self.writer = writer
        self._last_action = 0.0
        self._last_walk = 0.0
        self._pending_target_callback = None  # set when we need a target response

    # ------------------------------------------------------------------
    # Core send
    # ------------------------------------------------------------------
    def _send(self, data: bytes):
        self.writer.write(data)

    async def _throttled_send(self, data: bytes, delay: float = 0.25):
        now = time.monotonic()
        wait = delay - (now - self._last_action)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_action = time.monotonic()
        self._send(data)
        await self.writer.drain()

    # ------------------------------------------------------------------
    # Movement
    # ------------------------------------------------------------------
    async def move(self, direction: str) -> CommandResult:
        if self.state.player.is_dead:
            return CommandResult(False, "Cannot move while dead.")
        dir_map = {
            "north": Direction.NORTH, "n": Direction.NORTH,
            "northeast": Direction.NORTHEAST, "ne": Direction.NORTHEAST,
            "east": Direction.EAST, "e": Direction.EAST,
            "southeast": Direction.SOUTHEAST, "se": Direction.SOUTHEAST,
            "south": Direction.SOUTH, "s": Direction.SOUTH,
            "southwest": Direction.SOUTHWEST, "sw": Direction.SOUTHWEST,
            "west": Direction.WEST, "w": Direction.WEST,
            "northwest": Direction.NORTHWEST, "nw": Direction.NORTHWEST,
        }
        d = dir_map.get(direction.lower())
        if d is None:
            return CommandResult(False, f"Unknown direction: {direction}")

        now = time.monotonic()
        wait = self.WALK_DELAY - (now - self._last_walk)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_walk = time.monotonic()

        seq = self.state.next_sequence()
        self._send(build_walk_request(int(d), seq))
        await self.writer.drain()
        return CommandResult(True, f"Moving {direction}")

    async def run(self, direction: str) -> CommandResult:
        """Walk with running flag set."""
        dir_map = {
            "north": Direction.NORTH, "n": Direction.NORTH,
            "east": Direction.EAST, "e": Direction.EAST,
            "south": Direction.SOUTH, "s": Direction.SOUTH,
            "west": Direction.WEST, "w": Direction.WEST,
        }
        d = dir_map.get(direction.lower())
        if d is None:
            return CommandResult(False, f"Unknown direction: {direction}")
        seq = self.state.next_sequence()
        self._send(build_walk_request(int(d) | int(Direction.RUNNING), seq))
        await self.writer.drain()
        return CommandResult(True, f"Running {direction}")

    # ------------------------------------------------------------------
    # Combat
    # ------------------------------------------------------------------
    async def attack(self, target_serial: int) -> CommandResult:
        if self.state.player.is_dead:
            return CommandResult(False, "Cannot attack while dead.")
        mob = self.state.mobiles.get(target_serial)
        if not mob:
            return CommandResult(False, f"Mobile {hex(target_serial)} not found.")
        await self._throttled_send(build_attack_request(target_serial), self.ACTION_DELAY)
        return CommandResult(True, f"Attacking {mob.name}")

    async def attack_nearest_enemy(self) -> CommandResult:
        """Attack the nearest evil/criminal mobile that is alive."""
        if self.state.player.is_dead:
            return CommandResult(False, "Cannot attack while dead.")
        mobs = self.state.get_nearby_mobiles()
        for mob in mobs:
            if mob.alignment in ("evil",) and not mob.is_dead:
                return await self.attack(mob.serial)
        return CommandResult(False, "No nearby enemies found.")

    async def set_war_mode(self, enabled: bool) -> CommandResult:
        """Toggle war mode on/off."""
        mode_byte = 0x01 if enabled else 0x00
        pkt = bytes([0x72, mode_byte, 0x00, 0x32, 0x00])
        await self._throttled_send(pkt, self.ACTION_DELAY)
        self.state.war_mode = enabled
        self.state.player.in_war_mode = enabled
        return CommandResult(True, f"War mode {'ON' if enabled else 'OFF'}")

    # ------------------------------------------------------------------
    # Item interaction
    # ------------------------------------------------------------------
    async def use_item(self, serial: int) -> CommandResult:
        """Double-click an item or mobile."""
        await self._throttled_send(build_double_click(serial), self.ACTION_DELAY)
        return CommandResult(True, f"Used {hex(serial)}")

    async def look_at(self, serial: int) -> CommandResult:
        """Single-click to look at something."""
        await self._throttled_send(build_single_click(serial), self.ACTION_DELAY)
        return CommandResult(True, f"Looking at {hex(serial)}")

    async def equip_item(self, item_serial: int, layer: Optional[int] = None) -> CommandResult:
        """
        Pick up an item from backpack and wear it.
        If layer is None we try to infer from the item's layer field.
        """
        if self.state.player.is_dead:
            return CommandResult(False, "Cannot equip while dead.")
        item = self.state.backpack.get(item_serial)
        if not item:
            return CommandResult(False, f"Item {hex(item_serial)} not in backpack.")
        target_layer = layer if layer is not None else item.layer
        if target_layer == 0:
            return CommandResult(False, "Unknown layer for this item.")
        # Pick up first
        await self._throttled_send(build_pickup_item(item_serial), self.ACTION_DELAY)
        await asyncio.sleep(0.1)
        # Wear to layer
        await self._throttled_send(
            build_wear_item(item_serial, target_layer, self.state.player.serial),
            self.ACTION_DELAY
        )
        return CommandResult(True, f"Equipped {item.name or hex(item_serial)}")

    async def unequip_item(self, layer: int) -> CommandResult:
        """Remove equipped item to backpack."""
        if self.state.player.is_dead:
            return CommandResult(False, "Cannot unequip while dead.")
        item = self.state.equipment.get(layer)
        if not item:
            return CommandResult(False, f"Nothing equipped in layer {layer}.")
        if self.state.backpack_serial == 0:
            return CommandResult(False, "Backpack serial unknown.")
        # Pick up from body and drop into backpack
        await self._throttled_send(build_pickup_item(item.serial), self.ACTION_DELAY)
        await asyncio.sleep(0.1)
        await self._throttled_send(
            build_drop_item(item.serial, 0, 0, 0, self.state.backpack_serial),
            self.ACTION_DELAY
        )
        return CommandResult(True, f"Unequipped {item.name or hex(item.serial)}")

    async def pick_up(self, item_serial: int, amount: int = 1) -> CommandResult:
        """Pick up a world item."""
        await self._throttled_send(build_pickup_item(item_serial, amount), self.ACTION_DELAY)
        return CommandResult(True, f"Picking up {hex(item_serial)} x{amount}")

    async def drop_to_ground(self, item_serial: int) -> CommandResult:
        p = self.state.player
        await self._throttled_send(
            build_drop_item(item_serial, p.x, p.y, p.z), self.ACTION_DELAY
        )
        return CommandResult(True, f"Dropped {hex(item_serial)}")

    # ------------------------------------------------------------------
    # Looting
    # ------------------------------------------------------------------
    async def open_corpse(self, corpse_serial: int) -> CommandResult:
        """Double-click a corpse to open it."""
        corpse = self.state.corpses.get(corpse_serial)
        if not corpse:
            return CommandResult(False, f"Corpse {hex(corpse_serial)} not found.")
        await self._throttled_send(build_double_click(corpse_serial), self.ACTION_DELAY)
        return CommandResult(True, f"Opening {corpse.name}")

    async def loot_item_from_corpse(self, item_serial: int,
                                    corpse_serial: int) -> CommandResult:
        """Move a specific item from an open corpse to backpack."""
        if self.state.backpack_serial == 0:
            return CommandResult(False, "Backpack serial unknown.")
        await self._throttled_send(build_pickup_item(item_serial), self.ACTION_DELAY)
        await asyncio.sleep(0.1)
        await self._throttled_send(
            build_drop_item(item_serial, 0, 0, 0, self.state.backpack_serial),
            self.ACTION_DELAY
        )
        return CommandResult(True, f"Looted {hex(item_serial)} from corpse")

    async def loot_all_from_nearest_corpse(self) -> CommandResult:
        """Open nearest corpse and loot all visible items."""
        corpses = self.state.get_nearby_corpses()
        if not corpses:
            return CommandResult(False, "No nearby corpses.")
        corpse = corpses[0]
        await self.open_corpse(corpse.serial)
        await asyncio.sleep(0.5)   # wait for container contents packet
        results = []
        for item in list(corpse.contents):
            r = await self.loot_item_from_corpse(item.serial, corpse.serial)
            results.append(r.message)
            await asyncio.sleep(0.15)
        return CommandResult(True, f"Looted {len(results)} items from {corpse.name}")

    # ------------------------------------------------------------------
    # Spellcasting
    # ------------------------------------------------------------------
    async def cast_spell_by_id(self, spell_id: int,
                                target_serial: Optional[int] = None,
                                target_x: int = 0, target_y: int = 0,
                                target_z: int = 0) -> CommandResult:
        if self.state.player.is_dead:
            return CommandResult(False, "Cannot cast spells while dead.")
        if self.state.player.mana == 0:
            return CommandResult(False, "No mana.")
        if spell_id not in SPELLS:
            return CommandResult(False, f"Unknown spell id {spell_id}.")
        spell_name, _, circle = SPELLS[spell_id]
        if self.state.spellbook and not self.state.spellbook.has_spell(spell_id):
            return CommandResult(False, f"Spell {spell_name} not in spellbook.")

        await self._throttled_send(build_cast_spell_macro(spell_id), self.SPELL_DELAY)

        # If spell needs a target, schedule the response
        if target_serial is not None:
            await asyncio.sleep(0.2)
            await self._send_target(target_serial, target_x, target_y, target_z)
        return CommandResult(True, f"Casting {spell_name} (circle {circle})")

    async def cast_spell_by_name(self, spell_name: str,
                                  target_serial: Optional[int] = None,
                                  target_x: int = 0, target_y: int = 0,
                                  target_z: int = 0) -> CommandResult:
        spell_id = SPELL_NAME_TO_ID.get(spell_name.lower())
        if spell_id is None:
            return CommandResult(False, f"Unknown spell: {spell_name}")
        return await self.cast_spell_by_id(
            spell_id, target_serial, target_x, target_y, target_z
        )

    async def _send_target(self, serial: int, x: int = 0, y: int = 0,
                           z: int = 0, graphic: int = 0):
        if self.state.target_id is None:
            return
        pkt = build_target_response(
            self.state.target_id,
            self.state.target_type or 0,
            serial, x, y, z, graphic
        )
        await self._throttled_send(pkt, 0.1)
        self.state.target_id = None

    async def respond_to_target(self, serial: int = 0,
                                 x: int = 0, y: int = 0,
                                 z: int = 0) -> CommandResult:
        """Manually respond to a pending target cursor."""
        if self.state.target_id is None:
            return CommandResult(False, "No pending target cursor.")
        await self._send_target(serial, x, y, z)
        return CommandResult(True, "Target sent.")

    # ------------------------------------------------------------------
    # Communication
    # ------------------------------------------------------------------
    async def say(self, text: str) -> CommandResult:
        await self._throttled_send(build_speech(text, 0x01), self.ACTION_DELAY)
        return CommandResult(True, f"Said: {text}")

    async def yell(self, text: str) -> CommandResult:
        await self._throttled_send(build_speech(text, 0x02), self.ACTION_DELAY)
        return CommandResult(True, f"Yelled: {text}")

    async def emote(self, text: str) -> CommandResult:
        await self._throttled_send(build_speech(f"*{text}*", 0x03), self.ACTION_DELAY)
        return CommandResult(True, f"Emoted: {text}")

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------
    async def open_backpack(self) -> CommandResult:
        """Double-click player to open their backpack."""
        if self.state.player.serial == 0:
            return CommandResult(False, "Player serial unknown.")
        # backpack is typically at layer 21; find it
        bp = self.state.equipment.get(int(Layer.BACKPACK))
        serial = bp.serial if bp else self.state.player.serial
        await self._throttled_send(build_double_click(serial), self.ACTION_DELAY)
        return CommandResult(True, "Opened backpack")

    async def use_skill(self, skill_name: str) -> CommandResult:
        """Activate a skill via macro packet."""
        from game.skills import SKILL_NAMES
        skill_id = None
        for sid, sname in SKILL_NAMES.items():
            if sname.lower() == skill_name.lower():
                skill_id = sid
                break
        if skill_id is None:
            return CommandResult(False, f"Unknown skill: {skill_name}")
        # Macro 0x24 = use skill
        payload = str(skill_id).encode("ascii")
        length = 1 + 2 + 2 + len(payload) + 1
        pkt = bytearray(length)
        pkt[0] = 0x12
        import struct
        struct.pack_into(">H", pkt, 1, length)
        pkt[3] = 0x24
        pkt[4:4+len(payload)] = payload
        await self._throttled_send(bytes(pkt), self.ACTION_DELAY)
        return CommandResult(True, f"Using skill: {skill_name}")

    async def gump_response(self, serial: int, gump_id: int,
                             button_id: int,
                             switches: Optional[List[int]] = None,
                             text_entries: Optional[List[Tuple[int, str]]] = None
                             ) -> CommandResult:
        """Respond to an open gump dialog."""
        from game.gumps import build_gump_response as _bgr
        pkt = _bgr(serial, gump_id, button_id, switches, text_entries)
        await self._throttled_send(pkt, self.ACTION_DELAY)
        return CommandResult(True, f"Gump response: button {button_id}")

    async def close_gump(self, serial: int, gump_id: int) -> CommandResult:
        from game.gumps import build_close_gump
        await self._throttled_send(build_close_gump(serial, gump_id), self.ACTION_DELAY)
        return CommandResult(True, "Gump closed")

    async def vendor_buy(self, items: List[Dict]) -> CommandResult:
        """
        Buy named items from the active vendor session.
        items: [{"name": "...", "qty": 1}, ...]
        """
        vendor = self.state.vendor
        if not vendor or not vendor.active_session:
            return CommandResult(False, "No active vendor session")
        purchases = [(i.get("name", ""), i.get("qty", 1)) for i in items]
        pkt = vendor.buy_items(purchases, self.state.player.gold)
        if pkt is None:
            return CommandResult(False, "Could not build purchase (items not found or insufficient gold)")
        self._send(pkt)
        await self.writer.drain()
        return CommandResult(True, f"Bought {len(purchases)} item(s)")

    async def vendor_sell_item(self, item_name: str) -> CommandResult:
        vendor = self.state.vendor
        if not vendor or not vendor.active_session:
            return CommandResult(False, "No active vendor session")
        pkt = vendor.sell_all_by_name(item_name)
        if pkt is None:
            return CommandResult(False, f"Item {item_name!r} not in sell list")
        self._send(pkt)
        await self.writer.drain()
        return CommandResult(True, f"Selling {item_name}")

    async def party_say(self, text: str, target_serial: int = 0) -> CommandResult:
        from game.party import build_party_message
        pkt = build_party_message(text, target_serial)
        await self._throttled_send(pkt, self.ACTION_DELAY)
        return CommandResult(True, f"Party: {text}")

    async def accept_party_invite(self) -> CommandResult:
        party = self.state.party
        if not party or not party.pending_invite_from:
            return CommandResult(False, "No pending party invite")
        from game.party import build_party_accept
        pkt = build_party_accept(party.pending_invite_from)
        await self._throttled_send(pkt, self.ACTION_DELAY)
        party.pending_invite_from = None
        return CommandResult(True, "Party invite accepted")

    async def decline_party_invite(self) -> CommandResult:
        party = self.state.party
        if not party or not party.pending_invite_from:
            return CommandResult(False, "No pending party invite")
        from game.party import build_party_decline
        pkt = build_party_decline(party.pending_invite_from)
        await self._throttled_send(pkt, self.ACTION_DELAY)
        party.pending_invite_from = None
        return CommandResult(True, "Party invite declined")

    async def ping(self) -> CommandResult:
        self._send(build_ping(self.state.sequence))
        await self.writer.drain()
        return CommandResult(True, "Ping sent")

    # ------------------------------------------------------------------
    # High-level dispatch from agent command dict
    # ------------------------------------------------------------------
    async def execute(self, cmd: Dict[str, Any]) -> CommandResult:
        """
        Master dispatcher. The AI agent returns a dict like:
          {"action": "move", "direction": "north"}
          {"action": "attack", "target_serial": 0x12345}
          {"action": "cast_spell", "spell": "heal"}
          {"action": "equip", "item_serial": 0x...}
          etc.
        """
        action = cmd.get("action", "").lower()

        if action == "move":
            return await self.move(cmd.get("direction", "north"))
        elif action == "run":
            return await self.run(cmd.get("direction", "north"))
        elif action == "attack":
            serial = cmd.get("target_serial")
            if serial:
                return await self.attack(int(serial, 16) if isinstance(serial, str) else serial)
            return await self.attack_nearest_enemy()
        elif action == "attack_nearest":
            return await self.attack_nearest_enemy()
        elif action == "war_mode":
            return await self.set_war_mode(bool(cmd.get("enabled", True)))
        elif action == "cast_spell":
            spell = cmd.get("spell", "")
            target = cmd.get("target_serial")
            if isinstance(target, str):
                target = int(target, 16)
            try:
                spell_id = int(spell)
                return await self.cast_spell_by_id(spell_id, target)
            except (ValueError, TypeError):
                return await self.cast_spell_by_name(spell, target)
        elif action == "equip":
            serial = cmd.get("item_serial")
            layer  = cmd.get("layer")
            if isinstance(serial, str): serial = int(serial, 16)
            return await self.equip_item(serial, layer)
        elif action == "unequip":
            layer = cmd.get("layer")
            if isinstance(layer, str):
                # try to find by name
                from client.packets import LAYER_NAMES, Layer as L
                for k, v in LAYER_NAMES.items():
                    if v.lower() == layer.lower():
                        layer = k
                        break
            return await self.unequip_item(int(layer))
        elif action == "loot_nearest":
            return await self.loot_all_from_nearest_corpse()
        elif action == "open_corpse":
            serial = cmd.get("corpse_serial")
            if isinstance(serial, str): serial = int(serial, 16)
            return await self.open_corpse(serial)
        elif action == "say":
            return await self.say(str(cmd.get("text", "")))
        elif action == "yell":
            return await self.yell(str(cmd.get("text", "")))
        elif action == "use_item":
            serial = cmd.get("item_serial")
            if isinstance(serial, str): serial = int(serial, 16)
            return await self.use_item(serial)
        elif action == "use_skill":
            return await self.use_skill(cmd.get("skill", ""))
        elif action == "open_backpack":
            return await self.open_backpack()
        elif action == "target":
            serial = cmd.get("serial", 0)
            if isinstance(serial, str): serial = int(serial, 16)
            return await self.respond_to_target(serial)
        elif action == "wait":
            secs = float(cmd.get("seconds", 1.0))
            await asyncio.sleep(secs)
            return CommandResult(True, f"Waited {secs}s")
        elif action == "ping":
            return await self.ping()
        elif action == "gump_response":
            serial   = cmd.get("serial", 0)
            gump_id  = cmd.get("gump_id", 0)
            button   = cmd.get("button_id", 0)
            if isinstance(serial,  str): serial  = int(serial,  16)
            if isinstance(gump_id, str): gump_id = int(gump_id, 16)
            return await self.gump_response(serial, gump_id, button,
                                            cmd.get("switches"),
                                            cmd.get("text_entries"))
        elif action == "close_gump":
            serial  = cmd.get("serial", 0)
            gump_id = cmd.get("gump_id", 0)
            if isinstance(serial,  str): serial  = int(serial,  16)
            if isinstance(gump_id, str): gump_id = int(gump_id, 16)
            return await self.close_gump(serial, gump_id)
        elif action == "vendor_buy":
            return await self.vendor_buy(cmd.get("items", []))
        elif action == "vendor_sell":
            return await self.vendor_sell_item(cmd.get("item", ""))
        elif action == "party_say":
            return await self.party_say(str(cmd.get("text", "")),
                                         int(cmd.get("target_serial", 0)))
        elif action == "accept_party_invite":
            return await self.accept_party_invite()
        elif action == "decline_party_invite":
            return await self.decline_party_invite()
        elif action == "double_click":
            serial = cmd.get("serial", 0)
            if isinstance(serial, str): serial = int(serial, 16)
            return await self.use_item(serial)
        else:
            return CommandResult(False, f"Unknown action: {action}")
