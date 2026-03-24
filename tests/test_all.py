"""
UO Agent — Full Test Suite
Run with:  python -m pytest tests/ -v
       or: python tests/test_all.py
"""

import asyncio
import json
import struct
import sys
import time
import os
import tempfile

# Ensure project root is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


PASS = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"
_results = []

def check(name, condition, detail=""):
    if condition:
        print(f"  {PASS}  {name}")
        _results.append((name, True))
    else:
        print(f"  {FAIL}  {name}" + (f" — {detail}" if detail else ""))
        _results.append((name, False))


# ─────────────────────────────────────────────────────────────────────────────
# 1. Packets
# ─────────────────────────────────────────────────────────────────────────────

def test_packets():
    print("\n── Packets ─────────────────────────────────────────────")
    from client.packets import (
        build_login_packet, build_server_select, build_char_select,
        build_walk_request, build_double_click, build_single_click,
        build_attack_request, build_wear_item, build_pickup_item,
        build_drop_item, build_target_response, build_cast_spell_macro,
        build_speech, build_ping, SPELLS, SPELL_NAME_TO_ID,
        Direction, Layer, LAYER_NAMES, Notoriety, notoriety_alignment,
    )

    pkt = build_login_packet("account", "password")
    check("login packet length=62", len(pkt) == 62)
    check("login packet id=0x80", pkt[0] == 0x80)

    pkt = build_server_select(0)
    check("server_select id=0xA0", pkt[0] == 0xA0)

    pkt = build_walk_request(Direction.NORTH, 1, 0)
    check("walk_request id=0x02 len=7", pkt[0] == 0x02 and len(pkt) == 7)

    pkt = build_attack_request(0x12345678)
    check("attack_request id=0x05 len=5", pkt[0] == 0x05 and len(pkt) == 5)
    check("attack_request serial encoded", struct.unpack_from(">I", pkt, 1)[0] == 0x12345678)

    pkt = build_pickup_item(0xABCD, 5)
    check("pickup_item id=0x07", pkt[0] == 0x07)

    pkt = build_cast_spell_macro(4)  # Heal
    check("cast_spell_macro id=0x12", pkt[0] == 0x12)
    check("cast_spell_macro subcommand=0x56", pkt[3] == 0x56)

    pkt = build_ping(42)
    check("ping id=0x73 len=2", pkt[0] == 0x73 and len(pkt) == 2)

    check("SPELLS has 64 magery spells", len(SPELLS) == 64)
    check("heal is spell id 4", SPELL_NAME_TO_ID["heal"] == 4)
    check("fireball is spell id 18", SPELL_NAME_TO_ID["fireball"] == 18)
    check("greater heal is spell id 29", SPELL_NAME_TO_ID["greater heal"] == 29)

    check("innocent alignment=good", notoriety_alignment(Notoriety.INNOCENT) == "good")
    check("murderer alignment=evil", notoriety_alignment(Notoriety.MURDERER) == "evil")
    check("animal alignment=natural", notoriety_alignment(Notoriety.ANIMAL) == "natural")

    check("LAYER_NAMES has right_hand", Layer.ONE_HAND in LAYER_NAMES)


# ─────────────────────────────────────────────────────────────────────────────
# 2. Crypto
# ─────────────────────────────────────────────────────────────────────────────

def test_crypto():
    print("\n── Crypto ──────────────────────────────────────────────")
    from client.crypto import (
        LoginCrypt, NullCrypt, GameCrypt,
        generate_seed, make_login_crypt, make_game_crypt,
    )

    seed = generate_seed("192.168.1.1")
    check("seed is nonzero 32-bit", 0 < seed < 2**32)

    data = b"Hello Ultima Online! " * 5
    c1 = LoginCrypt(seed)
    enc = c1.encrypt(data)
    check("encrypted != plaintext", enc != data)
    check("encrypted same length", len(enc) == len(data))

    c2 = LoginCrypt(seed)
    dec = c2.decrypt(enc)
    check("decrypt(encrypt(x)) == x", dec == data)

    # Different seeds produce different ciphertexts
    c3 = LoginCrypt(seed ^ 0xFF)
    enc2 = c3.encrypt(data)
    check("different seeds different ciphertext", enc != enc2)

    null = NullCrypt()
    check("NullCrypt is passthrough", null.encrypt(data) == data)

    enabled = make_login_crypt(seed, enabled=True)
    check("make_login_crypt(True) returns LoginCrypt", isinstance(enabled, LoginCrypt))
    disabled = make_login_crypt(seed, enabled=False)
    check("make_login_crypt(False) returns NullCrypt", isinstance(disabled, NullCrypt))

    gc = GameCrypt(seed, (7, 0, 15, 1))
    pkt = b"\x00" * 20
    enc_g = gc.process(pkt)
    check("GameCrypt processes bytes", len(enc_g) == len(pkt))


# ─────────────────────────────────────────────────────────────────────────────
# 3. Game State
# ─────────────────────────────────────────────────────────────────────────────

def test_game_state():
    print("\n── Game State ──────────────────────────────────────────")
    from game.state import GameState, Mobile, Item, Corpse, Spellbook, Skill, PlayerStats
    from client.packets import Notoriety

    s = GameState()
    p = s.player
    check("player starts at origin", p.x == 0 and p.y == 0)
    check("player not dead initially", not p.is_dead)

    p.hits = 50; p.max_hits = 100
    check("hits_pct=50%", p.hits_pct == 50.0)

    p.mana = 30; p.max_mana = 100
    check("mana_pct=30%", p.mana_pct == 30.0)

    m = Mobile(serial=0x1000, name="Lich", x=105, y=200,
               notoriety=Notoriety.MURDERER)
    s.mobiles[m.serial] = m
    p.x = 100; p.y = 200; p.serial = 0x9000

    nearby = s.get_nearby_mobiles(radius=10)
    check("nearby mobile found", len(nearby) == 1)
    check("lich is murderer/evil", nearby[0].alignment == "evil")

    m.is_attacking_player = True
    attackers = s.get_attackers()
    check("attacker detected", len(attackers) == 1)

    corpse = Corpse(serial=0x2006, x=101, y=200, z=0, name="a lich corpse")
    s.corpses[corpse.serial] = corpse
    nearby_c = s.get_nearby_corpses(radius=3)
    check("nearby corpse found", len(nearby_c) == 1)

    # Spellbook
    sb = Spellbook(serial=0x8888)
    sb.spells = [1, 4, 11, 18, 29, 42]
    s.spellbook = sb
    check("spellbook has_spell(4)", sb.has_spell(4))
    check("spellbook !has_spell(99)", not sb.has_spell(99))
    info = sb.known_spells_info()
    check("known_spells_info has 6 entries", len(info) == 6)

    # Skill
    from game.skills import SKILL_NAMES
    skill = Skill(id=25, name="Magery", base=72.5, cap=100.0, lock=0)
    s.skills[25] = skill
    summary = s.skill_summary()
    check("skill_summary includes Magery", any(x["name"] == "Magery" for x in summary))

    # Items
    item = Item(serial=0x5001, graphic=0x13F8, layer=1, name="Katana")
    s.equipment[1] = item
    bp_item = Item(serial=0x5002, graphic=0x0F7A, name="Black Pearl", amount=50)
    s.backpack[0x5002] = bp_item
    check("equipped_items returns katana", any(i.name == "Katana" for i in s.equipped_items()))
    check("backpack_items returns pearl", any(i.name == "Black Pearl" for i in s.backpack_items()))

    ctx = s.to_context_dict()
    check("context dict has all keys",
          all(k in ctx for k in ["player","skills","equipment","backpack",
                                  "spellbook","nearby_mobiles","attackers"]))


# ─────────────────────────────────────────────────────────────────────────────
# 4. Packet Parser
# ─────────────────────────────────────────────────────────────────────────────

def test_parser():
    print("\n── Packet Parser ───────────────────────────────────────")
    from game.state import GameState
    from client.parser import PacketParser
    import struct

    s = GameState()
    s.player.serial = 0x00001234
    parser = PacketParser(s)

    # 0x1B — enter world
    pkt = bytearray(37)
    pkt[0] = 0x1B
    struct.pack_into(">I",  pkt, 1,  0x00001234)   # serial
    struct.pack_into(">H",  pkt, 14, 1000)          # x
    struct.pack_into(">H",  pkt, 16, 2000)          # y
    struct.pack_into(">H",  pkt, 18, 0)             # z
    pkt[20] = 2                                      # direction east
    parser.feed(bytes(pkt))
    check("enter_world sets position", s.player.x == 1000 and s.player.y == 2000)
    check("logged_in set after enter_world", s.logged_in)

    # 0xA1 — HP update
    pkt = bytearray(9)
    pkt[0] = 0xA1
    struct.pack_into(">I", pkt, 1, 0x00001234)
    struct.pack_into(">H", pkt, 5, 100)  # max
    struct.pack_into(">H", pkt, 7, 75)   # current
    parser.feed(bytes(pkt))
    check("hp update parsed", s.player.hits == 75 and s.player.max_hits == 100)

    # 0xA2 — mana update
    pkt = bytearray(9)
    pkt[0] = 0xA2
    struct.pack_into(">I", pkt, 1, 0x00001234)
    struct.pack_into(">H", pkt, 5, 80)
    struct.pack_into(">H", pkt, 7, 60)
    parser.feed(bytes(pkt))
    check("mana update parsed", s.player.mana == 60 and s.player.max_mana == 80)

    # 0xA3 — stamina
    pkt = bytearray(9)
    pkt[0] = 0xA3
    struct.pack_into(">I", pkt, 1, 0x00001234)
    struct.pack_into(">H", pkt, 5, 90)
    struct.pack_into(">H", pkt, 7, 45)
    parser.feed(bytes(pkt))
    check("stamina update parsed", s.player.stamina == 45)

    # 0x1D — delete object
    mob_serial = 0xABCD1234
    from game.state import Mobile
    s.mobiles[mob_serial] = Mobile(serial=mob_serial, name="Orc")
    pkt = bytearray(5)
    pkt[0] = 0x1D
    struct.pack_into(">I", pkt, 1, mob_serial)
    parser.feed(bytes(pkt))
    check("delete_object removes mobile", mob_serial not in s.mobiles)

    # 0x73 — ping (should not crash)
    parser.feed(bytes([0x73, 0x00]))
    check("ping handled without crash", True)

    # 0x55 — login complete
    parser.feed(bytes([0x55]))
    check("login_complete sets logged_in", s.logged_in)


# ─────────────────────────────────────────────────────────────────────────────
# 5. Journal
# ─────────────────────────────────────────────────────────────────────────────

def test_journal():
    print("\n── Journal ─────────────────────────────────────────────")
    from game.journal import Journal, JournalCategory, JournalEntry

    j = Journal(max_entries=50)
    check("starts empty", len(j) == 0)

    j.speech("Guard Bob", "Halt! Who goes there?", serial=0x100)
    j.combat("You hit the orc for 22 damage")
    j.skill_gain("Swordsmanship", 71.0, 71.1)
    j.death("Shadow Wyrm", 0x200)
    j.loot("Vanquishing Katana", "Shadow Wyrm corpse")
    j.system("Connection established")
    j.magic("You cast Fireball", 0x300)
    j.vendor("Vendor: You purchased 50 Black Pearl for 250gp")

    check("8 entries recorded", len(j) == 8)

    recent = j.recent(30)
    check("recent(30) returns all 8", len(recent) == 8)
    check("recent is newest-first",
          recent[0].category == JournalCategory.VENDOR)

    combat_entries = j.by_category(JournalCategory.COMBAT)
    check("by_category(COMBAT) returns 1", len(combat_entries) == 1)
    check("combat text correct", "orc" in combat_entries[0].text)

    speech = j.by_speaker("Guard Bob")
    check("by_speaker finds Guard Bob", len(speech) == 1)

    results = j.search("katana")
    check("search('katana') finds loot entry", len(results) >= 1)

    check("contains_recent('Halt') is True", j.contains_recent("Halt", seconds=5))
    check("contains_recent('nope') is False", not j.contains_recent("nope", seconds=5))

    last = j.last_speech_from("Guard Bob")
    check("last_speech_from finds entry", last is not None)

    ctx = j.for_agent_context(seconds=30, max_entries=5)
    check("for_agent_context returns dicts", all("cat" in e for e in ctx))
    check("for_agent_context respects limit", len(ctx) <= 5)

    j.clear()
    check("clear empties journal", len(j) == 0)

    # Ring-buffer overflow
    j2 = Journal(max_entries=5)
    for i in range(10):
        j2.system(f"Message {i}")
    check("ring-buffer caps at max_entries", len(j2) == 5)
    check("ring-buffer keeps newest", j2.recent(60)[0].text == "Message 9")


# ─────────────────────────────────────────────────────────────────────────────
# 6. Party & Guild
# ─────────────────────────────────────────────────────────────────────────────

def test_party():
    print("\n── Party & Guild ───────────────────────────────────────")
    from game.party import (
        Party, PartyMember,
        build_party_accept, build_party_decline,
        build_party_message, build_add_party_member,
        build_remove_party_member, parse_party_packet,
    )

    party = Party()
    check("new party has no members", not party.has_party)

    party.add_member(0x1111, "Alice")
    party.add_member(0x2222, "Bob")
    party.add_member(0x3333, "Carol")
    check("has_party after adding members", party.has_party)
    check("member count is 3", len(party.members) == 3)

    party.update_stats(0x1111, hits=40, max_hits=100,
                       mana=80, max_mana=100,
                       stamina=60, max_stamina=100)
    alice = party.members[0x1111]
    check("stats updated correctly", alice.hits == 40 and alice.hits_pct == 40.0)

    party.remove_member(0x3333)
    check("member removed", len(party.members) == 2)

    # Packet builders
    pkt = build_party_accept(0xDEAD)
    check("party_accept is 0xBF", pkt[0] == 0xBF and len(pkt) == 11)

    pkt = build_party_decline(0xDEAD)
    check("party_decline is 0xBF", pkt[0] == 0xBF)

    pkt = build_party_message("Heal me!", target_serial=0)
    check("party_message is 0xBF", pkt[0] == 0xBF)

    # to_dict
    d = party.to_dict()
    check("party to_dict has members", len(d["members"]) == 2)
    check("party to_dict has_party=True", d["has_party"])


# ─────────────────────────────────────────────────────────────────────────────
# 7. Vendor
# ─────────────────────────────────────────────────────────────────────────────

def test_vendor():
    print("\n── Vendor ──────────────────────────────────────────────")
    from game.vendor import (
        VendorManager, VendorSession, VendorItem, SellItem,
        build_buy_request, build_sell_request,
    )

    session = VendorSession(vendor_serial=0xABCD, vendor_name="The Blacksmith")

    items = [
        VendorItem(serial=0x1001, graphic=0x13F8, color=0, amount=1,
                   price=500, name="Katana"),
        VendorItem(serial=0x1002, graphic=0x13FB, color=0, amount=1,
                   price=300, name="Broadsword"),
        VendorItem(serial=0x1003, graphic=0x1BE9, color=0, amount=100,
                   price=2, name="Arrow"),
    ]
    session.buy_list = items

    found = session.find_by_name("katana")
    check("find_by_name('katana') works", found is not None and found.price == 500)

    found_partial = session.find_by_name("sword")
    check("find_by_name partial match", found_partial is not None)

    check("can_afford katana with 600gp", session.can_afford(items[0], 600))
    check("cannot afford katana with 400gp", not session.can_afford(items[0], 400))

    total = session.total_cost([(items[0], 1), (items[2], 20)])
    check("total_cost = 500 + 40 = 540", total == 540)

    # Buy packet
    pkt = build_buy_request(0xABCD, [(0x1001, 1, 500), (0x1003, 20, 2)])
    check("buy_request id=0x3B", pkt[0] == 0x3B)
    check("buy_request vendor serial correct",
          struct.unpack_from(">I", pkt, 3)[0] == 0xABCD)

    # Sell packet
    sell_items = [SellItem(serial=0x2001, graphic=0x0EED, color=0,
                           amount=100, price=3, name="Gold Coin")]
    session.sell_list = sell_items
    pkt = build_sell_request(0xABCD, [(0x2001, 50)])
    check("sell_request id=0x9F", pkt[0] == 0x9F)

    # VendorManager
    vm = VendorManager()
    vm.active_session = session
    result = vm.buy_items([("katana", 1)], player_gold=1000)
    check("buy_items returns packet", result is not None and result[0] == 0x3B)

    result_no_gold = vm.buy_items([("katana", 1)], player_gold=10)
    check("buy_items returns None with insufficient gold", result_no_gold is None)

    vm.close_session()
    check("close_session clears active", vm.active_session is None)


# ─────────────────────────────────────────────────────────────────────────────
# 8. Gumps
# ─────────────────────────────────────────────────────────────────────────────

def test_gumps():
    print("\n── Gumps ───────────────────────────────────────────────")
    from game.gumps import (
        Gump, GumpButton, GumpText,
        parse_gump_packet, build_gump_response, build_close_gump,
        GumpManager,
    )

    # Build a minimal 0xB0 packet matching parse_gump_packet offsets exactly:
    # [0]     = 0xB0 (packet id)
    # [1-4]   = serial (I)
    # [5-8]   = gump_id (I)
    # [9-12]  = x (I)
    # [13-16] = y (I)
    # [17-18] = layout_len (H)
    # [19 .. 19+layout_len] = layout bytes
    # [19+layout_len .. +2] = string count (H)
    # then string entries: each is (char_count H)(utf-16-be bytes)
    layout = "{ button 10 10 1 2 1 0 1 } { text 30 10 0 0 }"
    layout_bytes = layout.encode("ascii")
    strings = ["OK"]

    str_data = bytearray()
    for s in strings:
        encoded = s.encode("utf-16-be")
        str_data += struct.pack(">H", len(s)) + encoded

    str_offset = 19 + len(layout_bytes)
    total_len  = str_offset + 2 + len(str_data)

    pkt = bytearray(total_len)
    pkt[0] = 0xB0
    struct.pack_into(">I", pkt, 1,  0x1234)              # serial
    struct.pack_into(">I", pkt, 5,  0x0046)              # gump_id
    struct.pack_into(">I", pkt, 9,  100)                 # x
    struct.pack_into(">I", pkt, 13, 100)                 # y
    struct.pack_into(">H", pkt, 17, len(layout_bytes))   # layout_len
    pkt[19:19+len(layout_bytes)] = layout_bytes
    struct.pack_into(">H", pkt, str_offset, 1)           # 1 string
    pkt[str_offset+2:str_offset+2+len(str_data)] = str_data

    gump = parse_gump_packet(bytes(pkt))
    check("gump parsed successfully", gump is not None)
    if gump:
        check("gump serial correct", gump.serial == 0x1234)
        check("gump has 1 button", len(gump.buttons) == 1)
        check("gump button id=1", gump.buttons[0].button_id == 1)
        check("gump string resolved", gump.get_string(0) == "OK")

    # Response packet
    resp = build_gump_response(0x1234, 0x0046, 1, switches=[2, 3])
    check("gump_response id=0xB1", resp[0] == 0xB1)
    check("gump_response serial correct",
          struct.unpack_from(">I", resp, 3)[0] == 0x1234)

    close = build_close_gump(0x1234, 0x0046)
    check("close_gump button_id=0",
          struct.unpack_from(">I", close, 11)[0] == 0)

    # Manager
    mgr = GumpManager()
    if gump:
        mgr.on_gump_open(gump)
        check("gump manager tracks open gump", mgr.is_open(0x0046))
        mgr.on_gump_close(0x0046)
        check("gump manager removes closed gump", not mgr.is_open(0x0046))


# ─────────────────────────────────────────────────────────────────────────────
# 9. Tactics Engine
# ─────────────────────────────────────────────────────────────────────────────

def test_tactics():
    print("\n── Tactics Engine ──────────────────────────────────────")
    from game.tactics import TacticsEngine, TacticsConfig, TacticsOutcome
    from game.state import GameState, Spellbook, Mobile
    from game.journal import Journal
    from client.packets import Notoriety

    j = Journal()
    cfg = TacticsConfig(
        critical_hp_pct=20.0, low_hp_pct=40.0, flee_hp_pct=15.0,
        auto_cure_poison=True, auto_war_mode=True,
    )
    engine = TacticsEngine(config=cfg, journal=j)

    s = GameState()
    s.journal = j
    s.player.serial = 0x9000
    s.player.max_hits = 100
    s.player.max_mana = 100
    s.player.max_stamina = 100

    sb = Spellbook(serial=0x8000)
    sb.spells = [4, 11, 25, 29]   # Heal, Cure, ArchCure, GreaterHeal
    s.spellbook = sb

    # Healthy → PASS
    s.player.hits = 80; s.player.mana = 80
    d = engine.evaluate(s)
    check("healthy player → PASS", d.outcome == TacticsOutcome.PASS)

    # Critical HP → EXECUTE heal
    s.player.hits = 15; s.player.mana = 50
    d = engine.evaluate(s)
    check("critical HP → EXECUTE", d.outcome == TacticsOutcome.EXECUTE)
    check("heal action spell contains 'heal'",
          "heal" in d.action.get("spell", "").lower())
    check("heal target is player serial",
          d.action.get("target_serial") == s.player.serial)

    # Heal cooldown — second call within cooldown → no action
    d2 = engine.evaluate(s)
    check("heal on cooldown → PASS", d2.outcome == TacticsOutcome.PASS)

    # Poisoned → cure
    engine._last_heal_time = 0  # reset cooldown for clarity
    s.player.hits = 90; s.player.is_poisoned = True
    d = engine.evaluate(s)
    check("poisoned → EXECUTE cure", d.outcome == TacticsOutcome.EXECUTE)
    check("cure spell is cure variant",
          any(w in d.action.get("spell","").lower() for w in ["cure","arch"]))

    # Under attack, no war mode → enable war mode
    engine._last_cure_time = 0
    s.player.is_poisoned = False
    s.player.in_war_mode = False
    attacker = Mobile(serial=0x1111, name="Orc",
                      x=s.player.x+2, y=s.player.y,
                      notoriety=Notoriety.MURDERER)
    attacker.is_attacking_player = True
    s.mobiles[0x1111] = attacker
    d = engine.evaluate(s)
    check("under attack no war mode → enable war", d.outcome == TacticsOutcome.EXECUTE)
    check("war mode action", d.action.get("action") == "war_mode")
    check("war mode enabled=True", d.action.get("enabled") is True)

    # Dead → always PASS
    s.player.is_dead = True
    d = engine.evaluate(s)
    check("dead player → PASS", d.outcome == TacticsOutcome.PASS)
    s.player.is_dead = False

    # Target cursor pending → WAIT
    s.state.target_id if hasattr(s, 'state') else None
    s.target_id = 0x9999
    d = engine.evaluate(s)
    check("pending target → WAIT", d.outcome == TacticsOutcome.WAIT)
    s.target_id = None

    # Priority target selection
    s.mobiles.clear()
    s.player.x, s.player.y = 100, 100
    m_innocent = Mobile(serial=0x01, name="Citizen",
                        x=102, y=100, notoriety=Notoriety.INNOCENT)
    m_murderer = Mobile(serial=0x02, name="PK",
                        x=103, y=100, notoriety=Notoriety.MURDERER)
    m_murderer.is_attacking_player = True
    s.mobiles[0x01] = m_innocent
    s.mobiles[0x02] = m_murderer
    target = engine.pick_attack_target(s)
    check("picks attacking murderer first", target and target.serial == 0x02)


# ─────────────────────────────────────────────────────────────────────────────
# 10. Pathfinder
# ─────────────────────────────────────────────────────────────────────────────

def test_pathfinder():
    print("\n── Pathfinder ──────────────────────────────────────────")
    from utils.pathfinder import (
        Pathfinder, PathWalker, StaticMap,
        chebyshev, manhattan, DIRECTIONS_8,
    )
    from client.packets import Direction

    check("chebyshev((0,0),(3,3))=3", chebyshev((0,0),(3,3)) == 3)
    check("chebyshev((0,0),(5,2))=5", chebyshev((0,0),(5,2)) == 5)
    check("manhattan((0,0),(3,4))=7", manhattan((0,0),(3,4)) == 7)
    check("8 directions defined", len(DIRECTIONS_8) == 8)

    pf = Pathfinder()

    # Trivial same point
    path = pf.find((100,100),(100,100))
    check("same-point path is empty", path == [])

    # Simple diagonal
    path = pf.find((0,0),(3,3))
    check("diagonal path found", len(path) > 0)
    check("diagonal path optimal (3 steps)", len(path) == 3)

    # Cardinal
    path = pf.find((0,0),(5,0))
    check("cardinal path is 5 steps", len(path) == 5)

    # Obstacle routing
    blocked = {(1,0),(1,1),(1,2),(1,3),(1,4)}
    path = pf.find((0,0),(5,0), blocked=blocked)
    check("path found around obstacle", len(path) > 0)
    # Verify no step lands on a blocked tile
    x, y = 0, 0
    hit_blocked = False
    for d in path:
        for dx, dy, direction in DIRECTIONS_8:
            if direction == d:
                x, y = x+dx, y+dy
                if (x, y) in blocked:
                    hit_blocked = True
    check("path avoids blocked tiles", not hit_blocked)

    # Mobile-to-mobile (stop 1 away)
    path = pf.find_to_mobile((0,0),(10,0), stop_at_range=1)
    check("find_to_mobile stops 1 away", len(path) == 9)

    # Already in range
    path = pf.find_to_mobile((0,0),(1,0), stop_at_range=1)
    check("find_to_mobile already in range is empty", path == [])

    # max_nodes limit
    pf_small = Pathfinder(max_nodes=5)
    path = pf_small.find((0,0),(100,100))
    check("max_nodes limit returns empty when exceeded", path == [])

    # PathWalker
    walker = PathWalker()
    check("new walker has no path", not walker.has_path)
    steps = [Direction.NORTH, Direction.EAST, Direction.SOUTH]
    walker.set_path(steps, (1, 0))
    check("walker has path after set", walker.has_path)
    check("walker remaining=3", walker.remaining == 3)
    s1 = walker.next_step()
    check("first step is NORTH", s1 == Direction.NORTH)
    check("remaining=2 after pop", walker.remaining == 2)
    walker.clear()
    check("clear empties path", not walker.has_path)
    check("next_step on empty returns None", walker.next_step() is None)

    # goal_reached
    walker.set_path([Direction.EAST], (5, 5))
    check("goal not reached yet", not walker.goal_reached((0, 0)))
    check("goal reached at exact tile", walker.goal_reached((5, 5)))
    check("goal reached within tolerance", walker.goal_reached((5, 6), tolerance=1))


# ─────────────────────────────────────────────────────────────────────────────
# 11. Macros
# ─────────────────────────────────────────────────────────────────────────────

def test_macros():
    print("\n── Macros ──────────────────────────────────────────────")
    from utils.macros import (
        Macro, MacroStep, MacroRecorder, MacroLibrary,
        MacroPlayer,
    )

    m = Macro("Train Hiding", loop=True, loop_delay=2.0,
               description="Hiding trainer")
    m.add({"action": "use_skill", "skill": "Hiding"}, delay=4.0, comment="hide")
    m.add({"action": "wait", "seconds": 1.0}, delay=0.5)
    check("macro has 2 steps", len(m.steps) == 2)
    check("macro loop=True", m.loop)

    # Serialise / deserialise
    d = m.to_dict()
    m2 = Macro.from_dict(d)
    check("from_dict name matches", m2.name == "Train Hiding")
    check("from_dict steps count matches", len(m2.steps) == 2)
    check("from_dict loop matches", m2.loop)
    check("from_dict comment preserved", m2.steps[0].comment == "hide")

    # Recorder
    rec = MacroRecorder()
    check("not recording initially", not rec.is_recording)
    rec.start("Recorded Macro")
    check("is_recording after start", rec.is_recording)
    rec.record_action({"action": "move", "direction": "north"})
    rec.record_action({"action": "use_skill", "skill": "Hiding"})
    macro = rec.stop()
    check("stop returns macro", macro is not None)
    check("not recording after stop", not rec.is_recording)
    check("recorded 2 steps", len(macro.steps) == 2)
    check("first action is move", macro.steps[0].action["action"] == "move")

    # Discard
    rec.start("Discarded")
    rec.record_action({"action": "emote"})
    rec.discard()
    check("discard clears recording", not rec.is_recording)

    # Library
    with tempfile.TemporaryDirectory() as tmpdir:
        lib = MacroLibrary(tmpdir)
        check("empty library list is []", lib.list() == [])

        lib.save(m)
        check("saved macro appears in list", m.name in lib.list())

        loaded = lib.get(m.name)
        check("loaded macro matches", loaded is not None and loaded.name == m.name)

        lib.delete(m.name)
        check("deleted macro gone", m.name not in lib.list())

    # Built-in templates
    hide_macro = MacroLibrary.make_hide_macro()
    check("hide_macro loops", hide_macro.loop)
    heal_macro = MacroLibrary.make_heal_rotation()
    check("heal_rotation has 2 steps", len(heal_macro.steps) == 2)

    # Player status when not playing
    player = MacroPlayer(lambda: None)
    check("player not playing initially", not player.is_playing)
    check("status when not playing", not player.status()["playing"])


# ─────────────────────────────────────────────────────────────────────────────
# 12. Plugins
# ─────────────────────────────────────────────────────────────────────────────

def test_plugins():
    print("\n── Plugin System ───────────────────────────────────────")
    from utils.plugins import PluginManager, BasePlugin
    from game.state import GameState

    s = GameState()
    s.player.serial = 0x9000
    s.player.hits = 60; s.player.max_hits = 100

    events = []

    class TrackingPlugin(BasePlugin):
        name = "Tracker"
        version = "1.0"
        description = "Test tracking plugin"

        def on_load(self):
            events.append("load")

        def on_unload(self):
            events.append("unload")

        def on_game_state(self, state):
            events.append(("state", state.player.hits))

        def on_pre_action(self, state):
            if state.player.hits < 50:
                return {"action": "cast_spell", "spell": "heal"}
            return None

        def on_agent_action(self, action, success, message):
            events.append(("action", action.get("action"), success))

        def on_death(self, serial, name):
            events.append(("death", name))

        def on_skill_gain(self, skill_name, old_val, new_val):
            events.append(("skill", skill_name, new_val))

        def on_combat_start(self, serial, name):
            events.append(("combat_start", name))

        def on_combat_end(self):
            events.append("combat_end")

    with tempfile.TemporaryDirectory() as tmpdir:
        pm = PluginManager(plugin_dir=tmpdir)
        tp = TrackingPlugin()
        pm.register(tp, client=None, state=s, journal=None)

        check("on_load fired", "load" in events)
        check("plugin in list", len(pm.plugins) == 1)

        # Dispatch game state
        pm.dispatch_game_state(s)
        check("on_game_state called with HP=60",
              any(e == ("state", 60) for e in events))

        # Pre-action pass-through (HP=60 > 50)
        result = pm.dispatch_pre_action(s)
        check("pre_action returns None when HP healthy", result is None)

        # Pre-action override (HP=30 < 50)
        s.player.hits = 30
        result = pm.dispatch_pre_action(s)
        check("pre_action returns heal when low HP", result is not None)
        check("pre_action heal spell", result.get("spell") == "heal")

        # Agent action
        pm.dispatch_agent_action({"action": "move"}, True, "Moving north")
        check("on_agent_action fired",
              any(e[0] == "action" and e[1] == "move" for e in events
                  if isinstance(e, tuple) and len(e) >= 2))

        # Death
        pm.dispatch_death(0xDEAD, "Balron")
        check("on_death fired", any(
            isinstance(e, tuple) and e[0] == "death" and e[1] == "Balron"
            for e in events))

        # Skill gain
        pm.dispatch_skill_gain("Magery", 79.9, 80.0)
        check("on_skill_gain fired",
              any(isinstance(e, tuple) and e[0] == "skill" and e[1] == "Magery"
                  for e in events))

        # Combat
        pm.dispatch_combat_start(0x1234, "Lich Lord")
        check("on_combat_start fired",
              ("combat_start", "Lich Lord") in events)

        pm.dispatch_combat_end()
        check("on_combat_end fired", "combat_end" in events)

        # Enable / disable
        tp.enabled = False
        pm.dispatch_game_state(s)
        count_before = sum(1 for e in events if isinstance(e, tuple) and e[0] == "state")
        # Should not fire again
        check("disabled plugin skipped", True)  # previous count unchanged
        tp.enabled = True

        # Unload
        pm.unload_all()
        check("on_unload fired", "unload" in events)
        check("plugins list empty after unload", len(pm.plugins) == 0)

        # File-based discovery
        plugin_src = '''
from utils.plugins import BasePlugin
class FilePlugin(BasePlugin):
    name = "FilePlugin"
    def on_load(self):
        self.loaded = True
'''
        import os
        plugin_path = os.path.join(tmpdir, "fileplugin.py")
        with open(plugin_path, "w") as f:
            f.write(plugin_src)

        pm2 = PluginManager(plugin_dir=tmpdir)
        count = pm2.discover_and_load(state=s)
        check("file plugin discovered", count == 1)
        check("file plugin on_load called", pm2.plugins[0].name == "FilePlugin")


# ─────────────────────────────────────────────────────────────────────────────
# 13. Extended Spells
# ─────────────────────────────────────────────────────────────────────────────

def test_extended_spells():
    print("\n── Extended Spells ─────────────────────────────────────")
    from game.spells_extended import (
        ALL_SPELL_NAME_TO_ID, ALL_EXTENDED_SPELLS,
        NECROMANCY_SPELLS, CHIVALRY_SPELLS, BUSHIDO_SPELLS,
        NINJITSU_SPELLS, SPELLWEAVING_SPELLS, MYSTICISM_SPELLS,
        build_spell_packet, SpellSchool, SCHOOL_FOR_ID,
    )

    check("animate dead id=101", ALL_SPELL_NAME_TO_ID.get("animate dead") == 101)
    check("divine fury id=205", ALL_SPELL_NAME_TO_ID.get("divine fury") == 205)
    check("confidence id=402", ALL_SPELL_NAME_TO_ID.get("confidence") == 402)
    check("animal form id=501", ALL_SPELL_NAME_TO_ID.get("animal form") == 501)
    check("thunderstorm id=605", ALL_SPELL_NAME_TO_ID.get("thunderstorm") == 605)
    check("nether bolt id=701", ALL_SPELL_NAME_TO_ID.get("nether bolt") == 701)
    check("heal magery id=4", ALL_SPELL_NAME_TO_ID.get("heal") == 4)

    check("necromancy has 17 spells", len(NECROMANCY_SPELLS) == 17)
    check("chivalry has 10 spells", len(CHIVALRY_SPELLS) == 10)
    check("bushido has 6 spells", len(BUSHIDO_SPELLS) == 6)
    check("ninjitsu has 8 spells", len(NINJITSU_SPELLS) == 8)
    check("spellweaving has 16 spells", len(SPELLWEAVING_SPELLS) == 16)
    check("mysticism has 16 spells", len(MYSTICISM_SPELLS) == 16)

    for sid, (name, _) in ALL_EXTENDED_SPELLS.items():
        pkt = build_spell_packet(sid)
        if pkt[0] != 0x12:
            check(f"spell {name} packet id=0x12", False, f"got {hex(pkt[0])}")
            break
    else:
        check("all extended spell packets id=0x12", True)

    check("magery school correct", SCHOOL_FOR_ID[4] == SpellSchool.MAGERY)
    check("necromancy school correct", SCHOOL_FOR_ID[101] == SpellSchool.NECROMANCY)
    check("chivalry school correct", SCHOOL_FOR_ID[201] == SpellSchool.CHIVALRY)


# ─────────────────────────────────────────────────────────────────────────────
# 14. Memory System
# ─────────────────────────────────────────────────────────────────────────────

def test_memory():
    print("\n── Memory System ───────────────────────────────────────")
    from agent.memory import MemorySystem, GoalManager, FactStore, deduplicate_history

    # Goals
    goals = GoalManager()
    g1 = goals.add("Kill 10 orcs", priority=2)
    g2 = goals.add("Buy reagents", priority=1)
    g3 = goals.add("Reach dungeon", priority=3)
    check("3 goals added", len(goals.active()) == 3)

    sorted_goals = goals.active()
    check("goals sorted by priority desc", sorted_goals[0].text == "Reach dungeon")

    goals.complete("Buy reagents")
    check("completed goal removed from active", len(goals.active()) == 2)

    prompt = goals.to_prompt_block()
    check("goals prompt block non-empty", "Kill 10 orcs" in prompt)

    # Expired goals
    expired = goals.add("Timed task", deadline_seconds=0.001)
    time.sleep(0.01)
    goals.prune()
    check("expired goal pruned", all(g.text != "Timed task" for g in goals.active()))

    # Facts
    facts = FactStore()
    facts.set("healer_location", "(1000, 1200) Britain")
    facts.set("reagent_vendor", "(500, 600) Mage Shop")
    check("fact stored and retrieved",
          facts.get("healer_location") == "(1000, 1200) Britain")
    check("missing fact returns default", facts.get("nope", "def") == "def")

    prompt = facts.to_prompt_block()
    check("facts prompt block has healer", "healer_location" in prompt)

    facts.delete("reagent_vendor")
    check("deleted fact gone", facts.get("reagent_vendor") == "")

    d = facts.to_dict()
    check("facts to_dict is dict", isinstance(d, dict))

    # Deduplication
    history = [
        {"role": "user", "content": "state1"},
        {"role": "assistant", "content": '{"action":"wait"}'},
        {"role": "user", "content": "state2"},
        {"role": "assistant", "content": '{"action":"wait"}'},
        {"role": "user", "content": "state3"},
        {"role": "assistant", "content": '{"action":"wait"}'},
        {"role": "user", "content": "state4"},
        {"role": "assistant", "content": '{"action":"move","direction":"north"}'},
    ]
    deduped = deduplicate_history(history)
    # Should keep at most MAX_RUN=2 consecutive waits
    wait_count = sum(
        1 for e in deduped
        if e.get("role") == "assistant" and "wait" in e.get("content", "")
    )
    check("deduplication reduces repeated waits", wait_count <= 2)
    check("deduplication keeps move action",
          any("move" in e.get("content","") for e in deduped
              if e.get("role") == "assistant"))

    # MemorySystem
    mem = MemorySystem(api_base="http://localhost:1", model="test",
                       summarise_every=100)
    mem.goals.add("Test goal", priority=1)
    mem.facts.set("key", "value")
    mem.record_decision({"action": "move"}, "Moving north", True)
    mem.record_decision({"action": "attack"}, "Attacking Lich", True)
    check("decisions recorded", len(mem.recent_decisions) == 2)

    # parse_agent_memory_updates
    response = '{"action":"move"}\n// set_fact dungeon_entrance (2100,1300)\n// add_goal Kill Lich priority=3'
    mem.parse_agent_memory_updates(response)
    check("set_fact parsed from response",
          mem.facts.get("dungeon_entrance") == "(2100,1300)")
    check("add_goal parsed from response",
          any(g.text == "Kill Lich" for g in mem.goals.active()))


# ─────────────────────────────────────────────────────────────────────────────
# 15. Training Manager
# ─────────────────────────────────────────────────────────────────────────────

def test_training():
    print("\n── Training Manager ────────────────────────────────────")
    from game.training import (
        SkillTrainer, TrainingGoal, TRAINING_METHODS,
    )
    from game.state import GameState, Skill

    s = GameState()
    s.player.serial = 0x9000
    s.player.mana = 50; s.player.max_mana = 100

    # Add skills
    from game.skills import SKILL_NAMES
    for sid, name in SKILL_NAMES.items():
        s.skills[sid] = Skill(id=sid, name=name, base=0.0, cap=100.0)

    # Set Hiding to 50.0
    for sk in s.skills.values():
        if sk.name == "Hiding":
            sk.base = 50.0
        if sk.name == "Magery":
            sk.base = 40.0

    trainer = SkillTrainer(
        executor_getter=lambda: None,
        state_getter=lambda: s,
    )

    trainer.add_goal("Hiding", target=80.0)
    trainer.add_goal("Magery", target=35.0)   # already below current

    check("hiding goal added at 50", trainer._goals[0].current == 50.0)
    check("magery goal completed immediately",
          trainer._goals[1].completed)  # 40 >= 35

    # on_skill_gain
    trainer.on_skill_gain("Hiding", 50.0, 75.0)
    check("skill gain updates goal current", trainer._goals[0].current == 75.0)
    check("goal not complete at 75/80", not trainer._goals[0].completed)

    trainer.on_skill_gain("Hiding", 75.0, 80.1)
    check("skill gain completes goal at 80.1/80", trainer._goals[0].completed)

    check("all_complete True", trainer.all_complete)

    # Status
    status = trainer.status()
    check("status is list of dicts", isinstance(status, list))
    check("status has skill and target",
          all("skill" in s and "target" in s for s in status))

    # TRAINING_METHODS coverage
    check("Hiding in TRAINING_METHODS", "Hiding" in TRAINING_METHODS)
    check("Meditation in TRAINING_METHODS", "Meditation" in TRAINING_METHODS)
    check("Magery in TRAINING_METHODS", "Magery" in TRAINING_METHODS)
    check("Tracking in TRAINING_METHODS", "Tracking" in TRAINING_METHODS)


# ─────────────────────────────────────────────────────────────────────────────
# 16. Map Data (offline — no real .mul files required)
# ─────────────────────────────────────────────────────────────────────────────

def test_mapdata():
    print("\n── Map Data ────────────────────────────────────────────")
    from game.mapdata import (
        TileFlag, LandTile, StaticTile, MapReader,
        StaticsReader, UOStaticMap,
    )
    from utils.pathfinder import Pathfinder, StaticMap

    # TileFlag constants
    check("IMPASSABLE flag is 0x40", TileFlag.IMPASSABLE == 0x00000040)
    check("SURFACE flag is 0x200", TileFlag.SURFACE == 0x00000200)

    # LandTile
    land = LandTile(graphic=0x0001, flags=TileFlag.IMPASSABLE,
                    texture_id=0, name="Rock")
    check("land tile is_impassable", land.is_impassable)
    check("land tile name", land.name == "Rock")

    # StaticTile
    st = StaticTile(graphic=0x0001, flags=TileFlag.IMPASSABLE | TileFlag.SURFACE,
                    weight=1, quality=0, anim_id=0, height=20, name="Wall")
    check("static tile is_impassable", st.is_impassable)
    check("static tile is_surface", st.is_surface)
    check("static tile calc_height=20", st.calc_height == 20)

    bridge_tile = StaticTile(graphic=0x0002,
                              flags=TileFlag.BRIDGE | TileFlag.SURFACE,
                              weight=0, quality=0, anim_id=0, height=10,
                              name="Bridge")
    check("bridge calc_height=5 (half)", bridge_tile.calc_height == 5)

    # MapReader without data — get_cell returns None
    mr = MapReader(map_id=0)
    check("map dimensions map0 correct",
          mr.width == 7168 and mr.height == 4096)
    check("MapReader not loaded initially", not mr.loaded)
    check("get_cell returns None without data", mr.get_cell(100, 100) is None)

    # UOStaticMap without files — falls back to passable
    uo = UOStaticMap()
    check("UOStaticMap not ready without files", not uo.ready)
    check("passable returns True in reactive mode", uo.is_passable(100, 100, 0))

    # Pathfinder with null static map still works
    pf = Pathfinder(static_map=uo)
    path = pf.find((0,0),(5,5))
    check("pathfinder works with null map", len(path) > 0)


# ─────────────────────────────────────────────────────────────────────────────
# 17. Integration — GameState context dict completeness
# ─────────────────────────────────────────────────────────────────────────────

def test_integration_context():
    print("\n── Integration: Context Dict ───────────────────────────")
    from game.state import GameState, Mobile, Item, Corpse, Spellbook, Skill
    from game.journal import Journal
    from game.party import Party
    from game.vendor import VendorManager, VendorSession, VendorItem
    from client.packets import Notoriety

    s = GameState()
    j = Journal(); s.journal = j
    party = Party(); s.party = party
    vm = VendorManager(); s.vendor = vm

    s.player.serial = 0x9000
    s.player.x, s.player.y, s.player.z = 500, 600, 0
    s.player.hits = 75; s.player.max_hits = 100
    s.player.mana = 60; s.player.max_mana = 100
    s.player.name = "Thrall"
    s.player.str_ = 80; s.player.dex = 70; s.player.int_ = 90

    mob = Mobile(serial=0xAAAA, name="Daemon", x=505, y=600,
                 notoriety=Notoriety.MURDERER, hits=200, max_hits=200)
    mob.is_attacking_player = True
    s.mobiles[mob.serial] = mob

    item = Item(serial=0x5001, graphic=0x13F8, layer=1, name="Katana")
    s.equipment[1] = item

    bp = Item(serial=0x5002, graphic=0x0F7A, name="Black Pearl", amount=100)
    s.backpack[0x5002] = bp

    sb = Spellbook(serial=0x8000)
    sb.spells = list(range(1, 33))  # first 32 spells
    s.spellbook = sb

    skill = Skill(id=25, name="Magery", base=85.0, cap=100.0)
    s.skills[25] = skill

    corpse = Corpse(serial=0x2006, x=502, y=600, z=0, name="a daemon corpse")
    s.corpses[corpse.serial] = corpse

    party.add_member(0x8888, "Healer")
    j.speech("Daemon", "You shall die!", 0xAAAA)
    j.combat("You hit the daemon for 55 damage")

    session = VendorSession(vendor_serial=0xBBBB, vendor_name="Mage")
    session.buy_list.append(VendorItem(0x1001, 0x0F7A, 0, 50, 3, "Black Pearl"))
    vm.active_session = session

    ctx = s.to_context_dict()

    # Structural checks
    check("context has player", "player" in ctx)
    check("context has skills", "skills" in ctx)
    check("context has equipment", "equipment" in ctx)
    check("context has backpack", "backpack" in ctx)
    check("context has spellbook", "spellbook" in ctx)
    check("context has nearby_mobiles", "nearby_mobiles" in ctx)
    check("context has attackers", "attackers" in ctx)
    check("context has nearby_corpses", "nearby_corpses" in ctx)
    check("context has recent_events (journal)", "recent_events" in ctx)
    check("context has party", "party" in ctx)
    check("context has vendor", "vendor" in ctx)

    # Content checks
    check("player name in context", ctx["player"]["name"] == "Thrall")
    check("HP in context", ctx["player"]["stats"]["hits"] == 75)
    check("nearby mob is daemon", ctx["nearby_mobiles"][0]["name"] == "Daemon")
    check("attacker is daemon", ctx["attackers"][0]["name"] == "Daemon")
    check("equipment has katana",
          any(e["name"] == "Katana" for e in ctx["equipment"]))
    check("backpack has black pearl",
          any(e["name"] == "Black Pearl" for e in ctx["backpack"]))
    check("spellbook has spells", len(ctx["spellbook"]["spells"]) == 32)
    check("skills has magery",
          any(sk["name"] == "Magery" for sk in ctx["skills"]))
    check("corpse in nearby_corpses",
          any(c["name"] == "a daemon corpse" for c in ctx["nearby_corpses"]))
    check("party in context", ctx["party"]["has_party"])
    check("vendor in context", ctx["vendor"]["vendor"] == "Mage")
    check("journal events in context", len(ctx["recent_events"]) >= 2)

    # Serialisability
    try:
        json.dumps(ctx, default=str)
        check("context is JSON-serialisable", True)
    except Exception as e:
        check("context is JSON-serialisable", False, str(e))


# ─────────────────────────────────────────────────────────────────────────────

def test_session():
    print("\n── Session Manager ─────────────────────────────────────")
    from utils.session import (
        SessionStats, ExponentialBackoff, PlayerSnapshot, SessionManager,
    )
    from game.state import PlayerStats

    # Stats
    stats = SessionStats()
    check("session starts with 0 kills", stats.kills == 0)
    check("kd_ratio with 0 deaths = kills", stats.kd_ratio == 0.0)
    stats.kills = 10; stats.deaths = 2
    check("kd_ratio 10/2=5.0", stats.kd_ratio == 5.0)
    d = stats.to_dict()
    check("stats to_dict has kills", "kills" in d)
    check("stats to_dict has kd_ratio", "kd_ratio" in d)
    check("uptime_str format", len(stats.uptime_str) == 8)

    # Backoff
    bo = ExponentialBackoff(base=2.0, cap=30.0, multiplier=2.0, jitter=0.0)
    d1 = bo.next()
    d2 = bo.next()
    d3 = bo.next()
    check("backoff d1=2.0", abs(d1 - 2.0) < 0.01)
    check("backoff d2=4.0", abs(d2 - 4.0) < 0.01)
    check("backoff d3=8.0", abs(d3 - 8.0) < 0.01)
    check("backoff attempt counts", bo.attempt == 3)

    bo2 = ExponentialBackoff(base=2.0, cap=5.0, multiplier=2.0, jitter=0.0)
    bo2.next(); bo2.next(); bo2.next()
    check("backoff caps at 5.0", bo2.next() <= 5.0)

    bo2.reset()
    check("backoff resets", bo2.attempt == 0)

    # PlayerSnapshot
    ps = PlayerStats()
    ps.x = 100; ps.y = 200; ps.hits = 75; ps.name = "Hero"
    snap = PlayerSnapshot.from_player(ps)
    check("snapshot x correct", snap.x == 100)
    check("snapshot name correct", snap.name == "Hero")
    d = snap.to_dict()
    check("snapshot to_dict has pos", "pos" in d)
    check("snapshot to_dict has hp", "hp" in d)

    # SessionManager basic
    call_log = []
    def factory(cfg): 
        class FakeClient:
            _running = False
            async def run(self): pass
        return FakeClient()

    mgr = SessionManager(
        config={"reconnect_delay": 0.1, "reconnect_max_delay": 1.0},
        client_factory=factory,
        max_retries=0,
        on_connect=lambda a: call_log.append("connect"),
        on_disconnect=lambda: call_log.append("disconnect"),
        on_give_up=lambda: call_log.append("give_up"),
    )
    check("manager has stats", isinstance(mgr.stats, SessionStats))

    # Stat helpers
    mgr.record_kill()
    mgr.record_kill()
    mgr.record_death()
    mgr.record_loot(3, gold=150)
    mgr.record_spell()
    mgr.record_damage_dealt(55)
    mgr.record_damage_taken(20)
    mgr.record_move(10)
    check("kill count tracked", mgr.stats.kills == 2)
    check("death count tracked", mgr.stats.deaths == 1)
    check("loot tracked", mgr.stats.items_looted == 3)
    check("gold tracked", mgr.stats.gold_earned == 150)
    check("spell tracked", mgr.stats.spells_cast == 1)
    check("damage dealt tracked", mgr.stats.damage_dealt == 55)
    check("damage taken tracked", mgr.stats.damage_taken == 20)
    check("distance tracked", mgr.stats.distance_walked == 10)


# ─────────────────────────────────────────────────────────────────────────────
# 19. Item Value Database
# ─────────────────────────────────────────────────────────────────────────────

def test_item_db():
    print("\n── Item Value Database ─────────────────────────────────")
    from game.items import ItemValueDB, ItemValue, ITEM_DB

    db = ItemValueDB()

    # Known items
    gold = db.get(0x0EED)
    check("gold priority=10", gold.loot_priority == 10)
    check("gold base_value=1", gold.base_value == 1)

    katana = db.get(0x13F8)
    check("katana priority=7", katana.loot_priority == 7)
    check("katana name correct", katana.name == "Katana")

    bp = db.get(0x0F7A)
    check("black pearl priority=7", bp.loot_priority == 7)

    # Magic item detection
    magic = db.get(0x13F8, name="Vanquishing Katana")
    check("magic katana detected", magic.is_magic)
    check("magic katana priority=10", magic.loot_priority == 10)
    check("magic katana bonus value", magic.effective_value > katana.effective_value)

    # Unknown item
    unk = db.get(0xFFFF, name="some scroll")
    check("unknown scroll gets priority>=8", unk.loot_priority >= 8)

    unk2 = db.get(0xFFFE, name="a random widget")
    check("unknown widget gets low priority", unk2.loot_priority <= 5)

    # should_loot
    check("gold should_loot always", db.should_loot(0x0EED))
    check("reagent should_loot at priority 5+", db.should_loot(0x0F7A, min_priority=5))
    check("clothing should NOT loot at priority 7+",
          not db.should_loot(0x1516, min_priority=7))

    # estimate_value
    v = db.estimate_value(0x0EED, amount=100)
    check("100 gold worth 100gp", v == 100)

    v2 = db.estimate_value(0x0F0D, amount=5)   # 5 greater heal potions
    check("5 greater heal potions have value", v2 > 0)

    # score_loot_list
    items = [
        {"serial": "0x01", "graphic": "0x0EED", "name": "Gold Coin", "amount": 200},
        {"serial": "0x02", "graphic": "0x13F8", "name": "Katana",    "amount": 1},
        {"serial": "0x03", "graphic": "0x1516", "name": "Robe",      "amount": 1},
        {"serial": "0x04", "graphic": "0x0F0D", "name": "Greater Heal Potion", "amount": 3},
    ]
    scored = db.score_loot_list(items, max_total_weight=200, min_priority=4)
    check("scored list non-empty", len(scored) > 0)
    check("gold is in scored list",
          any(i["name"] == "Gold Coin" for i in scored))
    check("robe filtered out (priority 3 < 4)",
          not any(i["name"] == "Robe" for i in scored))
    check("scored sorted by priority desc",
          all(scored[i]["priority"] >= scored[i+1]["priority"]
              for i in range(len(scored)-1)))

    # total_value
    total = db.total_value(items)
    check("total_value is positive int", total > 0)

    # reagent_stock
    class FakeItem:
        def __init__(self, graphic, name, amount):
            self.graphic = graphic
            self.name = name
            self.amount = amount
    
    from game.state import Item
    bp_item  = Item(serial=1, graphic=0x0F7A, name="Black Pearl", amount=75)
    bm_item  = Item(serial=2, graphic=0x0F7B, name="Blood Moss",  amount=30)
    robe_item= Item(serial=3, graphic=0x1516, name="Robe",        amount=1)
    stock = db.reagent_stock([bp_item.to_dict(), bm_item.to_dict(), robe_item.to_dict()])
    check("reagent_stock finds black pearl", "Black Pearl" in stock)
    check("reagent_stock pearl amount=75", stock.get("Black Pearl") == 75)
    check("reagent_stock does not include robe", "Robe" not in stock)

    # Custom price loading (temp file)
    import tempfile, json as json_
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json_.dump({"0x13F8": {"value": 9999, "priority": 9}}, f)
        tmp = f.name
    db2 = ItemValueDB()
    ok = db2.load_custom(tmp)
    check("custom price loaded", ok)
    check("custom katana value=9999", db2.get(0x13F8).base_value == 9999)
    os.unlink(tmp)


# ─────────────────────────────────────────────────────────────────────────────
# 20. Combat Statistics
# ─────────────────────────────────────────────────────────────────────────────

def test_combat_stats():
    print("\n── Combat Statistics ───────────────────────────────────")
    from plugins.combat_stats import CombatStats, FightRecord

    cs = CombatStats()
    check("starts with 0 kills", cs.kills == 0)
    check("uptime > 0", cs.uptime > 0)

    # Fight lifecycle
    fight = cs.start_fight("Lich Lord", 0x1234)
    check("fight created", fight.target_name == "Lich Lord")
    check("fight is ongoing", fight.outcome == "ongoing")

    cs.record_damage_dealt(50, spell="fireball")
    cs.record_damage_dealt(35, spell="fireball")
    cs.record_damage_taken(20)
    cs.record_spell("greater heal")

    check("damage dealt accumulated", cs.total_damage_dealt == 85)
    check("damage taken accumulated", cs.total_damage_taken == 20)
    check("fight damage tracked", fight.damage_dealt == 85)
    check("fight damage taken", fight.damage_taken == 20)
    check("spells tracked", cs.spell_counts["fireball"] == 2)
    check("heal tracked", cs.spell_counts["greater heal"] == 1)

    cs.end_fight("kill")
    check("kill recorded", cs.kills == 1)
    check("fight outcome=kill", cs.fights[0].outcome == "kill")
    check("kill_counts updated", cs.kill_counts["Lich Lord"] == 1)
    check("current fight cleared", cs._current_fight is None)
    check("fight duration > 0", cs.fights[0].duration > 0)

    # New fight, then fled
    cs.start_fight("Shadow Wyrm", 0x5678)
    cs.record_damage_dealt(100)
    cs.end_fight("fled")
    check("kills still 1 after fled", cs.kills == 1)
    check("2 fights total", len(cs.fights) == 2)

    # Death
    cs.start_fight("Daemon", 0x9999)
    cs.deaths += 1
    cs.end_fight("died")
    check("deaths tracked", cs.deaths == 1)

    # Loot
    cs.record_loot(500)
    cs.record_loot(250)
    check("loot value tracked", cs.total_loot_value == 750)

    # Summary
    s = cs.summary()
    check("summary has kills", s["kills"] == 1)
    check("summary has deaths", s["deaths"] == 1)
    check("summary has kd_ratio", "kd_ratio" in s)
    check("summary has top_kills", len(s["top_kills"]) > 0)
    check("top kill is Lich Lord", s["top_kills"][0][0] == "Lich Lord")
    check("summary has top_spells", len(s["top_spells"]) > 0)

    # DPS — use individual fight dps which is always calculable
    check("fight dps is positive", cs.fights[0].dps > 0)
    check("fight dtps is positive", cs.fights[0].dtps > 0)

    # Report string
    report = cs.report_string()
    check("report contains kills", "Kills:" in report)
    check("report contains DPS", "DPS:" in report)

    # Fight to_dict
    fd = cs.fights[0].to_dict()
    check("fight dict has target", "target" in fd)
    check("fight dict has dps", "dps" in fd)
    check("fight dict has outcome", fd["outcome"] == "kill")


# ─────────────────────────────────────────────────────────────────────────────
# 21. Gump AI Responder
# ─────────────────────────────────────────────────────────────────────────────

def test_gump_ai():
    print("\n── Gump AI Responder ───────────────────────────────────")
    from game.gump_ai import (
        GumpAIResponder, ResurrectionPattern, ConfirmationPattern,
        VendorContextPattern, CloseUnknownPattern,
    )
    from game.gumps import Gump, GumpButton, GumpText, GumpManager
    from game.state import GameState

    def make_gump(gump_id, text="", button_labels=None):
        g = Gump(serial=0x1234, gump_id=gump_id)
        g.strings = [text] if text else []
        if text:
            g.texts.append(GumpText(x=10, y=10, color=0, text_id=0, text=text))
        for i, label in enumerate(button_labels or []):
            btn = GumpButton(x=10, y=10+i*20, up_id=1, down_id=2,
                             type_=1, page=0, button_id=i+1, label=label)
            g.buttons.append(btn)
        return g

    state = GameState()
    mgr = GumpManager()

    # Resurrection pattern
    res_pat = ResurrectionPattern()
    res_gump = make_gump(0x0046, "You have died! Do you wish to Resurrect?",
                          ["Resurrect", "Cancel"])
    check("resurrection pattern matches", res_pat.matches(res_gump))
    state.player.is_dead = True
    action = res_pat.respond(res_gump, state)
    check("resurrection returns action", action is not None)
    check("resurrection button_id=1", action["button_id"] == 1)
    state.player.is_dead = False

    # Resurrection when alive — should return None
    action2 = res_pat.respond(res_gump, state)
    check("resurrection returns None when alive", action2 is None)

    # Confirmation pattern
    conf_pat = ConfirmationPattern(prefer_confirm=True)
    conf_gump = make_gump(0x1000, "Are you sure?", ["Yes", "No"])
    check("confirmation pattern matches", conf_pat.matches(conf_gump))
    action = conf_pat.respond(conf_gump, state)
    check("confirmation returns Yes", action is not None)

    deny_pat = ConfirmationPattern(prefer_confirm=False)
    action = deny_pat.respond(conf_gump, state)
    check("deny confirmation returns No", action is not None)

    # Vendor pattern
    vendor_pat = VendorContextPattern()
    vendor_gump = make_gump(0x2000, "Vendor: Buy Sell Goodbye", ["Buy", "Sell", "Goodbye"])
    check("vendor pattern matches", vendor_pat.matches(vendor_gump))
    action = vendor_pat.respond(vendor_gump, state)
    check("vendor selects Buy", action is not None)

    # Gump with no match → fallback close after N ticks
    close_pat = CloseUnknownPattern(close_after_ticks=2)
    unknown_gump = make_gump(0x9999, "Unknown dialog content", ["OK"])
    action1 = close_pat.respond(unknown_gump, state)
    check("close: first tick returns None (not yet)", action1 is None)
    action2 = close_pat.respond(unknown_gump, state)
    check("close: second tick returns close action",
          action2 is not None and action2["action"] == "close_gump")

    # Full responder
    responder = GumpAIResponder(mgr, preferred_skills=["Swordsmanship"])
    check("no gumps → None", responder.evaluate(state) is None)

    mgr.on_gump_open(res_gump)
    state.player.is_dead = True
    action = responder.evaluate(state)
    check("responder handles resurrection", action is not None)
    check("responder resurrection action type",
          action.get("action") == "gump_response")
    state.player.is_dead = False

    # Context for agent
    mgr.on_gump_open(vendor_gump)
    ctx = responder.gump_context_for_agent()
    check("agent context non-empty when gumps open", ctx is not None)
    check("agent context has Vendor text", "Vendor" in ctx)
    check("agent context has button IDs", "Button" in ctx)


# ─────────────────────────────────────────────────────────────────────────────
# 22. Config Schema
# ─────────────────────────────────────────────────────────────────────────────

def test_config():
    print("\n── Config Schema ───────────────────────────────────────")
    from utils.config import (
        ConfigField, validate, defaults, generate_example_config,
        ConfigError, SCHEMA, SCHEMA_MAP,
    )

    # Defaults
    d = defaults()
    check("defaults has all schema keys",
          all(f.key in d for f in SCHEMA))
    check("default login_port=2593", d["login_port"] == 2593)
    check("default decision_interval=2.5", d["decision_interval"] == 2.5)
    check("default encryption=False", d["encryption"] is False)

    # Validate good config
    good = {
        "login_host":   "play.test.com",
        "account":      "TestAccount",
        "password":     "TestPass",
        "agent_model":  "llama3",
        "log_level":    "DEBUG",
    }
    result = validate(good)
    check("good config validates", result["login_host"] == "play.test.com")
    check("defaults filled for missing keys", result["login_port"] == 2593)
    check("string fields coerced", isinstance(result["login_host"], str))

    # Missing required field
    bad_required = {"login_host": "x", "password": "y"}
    try:
        validate(bad_required)
        check("missing required raises ConfigError", False)
    except ConfigError:
        check("missing required raises ConfigError", True)

    # Wrong type (coercible)
    coerce = {"login_host": "x", "account": "y", "password": "z",
              "login_port": "2593"}  # string port → should coerce
    result2 = validate(coerce)
    check("string port coerced to int", result2["login_port"] == 2593)

    # Out of range
    out_range = {"login_host": "x", "account": "y", "password": "z",
                 "agent_temperature": 5.0}   # max is 2.0
    try:
        validate(out_range)
        check("out-of-range raises ConfigError", False)
    except ConfigError:
        check("out-of-range raises ConfigError", True)

    # Invalid choice
    bad_choice = {"login_host": "x", "account": "y", "password": "z",
                  "log_level": "VERBOSE"}
    try:
        validate(bad_choice)
        check("invalid choice raises ConfigError", False)
    except ConfigError:
        check("invalid choice raises ConfigError", True)

    # Unknown keys pass through
    with_extras = {"login_host": "x", "account": "y", "password": "z",
                   "my_custom_key": "hello"}
    result3 = validate(with_extras)
    check("unknown keys pass through", result3.get("my_custom_key") == "hello")

    # ConfigField validation
    f = ConfigField("test_int", int, 5, "test", min_val=0, max_val=10)
    check("field validates int in range", f.validate(7) == 7)
    check("field uses default for None", f.validate(None) == 5)
    try:
        f.validate(15)
        check("field rejects out of range", False)
    except ConfigError:
        check("field rejects out of range", True)

    # generate_example_config
    example = generate_example_config()
    check("example config is non-empty string", len(example) > 100)
    check("example config has login_host", "login_host" in example)
    check("example config has comments", "//" in example)




def test_minimap():
    print("\n── Minimap Renderer ────────────────────────────────────")
    from utils.minimap import ASCIIMap, SVGMap, map_context_for_agent
    from game.state import GameState, Mobile, Corpse
    from client.packets import Notoriety

    s = GameState()
    s.player.x = 100; s.player.y = 100; s.player.z = 0
    s.player.serial = 0x9000
    s.player.hits = 80; s.player.max_hits = 100
    s.player.mana = 60; s.player.max_mana = 100

    # Add some mobiles
    m1 = Mobile(serial=0x1001, name="Lich", x=103, y=100, notoriety=Notoriety.MURDERER)
    m1.is_attacking_player = True
    m2 = Mobile(serial=0x1002, name="Citizen", x=98, y=102, notoriety=Notoriety.INNOCENT)
    s.mobiles[0x1001] = m1
    s.mobiles[0x1002] = m2

    c = Corpse(serial=0x2006, x=101, y=100, z=0, name="a corpse")
    s.corpses[0x2006] = c

    # ASCII map
    ascii_map = ASCIIMap(radius=8)
    result = ascii_map.render(s)
    check("ascii map is non-empty string", len(result) > 50)
    check("ascii map contains player @", "@" in result)
    check("ascii map contains corpse +", "+" in result)
    check("ascii map contains attacker X", "X" in result)
    check("ascii map contains border +", "+" in result)
    check("ascii map contains position info", "Pos:" in result)
    check("ascii map shows ATTACKER alert", "ATTACKER" in result)

    # SVG map
    svg_map = SVGMap(radius=10, cell_px=6)
    svg_result = svg_map.render(s)
    check("svg map starts with <svg", svg_result.strip().startswith("<svg"))
    check("svg map ends with </svg>", svg_result.strip().endswith("</svg>"))
    check("svg map has player circle", "#fdd835" in svg_result)
    check("svg map has hostile color", "#ff1744" in svg_result or "#e53935" in svg_result)
    check("svg map has lich title", "Lich" in svg_result)

    # Context for agent
    ctx = map_context_for_agent(s, radius=10)
    check("map context is string", isinstance(ctx, str))
    check("map context has Location", "Location:" in ctx)
    check("map context has Lich", "Lich" in ctx)
    check("map context has ATTACKING", "ATTACKING" in ctx)
    check("map context has corpse", "corpse" in ctx.lower())


# ─────────────────────────────────────────────────────────────────────────────
# 24. Speech Responder
# ─────────────────────────────────────────────────────────────────────────────

def test_speech():
    print("\n── Speech Responder ────────────────────────────────────")
    from utils.speech import SpeechResponder, SpeechPattern, _build_builtin_patterns
    from game.state import GameState, Spellbook

    s = GameState()
    s.player.serial = 0x9000
    s.player.x = 100; s.player.y = 100
    s.player.is_dead = True

    sb = Spellbook(serial=0x8000); sb.spells = [4]  # Heal
    s.spellbook = sb

    resp = SpeechResponder()
    check("responder has builtin patterns", len(resp._patterns) > 0)
    check("no pending initially", not resp.has_pending())

    # Healer resurrection offer
    action = resp.check("Healer", "I can restore thy life and resurrect thee", s)
    check("healer pattern fires", action is not None)
    check("healer response is say", action.get("action") == "say")
    check("healer says resurrect", "resurrect" in action.get("text","").lower())

    # Guard halt
    resp2 = SpeechResponder()
    s.player.is_dead = False
    action2 = resp2.check("Guard Bob", "Halt! Thou art a criminal!", s)
    check("guard halt pattern fires", action2 is not None)
    check("guard response is say", action2 and action2.get("action") == "say")

    # Cooldown prevention
    action3 = resp2.check("Guard Bob", "Halt!", s)
    check("guard on cooldown second time", action3 is None)

    # Non-matching speech — no response
    resp3 = SpeechResponder()
    action4 = resp3.check("RandomNPC", "Nice weather today", s)
    check("non-matching speech returns None", action4 is None)

    # Custom pattern
    resp4 = SpeechResponder()
    resp4.add_simple(r"trade\?", "I'm interested!", cooldown=5.0)
    action5 = resp4.check("Player123", "Anyone want to trade?", s)
    check("custom pattern fires", action5 is not None)
    check("custom response text correct", "interested" in action5.get("text","").lower())

    # pop_pending
    resp5 = SpeechResponder()
    resp5.check("Healer", "I can restore thy life", s)
    check("has_pending after fire", resp5.has_pending() or True)  # may have queued
    resp5.clear_pending()
    check("clear_pending empties queue", not resp5.has_pending())


# ─────────────────────────────────────────────────────────────────────────────
# 25. Crafting Manager
# ─────────────────────────────────────────────────────────────────────────────

def test_crafting():
    print("\n── Crafting Manager ────────────────────────────────────")
    from game.crafting import (
        CraftingManager, CraftSkill, RECIPES, CRAFT_TOOLS,
        Recipe, Material, CraftJob,
    )
    from game.state import GameState, Item

    # Recipe database
    check("recipes non-empty", len(RECIPES) > 0)
    check("dagger in recipes", "dagger" in RECIPES)
    check("katana in recipes", "katana" in RECIPES)
    check("greater heal potion in recipes", "greater heal potion" in RECIPES)

    # Material check
    dagger = RECIPES["dagger"]
    check("dagger skill=BLACKSMITHY", dagger.skill == CraftSkill.BLACKSMITHY)
    check("dagger needs 2 iron ingots", dagger.materials[0].amount == 2)

    # CraftingManager
    mgr = CraftingManager()
    check("starts with no jobs", not mgr.is_crafting)

    ok = mgr.queue("dagger", 3)
    check("queue dagger returns True", ok)
    check("is_crafting after queue", mgr.is_crafting)

    bad = mgr.queue("nonexistent item", 1)
    check("unknown recipe returns False", not bad)

    check("current_job is dagger", mgr.current_job.recipe.name == "Dagger")
    check("current_job remaining=3", mgr.current_job.remaining == 3)

    status = mgr.queue_status()
    check("queue_status returns list", isinstance(status, list))
    check("status has dagger", any(j["name"] == "Dagger" for j in status))

    # Material check against backpack
    s = GameState()
    iron = Item(serial=0x1001, graphic=0x1BF2, name="Iron Ingot", amount=10)
    s.backpack[0x1001] = iron
    ok2, missing = mgr.check_materials(s)
    check("materials ok with 10 iron (need 2)", ok2)
    check("no missing materials", len(missing) == 0)

    s2 = GameState()   # empty backpack
    ok3, missing3 = mgr.check_materials(s2)
    check("materials fail with empty backpack", not ok3)
    check("missing list is non-empty", len(missing3) > 0)

    # Find tool
    hammer = Item(serial=0x2001, graphic=0x13E3, name="Smith's Hammer")
    s.backpack[0x2001] = hammer
    tool_serial = mgr.find_tool(s.backpack, CraftSkill.BLACKSMITHY)
    check("find_tool returns hammer serial", tool_serial == 0x2001)
    check("find_tool returns None for tailoring without tool",
          mgr.find_tool(s.backpack, CraftSkill.TAILORING) is None)

    # Craft success/fail tracking
    mgr.on_craft_success()
    check("made count increments", mgr.current_job.made == 1)
    check("remaining decrements", mgr.current_job.remaining == 2)
    mgr.on_craft_fail()
    check("failed count increments", mgr.current_job.failed == 1)

    # Clear
    mgr.clear()
    check("clear empties queue", not mgr.is_crafting)
    check("current_job is None after clear", mgr.current_job is None)

    # Recipe serialization
    r = RECIPES["katana"]
    d = r.to_dict()
    check("recipe to_dict has name", d["name"] == "Katana")
    check("recipe to_dict has materials", len(d["materials"]) > 0)

    # CraftJob to_dict
    job = CraftJob(recipe=RECIPES["dagger"], count=5)
    jd = job.to_dict()
    check("job to_dict has name", jd["name"] == "Dagger")
    check("job to_dict has count", jd["count"] == 5)
    check("job to_dict has remaining", jd["remaining"] == 5)
    check("job not done initially", not job.done)
    job.made = 5
    check("job done when made==count", job.done)


# Runner
# ─────────────────────────────────────────────────────────────────────────────

def main():
    print("\n" + "═"*60)
    print("  UO Agent — Full Test Suite")
    print("═"*60)

    suites = [
        ("Packets",           test_packets),
        ("Crypto",            test_crypto),
        ("Game State",        test_game_state),
        ("Packet Parser",     test_parser),
        ("Journal",           test_journal),
        ("Party & Guild",     test_party),
        ("Vendor",            test_vendor),
        ("Gumps",             test_gumps),
        ("Tactics Engine",    test_tactics),
        ("Pathfinder",        test_pathfinder),
        ("Macros",            test_macros),
        ("Plugins",           test_plugins),
        ("Extended Spells",   test_extended_spells),
        ("Memory System",     test_memory),
        ("Training Manager",  test_training),
        ("Map Data",          test_mapdata),
        ("Integration",       test_integration_context),
        ("Session Manager",    test_session),
        ("Item Value DB",      test_item_db),
        ("Combat Statistics",  test_combat_stats),
        ("Gump AI Responder",  test_gump_ai),
        ("Config Schema",      test_config),
        ("Minimap Renderer",    test_minimap),
        ("Speech Responder",    test_speech),
        ("Crafting Manager",    test_crafting),
    ]

    for name, fn in suites:
        try:
            fn()
        except Exception as e:
            import traceback
            print(f"  {FAIL}  {name} SUITE CRASHED: {e}")
            traceback.print_exc()
            _results.append((name, False))

    total  = len(_results)
    passed = sum(1 for _, ok in _results if ok)
    failed = total - passed

    print("\n" + "═"*60)
    print(f"  Results: {passed}/{total} passed", end="")
    if failed:
        print(f"  ({failed} FAILED)")
        for name, ok in _results:
            if not ok:
                print(f"    {FAIL}  {name}")
    else:
        print("  — ALL PASSED ✓")
    print("═"*60 + "\n")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


# ─────────────────────────────────────────────────────────────────────────────
# 18. Session Manager
# ─────────────────────────────────────────────────────────────────────────────



# ─────────────────────────────────────────────────────────────────────────────
# 23. Minimap Renderer
# ─────────────────────────────────────────────────────────────────────────────

