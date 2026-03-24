"""
Ultima Online Packet Definitions
Covers the classic UO protocol used by OSI shards and most freeshards.
Packet IDs and structures based on the well-documented UO protocol.
"""

import struct
from enum import IntEnum, IntFlag
from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# Packet IDs (client -> server)
# ---------------------------------------------------------------------------
class ClientPacket(IntEnum):
    CREATE_CHARACTER     = 0x00
    WALK_REQUEST         = 0x02
    TALK_REQUEST         = 0x03
    ARM_DISARM           = 0x04  # attack request
    PICK_UP_ITEM         = 0x07
    DROP_ITEM            = 0x08
    SINGLE_CLICK         = 0x09
    DOUBLE_CLICK         = 0x06
    LOOK_REQUEST         = 0x09
    WEAR_ITEM            = 0x13
    RESYNC_REQUEST       = 0x22
    SWING                = 0x2C  # used in some shards
    SKILL_LOCK           = 0x3A
    BUY_ITEMS            = 0x3B
    LOGIN_REQUEST        = 0x5D  # game login
    CAST_SPELL           = 0x5F  # target spell via macro ID
    MACRO               = 0x12  # string command / action macro
    GUMP_RESPONSE        = 0xB1
    PING                 = 0x73
    MOVE_ACK             = 0x22
    TARGET_RESPONSE      = 0x6C
    ATTACK_REQUEST       = 0x05
    USE_SKILL            = 0x12  # via macro 0x24 subcommand
    ACCOUNT_LOGIN        = 0x80
    SERVER_SELECT        = 0xA0
    CHARACTER_SELECT     = 0x5D

# ---------------------------------------------------------------------------
# Packet IDs (server -> client)
# ---------------------------------------------------------------------------
class ServerPacket(IntEnum):
    CHAR_LOCALE_BODY     = 0x1B  # initial login position
    DRAW_GAME_PLAYER     = 0x20
    WALK_DENIED          = 0x21
    WALK_ACK             = 0x22
    DRAW_OBJECT          = 0x78  # mobile / item update
    TALK                 = 0x1C  # unicode speech
    ATTACK_OK            = 0xAA
    HEALTH_BAR           = 0xA1
    MANA_BAR             = 0xA2
    STAM_BAR             = 0xA3
    MOBILE_STATUS        = 0x11
    MOBILE_UPDATE        = 0x20
    UPDATE_ITEM          = 0x1A
    ENTER_WORLD          = 0x1B
    MOBILE_MOVING        = 0x77
    MOBILE_INCOMING      = 0x78
    MOBILE_STATUS_SHORT  = 0x17  # hits / notoriety
    DAMAGE               = 0x0B
    TARGET_CURSOR        = 0x6C
    WEARABLE_ITEM        = 0x2E
    CONTAINER_CONTENTS   = 0x3C
    CONTAINER_OPEN       = 0x24
    DELETE_OBJECT        = 0x1D
    UPDATE_STATS         = 0x11
    SKILLS_UPDATE        = 0x3A
    SEASON               = 0xBC
    SEND_SPEECH          = 0x1C
    UNICODE_SPEECH       = 0xAE
    SERVER_LIST          = 0xA8
    CHAR_LIST            = 0xA9
    RELAY_SERVER         = 0x8C
    ENABLE_FEATURES      = 0xB9
    GLOBAL_LIGHT         = 0x4F
    PERSONAL_LIGHT       = 0x4E
    PLAY_SOUND           = 0x54
    TIME                 = 0x5B
    WEATHER              = 0x65
    BOOK_OPEN            = 0x93
    SPELLBOOK_OPEN       = 0xBF  # sub-command 0x1B
    LOGIN_COMPLETE       = 0x55
    LOGOUT_ACK           = 0xD1
    RESYNC               = 0x22

# ---------------------------------------------------------------------------
# Notoriety / karma flags
# ---------------------------------------------------------------------------
class Notoriety(IntEnum):
    INNOCENT    = 1   # blue
    FRIEND      = 2   # green  (guild / ally)
    ANIMAL      = 3   # grey (non-attackable neutral)
    CRIMINAL    = 4   # grey (attackable)
    ENEMY       = 5   # orange
    MURDERER    = 6   # red
    INVULNERABLE = 7  # yellow / staff

NOTORIETY_LABELS = {
    Notoriety.INNOCENT:    "innocent",
    Notoriety.FRIEND:      "friend",
    Notoriety.ANIMAL:      "neutral",
    Notoriety.CRIMINAL:    "criminal",
    Notoriety.ENEMY:       "enemy",
    Notoriety.MURDERER:    "murderer",
    Notoriety.INVULNERABLE:"invulnerable",
}

def notoriety_alignment(n: int) -> str:
    """Return a simple good/evil/neutral/natural label."""
    mapping = {
        Notoriety.INNOCENT:    "good",
        Notoriety.FRIEND:      "good",
        Notoriety.ANIMAL:      "natural",
        Notoriety.CRIMINAL:    "evil",
        Notoriety.ENEMY:       "evil",
        Notoriety.MURDERER:    "evil",
        Notoriety.INVULNERABLE:"neutral",
    }
    return mapping.get(n, "unknown")

# ---------------------------------------------------------------------------
# Direction constants
# ---------------------------------------------------------------------------
class Direction(IntEnum):
    NORTH     = 0
    NORTHEAST = 1
    EAST      = 2
    SOUTHEAST = 3
    SOUTH     = 4
    SOUTHWEST = 5
    WEST      = 6
    NORTHWEST = 7
    RUNNING   = 0x80  # OR mask

DIRECTION_NAMES = {v: k for k, v in Direction.__members__.items() if v < 0x80}

# ---------------------------------------------------------------------------
# Layer constants (equipment slots)
# ---------------------------------------------------------------------------
class Layer(IntEnum):
    NONE            = 0
    ONE_HAND        = 1
    TWO_HAND        = 2
    SHOES           = 3
    PANTS           = 4
    SHIRT           = 5
    HELM            = 6
    GLOVES          = 7
    RING            = 8
    TALISMAN        = 9
    NECK            = 10
    HAIR            = 11
    WAIST           = 12
    CHEST_ARMOR     = 13
    ARMS            = 14
    CLOAK           = 15
    BACKPACK        = 21
    ROBE            = 17
    SKIRT           = 18
    LEGS            = 19
    MOUNT           = 25
    VENDOR_BUY      = 26
    VENDOR_SELL     = 27
    BANK            = 28

LAYER_NAMES = {
    Layer.ONE_HAND:    "right hand",
    Layer.TWO_HAND:    "left hand",
    Layer.SHOES:       "shoes",
    Layer.PANTS:       "pants",
    Layer.SHIRT:       "shirt",
    Layer.HELM:        "helm",
    Layer.GLOVES:      "gloves",
    Layer.RING:        "ring",
    Layer.NECK:        "neck",
    Layer.CHEST_ARMOR: "chest armor",
    Layer.ARMS:        "arm armor",
    Layer.CLOAK:       "cloak",
    Layer.BACKPACK:    "backpack",
    Layer.LEGS:        "leg armor",
}

# ---------------------------------------------------------------------------
# Spell definitions (Magery spell book, circles 1-8)
# ---------------------------------------------------------------------------
SPELLS = {
    # Circle 1
    1:  ("Clumsy",           "Clumsy",          1),
    2:  ("Create Food",      "Create Food",      1),
    3:  ("Feeblemind",       "Feeblemind",       1),
    4:  ("Heal",             "Heal",             1),
    5:  ("Magic Arrow",      "Magic Arrow",      1),
    6:  ("Night Sight",      "Night Sight",      1),
    7:  ("Reactive Armor",   "Reactive Armor",   1),
    8:  ("Weaken",           "Weaken",           1),
    # Circle 2
    9:  ("Agility",          "Agility",          2),
    10: ("Cunning",          "Cunning",          2),
    11: ("Cure",             "Cure",             2),
    12: ("Harm",             "Harm",             2),
    13: ("Magic Trap",       "Magic Trap",       2),
    14: ("Magic Untrap",     "Magic Untrap",     2),
    15: ("Protection",       "Protection",       2),
    16: ("Strength",         "Strength",         2),
    # Circle 3
    17: ("Bless",            "Bless",            3),
    18: ("Fireball",         "Fireball",         3),
    19: ("Magic Lock",       "Magic Lock",       3),
    20: ("Poison",           "Poison",           3),
    21: ("Telekinesis",      "Telekinesis",      3),
    22: ("Teleport",         "Teleport",         3),
    23: ("Unlock",           "Unlock",           3),
    24: ("Wall of Stone",    "Wall of Stone",    3),
    # Circle 4
    25: ("Arch Cure",        "Arch Cure",        4),
    26: ("Arch Protection",  "Arch Protection",  4),
    27: ("Curse",            "Curse",            4),
    28: ("Fire Field",       "Fire Field",       4),
    29: ("Greater Heal",     "Greater Heal",     4),
    30: ("Lightning",        "Lightning",        4),
    31: ("Mana Drain",       "Mana Drain",       4),
    32: ("Recall",           "Recall",           4),
    # Circle 5
    33: ("Blade Spirits",    "Blade Spirits",    5),
    34: ("Dispel Field",     "Dispel Field",     5),
    35: ("Incognito",        "Incognito",        5),
    36: ("Magic Reflection", "Magic Reflection", 5),
    37: ("Mind Blast",       "Mind Blast",       5),
    38: ("Paralyze",         "Paralyze",         5),
    39: ("Poison Field",     "Poison Field",     5),
    40: ("Summon Creature",  "Summon Creature",  5),
    # Circle 6
    41: ("Dispel",           "Dispel",           6),
    42: ("Energy Bolt",      "Energy Bolt",      6),
    43: ("Explosion",        "Explosion",        6),
    44: ("Invisibility",     "Invisibility",     6),
    45: ("Mark",             "Mark",             6),
    46: ("Mass Curse",       "Mass Curse",       6),
    47: ("Paralyze Field",   "Paralyze Field",   6),
    48: ("Reveal",           "Reveal",           6),
    # Circle 7
    49: ("Chain Lightning",  "Chain Lightning",  7),
    50: ("Energy Field",     "Energy Field",     7),
    51: ("Flamestrike",      "Flamestrike",      7),
    52: ("Gate Travel",      "Gate Travel",      7),
    53: ("Mana Vampire",     "Mana Vampire",     7),
    54: ("Mass Dispel",      "Mass Dispel",      7),
    55: ("Meteor Swarm",     "Meteor Swarm",     7),
    56: ("Polymorph",        "Polymorph",        7),
    # Circle 8
    57: ("Earthquake",       "Earthquake",       8),
    58: ("Energy Vortex",    "Energy Vortex",    8),
    59: ("Resurrection",     "Resurrection",     8),
    60: ("Air Elemental",    "Air Elemental",    8),
    61: ("Summon Daemon",    "Summon Daemon",    8),
    62: ("Earth Elemental",  "Earth Elemental",  8),
    63: ("Fire Elemental",   "Fire Elemental",   8),
    64: ("Water Elemental",  "Water Elemental",  8),
}

SPELL_NAME_TO_ID = {v[0].lower(): k for k, v in SPELLS.items()}

# ---------------------------------------------------------------------------
# Packet builder helpers
# ---------------------------------------------------------------------------
def build_login_packet(account: str, password: str, key1: int = 0, key2: int = 0) -> bytes:
    """0x80 – Account Login"""
    pkt = bytearray(62)
    pkt[0] = 0x80
    acc = account.encode("ascii")[:30]
    pwd = password.encode("ascii")[:30]
    pkt[1:1+len(acc)] = acc
    pkt[31:31+len(pwd)] = pwd
    struct.pack_into(">B", pkt, 61, 0xFF)
    return bytes(pkt)

def build_server_select(index: int) -> bytes:
    """0xA0 – Select shard/server"""
    return struct.pack(">BH", 0xA0, index)

def build_char_select(slot: int, char_name: str, client_ip: int = 0) -> bytes:
    """0x5D – Select character"""
    pkt = bytearray(73)
    pkt[0] = 0x5D
    struct.pack_into(">I", pkt, 1, 0xEDEDEDED)  # magic
    name = char_name.encode("ascii")[:30]
    pkt[5:5+len(name)] = name
    struct.pack_into(">H", pkt, 65, slot)
    struct.pack_into(">I", pkt, 69, client_ip)
    return bytes(pkt)

def build_walk_request(direction: int, sequence: int, fast_walk_key: int = 0) -> bytes:
    """0x02 – Walk request"""
    return struct.pack(">BBBI", 0x02, direction & 0x07, sequence, fast_walk_key)

def build_double_click(serial: int) -> bytes:
    """0x06 – Double click object/mobile"""
    return struct.pack(">BI", 0x06, serial)

def build_single_click(serial: int) -> bytes:
    """0x09 – Single click (look)"""
    return struct.pack(">BI", 0x09, serial)

def build_attack_request(serial: int) -> bytes:
    """0x05 – Attack mobile"""
    return struct.pack(">BI", 0x05, serial)

def build_wear_item(item_serial: int, layer: int, mobile_serial: int) -> bytes:
    """0x13 – Equip item to layer"""
    return struct.pack(">BIBI", 0x13, item_serial, layer, mobile_serial)

def build_pickup_item(serial: int, amount: int = 1) -> bytes:
    """0x07 – Pick up item"""
    return struct.pack(">BIH", 0x07, serial, amount)

def build_drop_item(serial: int, x: int, y: int, z: int, container: int = 0xFFFFFFFF) -> bytes:
    """0x08 – Drop item (into container or world)"""
    return struct.pack(">BIhhhI", 0x08, serial, x, y, z, container)

def build_target_response(target_id: int, target_type: int, serial: int,
                          x: int, y: int, z: int, graphic: int) -> bytes:
    """0x6C – Target cursor response"""
    return struct.pack(">BBIBIhhhH",
                       0x6C, target_type, target_id, 0,
                       serial, x, y, z, graphic)

def build_cast_spell_macro(spell_id: int) -> bytes:
    """0x12 – Cast spell via macro subcommand 0x56"""
    spell_str = str(spell_id).encode("ascii")
    length = 1 + 2 + 2 + len(spell_str) + 1
    pkt = bytearray(length)
    pkt[0] = 0x12
    struct.pack_into(">H", pkt, 1, length)
    pkt[3] = 0x56  # cast spell subcommand
    pkt[4] = 0x20  # space separator
    pkt[5:5+len(spell_str)] = spell_str
    return bytes(pkt)

def build_speech(text: str, msg_type: int = 0x01, color: int = 0x0026,
                 font: int = 3) -> bytes:
    """0x03 – Say / emote / yell"""
    encoded = text.encode("ascii")[:240]
    length = 1 + 2 + 1 + 2 + 2 + 4 + len(encoded) + 1
    pkt = bytearray(length)
    pkt[0] = 0x03
    struct.pack_into(">H", pkt, 1, length)
    pkt[3] = msg_type
    struct.pack_into(">H", pkt, 4, color)
    struct.pack_into(">H", pkt, 6, font)
    pkt[8:8+4] = b"enu\x00"  # language
    pkt[12:12+len(encoded)] = encoded
    return bytes(pkt)

def build_ping(seq: int) -> bytes:
    return struct.pack(">BB", 0x73, seq & 0xFF)

def build_resync() -> bytes:
    return struct.pack(">BH", 0x22, 3)
