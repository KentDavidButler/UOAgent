"""
UO Packet Parser
Reads raw bytes from the server and updates GameState accordingly.
"""

import struct
import logging
import time
from typing import Optional, Callable

from game.state import GameState, Mobile, Item, Corpse, Skill, Spellbook
from client.packets import ServerPacket, Layer

logger = logging.getLogger("uo.parser")

CORPSE_GRAPHICS = {0x2006}   # known corpse graphic IDs


class PacketParser:
    """
    Stateful packet parser that decodes incoming UO server bytes and
    applies updates to the provided GameState instance.
    """

    def __init__(self, state: GameState):
        self.state = state
        self._buffer = bytearray()
        self._on_target_cursor: Optional[Callable] = None  # callback

        # Optional external system hooks (set by client after init)
        self._gump_manager = None
        self._vendor_manager = None
        self._party = None
        self._journal = None
        self._plugin_manager = None

        # Variable-length packet sizes (ID -> length; 0 = read from bytes 1-2)
        self.VARIABLE_PACKETS = {
            0x03, 0x0B, 0x1C, 0x3C, 0x3A, 0x78, 0xA8, 0xA9,
            0xAE, 0xB0, 0xB1, 0xBF, 0xD6, 0x74, 0x9E, 0x9F,
        }

        # Fixed-size packets: ID -> length
        self.FIXED_SIZES = {
            0x02: 7,   # walk req (sent, but server echoes)
            0x04: 2,
            0x05: 5,   # attack request
            0x06: 5,
            0x07: 7,
            0x08: 14,
            0x09: 5,
            0x0B: 7,   # damage
            0x11: 88,  # mobile status
            0x13: 10,
            0x17: 12,
            0x1A: 20,
            0x1B: 37,  # enter world
            0x1D: 5,   # delete object
            0x20: 19,  # draw game player
            0x21: 8,   # walk denied
            0x22: 3,   # walk ack / resync
            0x24: 9,   # container open
            0x25: 21,
            0x27: 2,
            0x2C: 2,
            0x2E: 15,  # wearable item
            0x4E: 6,
            0x4F: 2,
            0x54: 12,
            0x55: 1,   # login complete
            0x5B: 4,
            0x65: 4,
            0x6C: 19,  # target cursor
            0x6D: 3,
            0x73: 2,   # ping
            0x77: 17,  # mobile moving
            0x7C: 0,
            0x88: 66,
            0x8C: 11,  # relay server
            0x93: 99,
            0xA0: 3,
            0xA1: 9,   # hit points
            0xA2: 9,   # mana
            0xA3: 9,   # stamina
            0xAA: 5,   # attack ok
            0xB5: 0,
            0xB9: 3,   # enable features
            0xBC: 2,
            0xBD: 0,
            0xBE: 0,
            0xBF: 0,   # general info (variable)
            0xC0: 0,
            0xD1: 2,
        }

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def feed(self, data: bytes):
        """Feed raw bytes; dispatch complete packets."""
        self._buffer.extend(data)
        while self._try_dispatch():
            pass

    def _try_dispatch(self) -> bool:
        if not self._buffer:
            return False
        pid = self._buffer[0]

        if pid in self.VARIABLE_PACKETS or pid == 0xBF:
            if len(self._buffer) < 3:
                return False
            length = struct.unpack_from(">H", self._buffer, 1)[0]
            if len(self._buffer) < length:
                return False
            packet = bytes(self._buffer[:length])
            del self._buffer[:length]
        else:
            size = self.FIXED_SIZES.get(pid, 0)
            if size == 0:
                # Unknown packet – skip 1 byte to attempt resync
                logger.debug(f"Unknown packet 0x{pid:02X}, skipping")
                del self._buffer[0]
                return True
            if len(self._buffer) < size:
                return False
            packet = bytes(self._buffer[:size])
            del self._buffer[:size]

        self._dispatch(pid, packet)
        return True

    # ------------------------------------------------------------------
    # Dispatcher
    # ------------------------------------------------------------------
    def _dispatch(self, pid: int, data: bytes):
        handlers = {
            0x1B: self._enter_world,
            0x20: self._draw_game_player,
            0x11: self._mobile_status,
            0x17: self._mobile_hits,
            0x77: self._mobile_moving,
            0x78: self._mobile_incoming,
            0x1A: self._update_item,
            0x1D: self._delete_object,
            0x2E: self._wearable_item,
            0x3C: self._container_contents,
            0x24: self._container_open,
            0x3A: self._skills_update,
            0x6C: self._target_cursor,
            0xA1: self._update_hits,
            0xA2: self._update_mana,
            0xA3: self._update_stamina,
            0xAA: self._attack_ok,
            0x0B: self._damage,
            0x21: self._walk_denied,
            0x22: self._walk_ack,
            0x1C: self._talk,
            0xAE: self._unicode_talk,
            0x55: self._login_complete,
            0x73: self._ping,
            0xBF: self._general_info,
            0xA8: self._server_list,
            0xA9: self._char_list,
            0x8C: self._relay_server,
            0xB0: self._gump_open,
            0x74: self._vendor_buy_list,
            0x9E: self._vendor_sell_list,
        }
        handler = handlers.get(pid)
        if handler:
            try:
                handler(data)
            except Exception as e:
                logger.error(f"Error handling packet 0x{pid:02X}: {e}", exc_info=True)
        else:
            logger.debug(f"Unhandled packet 0x{pid:02X} len={len(data)}")

    # ------------------------------------------------------------------
    # Packet handlers
    # ------------------------------------------------------------------
    def _enter_world(self, d: bytes):
        """0x1B – Initial login, sets player serial and position."""
        serial = struct.unpack_from(">I", d, 1)[0]
        x = struct.unpack_from(">H", d, 14)[0]
        y = struct.unpack_from(">H", d, 16)[0]
        z = struct.unpack_from(">H", d, 18)[0]
        direction = d[20]
        map_id = d[24] & 0x01
        p = self.state.player
        p.serial = serial
        p.x = x
        p.y = y
        p.z = z
        p.direction = direction
        p.map_id = map_id
        self.state.logged_in = True
        logger.info(f"Enter world: serial={hex(serial)} pos=({x},{y},{z})")

    def _draw_game_player(self, d: bytes):
        """0x20 – Update player position."""
        serial = struct.unpack_from(">I", d, 1)[0]
        if serial != self.state.player.serial and self.state.player.serial != 0:
            return
        p = self.state.player
        p.serial = serial
        p.graphic = struct.unpack_from(">H", d, 5)[0]
        p.x = struct.unpack_from(">H", d, 8)[0]
        p.y = struct.unpack_from(">H", d, 10)[0]
        p.z = struct.unpack_from(">b", d, 13)[0]
        p.direction = d[14]

    def _mobile_status(self, d: bytes):
        """0x11 – Full status packet (stats, name, etc.)"""
        serial = struct.unpack_from(">I", d, 1)[0]
        name = d[5:35].split(b"\x00")[0].decode("ascii", errors="replace")
        hits = struct.unpack_from(">H", d, 35)[0]
        max_hits = struct.unpack_from(">H", d, 37)[0]

        if serial == self.state.player.serial:
            p = self.state.player
            p.name = name
            p.hits = hits
            p.max_hits = max_hits
            if len(d) > 40:
                # Extended info present
                flag = d[39]
                p.is_female = bool(flag & 0x02)
                if len(d) >= 88:
                    p.str_  = struct.unpack_from(">H", d, 40)[0]
                    p.dex   = struct.unpack_from(">H", d, 42)[0]
                    p.int_  = struct.unpack_from(">H", d, 44)[0]
                    p.stamina     = struct.unpack_from(">H", d, 46)[0]
                    p.max_stamina = struct.unpack_from(">H", d, 48)[0]
                    p.mana     = struct.unpack_from(">H", d, 50)[0]
                    p.max_mana = struct.unpack_from(">H", d, 52)[0]
                    p.gold   = struct.unpack_from(">I", d, 54)[0]
                    p.armor  = struct.unpack_from(">H", d, 58)[0]
                    p.weight = struct.unpack_from(">H", d, 60)[0]
        else:
            mob = self.state.mobiles.get(serial)
            if mob:
                mob.name = name
                mob.hits = hits
                mob.max_hits = max_hits

    def _mobile_hits(self, d: bytes):
        """0x17 – Short hits / notoriety bar."""
        serial = struct.unpack_from(">I", d, 1)[0]
        hits = d[9]
        max_hits = d[10]
        notoriety = d[11]
        mob = self.state.mobiles.get(serial)
        if mob:
            mob.hits = hits
            mob.max_hits = max_hits
            mob.notoriety = notoriety
        elif serial == self.state.player.serial:
            self.state.player.notoriety = notoriety

    def _mobile_moving(self, d: bytes):
        """0x77 – Mobile moved."""
        serial = struct.unpack_from(">I", d, 1)[0]
        graphic = struct.unpack_from(">H", d, 5)[0]
        x = struct.unpack_from(">H", d, 7)[0]
        y = struct.unpack_from(">H", d, 9)[0]
        z = struct.unpack_from(">b", d, 11)[0]
        direction = d[12]
        color = struct.unpack_from(">H", d, 13)[0]
        flags = d[15]
        notoriety = d[16]

        if serial == self.state.player.serial:
            p = self.state.player
            p.x, p.y, p.z = x, y, z
            p.direction = direction
            return

        mob = self.state.mobiles.get(serial)
        if not mob:
            mob = Mobile(serial=serial)
            self.state.mobiles[serial] = mob

        mob.graphic = graphic
        mob.x, mob.y, mob.z = x, y, z
        mob.direction = direction & 0x07
        mob.is_running = bool(direction & 0x80)
        mob.flags = flags
        mob.notoriety = notoriety
        mob.is_dead = bool(flags & 0x04)
        mob.war_mode = bool(flags & 0x40)
        mob.is_poisoned = bool(flags & 0x04)  # approximate

    def _mobile_incoming(self, d: bytes):
        """0x78 – Full mobile packet with equipment."""
        offset = 1
        serial = struct.unpack_from(">I", d, offset)[0]; offset += 4
        graphic = struct.unpack_from(">H", d, offset)[0]; offset += 2
        x = struct.unpack_from(">H", d, offset)[0]; offset += 2
        y = struct.unpack_from(">H", d, offset)[0]; offset += 2
        z = struct.unpack_from(">b", d, offset)[0]; offset += 1
        direction = d[offset]; offset += 1
        color = struct.unpack_from(">H", d, offset)[0]; offset += 2
        flags = d[offset]; offset += 1
        notoriety = d[offset]; offset += 1

        if serial == self.state.player.serial:
            p = self.state.player
            p.graphic = graphic
            p.x, p.y, p.z = x, y, z
            p.direction = direction
            p.flags = flags
            p.is_dead = bool(flags & 0x04)
        else:
            mob = self.state.mobiles.get(serial)
            if not mob:
                mob = Mobile(serial=serial)
                self.state.mobiles[serial] = mob
            mob.graphic = graphic
            mob.x, mob.y, mob.z = x, y, z
            mob.direction = direction & 0x07
            mob.is_running = bool(direction & 0x80)
            mob.flags = flags
            mob.notoriety = notoriety
            mob.is_dead = bool(flags & 0x04)
            mob.war_mode = bool(flags & 0x40)

        # Parse equipped items (list ends at 0x00000000)
        while offset + 4 < len(d):
            item_serial = struct.unpack_from(">I", d, offset)[0]; offset += 4
            if item_serial == 0:
                break
            item_graphic = struct.unpack_from(">H", d, offset)[0]; offset += 2
            item_layer = d[offset]; offset += 1
            item_color = 0
            if item_graphic & 0x8000:
                item_graphic &= 0x7FFF
                item_color = struct.unpack_from(">H", d, offset)[0]; offset += 2

            item = Item(serial=item_serial, graphic=item_graphic,
                        color=item_color, layer=item_layer)
            # Associate with player equipment
            if serial == self.state.player.serial:
                self.state.equipment[item_layer] = item
            # Could also track on mobile if needed

    def _update_item(self, d: bytes):
        """0x1A – World item update."""
        serial = struct.unpack_from(">I", d, 1)[0]
        item_graphic = struct.unpack_from(">H", d, 5)[0]
        amount = 1
        offset = 7
        if serial & 0x80000000:
            serial &= 0x7FFFFFFF
            amount = struct.unpack_from(">H", d, offset)[0]; offset += 2
        if item_graphic & 0x8000:
            item_graphic &= 0x7FFF
            offset += 2  # skip extra graphic data
        x = struct.unpack_from(">H", d, offset)[0]; offset += 2
        y = struct.unpack_from(">H", d, offset)[0]; offset += 2
        if x & 0x8000:
            x &= 0x7FFF
            offset += 1  # direction
        z = struct.unpack_from(">b", d, offset)[0]; offset += 1
        color = struct.unpack_from(">H", d, offset)[0] if offset + 2 <= len(d) else 0

        item = Item(serial=serial, graphic=item_graphic,
                    color=color, amount=amount, x=x, y=y, z=z)

        # Detect corpses
        if item_graphic in CORPSE_GRAPHICS:
            if serial not in self.state.corpses:
                self.state.corpses[serial] = Corpse(serial=serial, x=x, y=y, z=z,
                                                    graphic=item_graphic)
        else:
            self.state.items[serial] = item

    def _delete_object(self, d: bytes):
        """0x1D – Remove object from world."""
        serial = struct.unpack_from(">I", d, 1)[0]
        self.state.mobiles.pop(serial, None)
        self.state.items.pop(serial, None)
        self.state.corpses.pop(serial, None)
        # Remove from backpack
        self.state.backpack.pop(serial, None)
        # Remove from equipment
        for layer, item in list(self.state.equipment.items()):
            if item.serial == serial:
                del self.state.equipment[layer]

    def _wearable_item(self, d: bytes):
        """0x2E – Item equipped to mobile."""
        item_serial = struct.unpack_from(">I", d, 1)[0]
        item_graphic = struct.unpack_from(">H", d, 5)[0]
        layer = d[7]
        parent_serial = struct.unpack_from(">I", d, 8)[0]
        color = struct.unpack_from(">H", d, 12)[0]

        item = Item(serial=item_serial, graphic=item_graphic,
                    color=color, layer=layer)

        if parent_serial == self.state.player.serial:
            self.state.equipment[layer] = item
            # Remove from backpack if it was there
            self.state.backpack.pop(item_serial, None)

    def _container_open(self, d: bytes):
        """0x24 – Container opened (backpack, chest, etc.)"""
        serial = struct.unpack_from(">I", d, 1)[0]
        gump_id = struct.unpack_from(">H", d, 5)[0]
        # Track backpack serial (gump_id 0x3C is standard backpack)
        if gump_id in (0x3C, 0x3D, 0x60):
            self.state.backpack_serial = serial
        logger.debug(f"Container open: serial={hex(serial)} gump={hex(gump_id)}")

    def _container_contents(self, d: bytes):
        """0x3C – Contents of a container."""
        count = struct.unpack_from(">H", d, 3)[0]
        offset = 5
        for _ in range(count):
            if offset + 19 > len(d):
                break
            item_serial  = struct.unpack_from(">I", d, offset)[0]; offset += 4
            item_graphic = struct.unpack_from(">H", d, offset)[0]; offset += 2
            offset += 1  # unknown
            amount       = struct.unpack_from(">H", d, offset)[0]; offset += 2
            x            = struct.unpack_from(">H", d, offset)[0]; offset += 2
            y            = struct.unpack_from(">H", d, offset)[0]; offset += 2
            container    = struct.unpack_from(">I", d, offset)[0]; offset += 4
            color        = struct.unpack_from(">H", d, offset)[0]; offset += 2

            item = Item(serial=item_serial, graphic=item_graphic,
                        color=color, amount=amount, x=x, y=y,
                        container_serial=container)

            if container == self.state.backpack_serial:
                self.state.backpack[item_serial] = item
            # Could be corpse contents
            if container in self.state.corpses:
                self.state.corpses[container].contents.append(item)

    def _skills_update(self, d: bytes):
        """0x3A – Skills update."""
        skill_type = d[3]
        offset = 4
        while offset + 8 <= len(d):
            skill_id = struct.unpack_from(">H", d, offset)[0]; offset += 2
            if skill_id == 0:
                break
            skill_id -= 1
            value = struct.unpack_from(">H", d, offset)[0]; offset += 2
            base_value = struct.unpack_from(">H", d, offset)[0]; offset += 2
            lock = d[offset]; offset += 1
            cap = struct.unpack_from(">H", d, offset)[0]; offset += 2

            skill = self.state.skills.get(skill_id)
            if not skill:
                from game.skills import SKILL_NAMES
                name = SKILL_NAMES.get(skill_id, f"Skill_{skill_id}")
                skill = Skill(id=skill_id, name=name)
                self.state.skills[skill_id] = skill
            skill.base = value / 10.0
            skill.cap = cap / 10.0
            skill.lock = lock

    def _target_cursor(self, d: bytes):
        """0x6C – Server requests a target from us."""
        self.state.target_type = d[1]
        self.state.target_id = struct.unpack_from(">I", d, 2)[0]
        logger.debug(f"Target cursor: id={self.state.target_id} type={self.state.target_type}")
        if self._on_target_cursor:
            self._on_target_cursor(self.state.target_id, self.state.target_type)

    def _update_hits(self, d: bytes):
        """0xA1 – Player hits bar."""
        serial = struct.unpack_from(">I", d, 1)[0]
        max_hp = struct.unpack_from(">H", d, 5)[0]
        hp     = struct.unpack_from(">H", d, 7)[0]
        if serial == self.state.player.serial:
            self.state.player.max_hits = max_hp
            self.state.player.hits = hp
            self.state.player.is_dead = hp == 0

    def _update_mana(self, d: bytes):
        """0xA2 – Player mana bar."""
        serial = struct.unpack_from(">I", d, 1)[0]
        if serial == self.state.player.serial:
            self.state.player.max_mana = struct.unpack_from(">H", d, 5)[0]
            self.state.player.mana     = struct.unpack_from(">H", d, 7)[0]

    def _update_stamina(self, d: bytes):
        """0xA3 – Player stamina bar."""
        serial = struct.unpack_from(">I", d, 1)[0]
        if serial == self.state.player.serial:
            self.state.player.max_stamina = struct.unpack_from(">H", d, 5)[0]
            self.state.player.stamina     = struct.unpack_from(">H", d, 7)[0]

    def _attack_ok(self, d: bytes):
        """0xAA – Attack acknowledged."""
        target = struct.unpack_from(">I", d, 1)[0]
        if target != 0:
            mob = self.state.mobiles.get(target)
            if mob:
                mob.is_attacking_player = True  # approximate
                logger.info(f"Attacking: {mob.name} ({hex(target)})")

    def _damage(self, d: bytes):
        """0x0B – Damage number floater."""
        serial = struct.unpack_from(">I", d, 1)[0]
        damage = struct.unpack_from(">H", d, 5)[0]
        if serial == self.state.player.serial:
            logger.info(f"Player took {damage} damage")
        else:
            mob = self.state.mobiles.get(serial)
            if mob:
                mob.is_attacking_player = True
                mob.last_damage_tick = time.time()
                logger.debug(f"{mob.name} dealt {damage} damage")

    def _walk_denied(self, d: bytes):
        seq = d[1]
        x = struct.unpack_from(">H", d, 2)[0]
        y = struct.unpack_from(">H", d, 4)[0]
        z = struct.unpack_from(">b", d, 6)[0]
        direction = d[7]
        p = self.state.player
        p.x, p.y, p.z = x, y, z
        p.direction = direction
        logger.debug(f"Walk denied, corrected to ({x},{y},{z})")

    def _walk_ack(self, d: bytes):
        seq = d[1]
        notoriety = d[2] if len(d) > 2 else 0
        if notoriety:
            self.state.player.notoriety = notoriety

    def _talk(self, d: bytes):
        serial = struct.unpack_from(">I", d, 1)[0]
        name = d[9:39].split(b"\x00")[0].decode("ascii", errors="replace")
        text = d[44:].split(b"\x00")[0].decode("ascii", errors="replace")
        logger.debug(f"Speech [{name}]: {text}")
        if self._journal:
            from game.journal import JournalCategory
            self._journal.add(JournalCategory.SPEECH, text, speaker=name, serial=serial)
        if self._plugin_manager:
            self._plugin_manager.dispatch_speech(name, text, serial)

    def _unicode_talk(self, d: bytes):
        serial = struct.unpack_from(">I", d, 1)[0]
        name = d[12:42].split(b"\x00")[0].decode("ascii", errors="replace")
        raw = d[48:]
        text = raw.decode("utf-16-be", errors="replace").rstrip("\x00")
        logger.debug(f"UniSpeech [{name}]: {text}")
        if self._journal:
            from game.journal import JournalCategory
            self._journal.add(JournalCategory.SPEECH, text, speaker=name, serial=serial)
        if self._plugin_manager:
            self._plugin_manager.dispatch_speech(name, text, serial)

    def _login_complete(self, d: bytes):
        self.state.logged_in = True
        logger.info("Login complete")

    def _ping(self, d: bytes):
        pass  # just a keepalive echo

    def _general_info(self, d: bytes):
        """0xBF – General information packet (many sub-commands)."""
        if len(d) < 5:
            return
        sub = struct.unpack_from(">H", d, 3)[0]
        if sub == 0x08:
            # Map change
            self.state.player.map_id = d[5]
        elif sub == 0x06:
            # Party packet — delegate to party handler
            if self._party:
                from game.party import parse_party_packet
                msg = parse_party_packet(d, self._party)
                if msg and self._journal:
                    from game.journal import JournalCategory
                    self._journal.add(JournalCategory.SYSTEM, msg)
        elif sub == 0x1B:
            # Spellbook content
            serial = struct.unpack_from(">I", d, 5)[0]
            if len(d) >= 21:
                raw = d[9:25]
                spellbook = Spellbook(serial=serial)
                for i in range(64):
                    byte_idx = i // 8
                    bit_idx  = i % 8
                    if byte_idx < len(raw) and (raw[byte_idx] >> bit_idx) & 1:
                        spellbook.spells.append(i + 1)
                self.state.spellbook = spellbook
                logger.info(f"Spellbook updated: {len(spellbook.spells)} spells known")

    def _server_list(self, d: bytes):
        count = struct.unpack_from(">H", d, 4)[0]
        servers = []
        offset = 6
        for i in range(count):
            idx  = struct.unpack_from(">H", d, offset)[0]; offset += 2
            name = d[offset:offset+32].split(b"\x00")[0].decode("ascii","replace")
            offset += 32 + 2
            servers.append((idx, name))
        logger.info(f"Server list received: {servers}")

    def _char_list(self, d: bytes):
        count = d[3]
        chars = []
        offset = 4
        for i in range(count):
            name = d[offset:offset+30].split(b"\x00")[0].decode("ascii","replace")
            offset += 30 + 30
            if name:
                chars.append(name)
        logger.info(f"Character list: {chars}")

    def _relay_server(self, d: bytes):
        ip_bytes = d[1:5]
        port = struct.unpack_from(">H", d, 5)[0]
        ip = ".".join(str(b) for b in ip_bytes)
        logger.info(f"Relay to game server: {ip}:{port}")

    def _gump_open(self, d: bytes):
        """0xB0 – Generic gump dialog opened."""
        if self._gump_manager is None:
            return
        from game.gumps import parse_gump_packet
        gump = parse_gump_packet(d)
        if gump:
            self._gump_manager.on_gump_open(gump)
            if self._journal:
                from game.journal import JournalCategory
                self._journal.add(JournalCategory.SYSTEM,
                                  f"Gump opened: {gump.all_text()[:80]}")

    def _vendor_buy_list(self, d: bytes):
        """0x74 – Vendor buy list."""
        if self._vendor_manager:
            self._vendor_manager.on_buy_list(d)
            if self._journal:
                from game.journal import JournalCategory
                sess = self._vendor_manager.active_session
                if sess:
                    self._journal.add(JournalCategory.VENDOR,
                                      f"Vendor {sess.vendor_name}: "
                                      f"{len(sess.buy_list)} items for sale")

    def _vendor_sell_list(self, d: bytes):
        """0x9E – Vendor sell list."""
        if self._vendor_manager:
            self._vendor_manager.on_sell_list(d)
            if self._journal:
                from game.journal import JournalCategory
                sess = self._vendor_manager.active_session
                if sess:
                    self._journal.add(JournalCategory.VENDOR,
                                      f"Vendor will buy {len(sess.sell_list)} "
                                      f"of your items")
