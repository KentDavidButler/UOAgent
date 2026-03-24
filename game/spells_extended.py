"""
Extended Spell Books
Packet structures and spell definitions for the AOS+ spell schools:
  - Necromancy    (0x23 spell range, spellbook type 0x2006)
  - Chivalry      (paladin)
  - Bushido       (samurai)
  - Ninjitsu
  - Spellweaving  (arcanist)
  - Mysticism

Each school uses a different spellbook item graphic and a different
cast macro sub-command or packet approach.

Reference: https://uo.com/wiki/ultima-online-wiki/skills/spellbooks/
"""

from typing import Dict, Tuple, Optional


# ---------------------------------------------------------------------------
# Spell school IDs (used in 0xBF sub-cmd 0x1B to identify spellbook type)
# ---------------------------------------------------------------------------
class SpellSchool:
    MAGERY      = 1
    NECROMANCY  = 2
    CHIVALRY    = 3
    BUSHIDO     = 4
    NINJITSU    = 5
    SPELLWEAVING= 6
    MYSTICISM   = 7


# ---------------------------------------------------------------------------
# Necromancy spells (IDs 101–116)
# ---------------------------------------------------------------------------
NECROMANCY_SPELLS: Dict[int, Tuple[str, int]] = {
    101: ("Animate Dead",          1),
    102: ("Blood Oath",            1),
    103: ("Corpse Skin",           1),
    104: ("Curse Weapon",          1),
    105: ("Evil Omen",             1),
    106: ("Horrific Beast",        1),
    107: ("Lich Form",             2),
    108: ("Mind Rot",              1),
    109: ("Pain Spike",            1),
    110: ("Poison Strike",         2),
    111: ("Strangle",              2),
    112: ("Summon Familiar",       1),
    113: ("Vampiric Embrace",      3),
    114: ("Venomous Fangs",        1),
    115: ("Wither",                2),
    116: ("Wraith Form",           2),
    117: ("Exorcism",              3),
}

# ---------------------------------------------------------------------------
# Chivalry spells (IDs 201–210)
# ---------------------------------------------------------------------------
CHIVALRY_SPELLS: Dict[int, Tuple[str, int]] = {
    201: ("Cleanse By Fire",   1),
    202: ("Close Wounds",      1),
    203: ("Consecrate Weapon", 2),
    204: ("Dispel Evil",       2),
    205: ("Divine Fury",       1),
    206: ("Enemy Of One",      2),
    207: ("Holy Light",        2),
    208: ("Noble Sacrifice",   3),
    209: ("Remove Curse",      2),
    210: ("Sacred Journey",    1),
}

# ---------------------------------------------------------------------------
# Bushido spells (IDs 401–406)
# ---------------------------------------------------------------------------
BUSHIDO_SPELLS: Dict[int, Tuple[str, int]] = {
    401: ("Honorable Execution", 1),
    402: ("Confidence",          1),
    403: ("Evasion",             1),
    404: ("Counter Attack",      1),
    405: ("Lightning Strike",    2),
    406: ("Momentum Strike",     2),
}

# ---------------------------------------------------------------------------
# Ninjitsu spells (IDs 501–508)
# ---------------------------------------------------------------------------
NINJITSU_SPELLS: Dict[int, Tuple[str, int]] = {
    501: ("Animal Form",     1),
    502: ("Backstab",        1),
    503: ("Death Strike",    2),
    504: ("Focus Attack",    1),
    505: ("Ki Attack",       2),
    506: ("Mirror Image",    1),
    507: ("Shadow Jump",     2),
    508: ("Surprise Attack", 1),
}

# ---------------------------------------------------------------------------
# Spellweaving spells (IDs 601–616)
# ---------------------------------------------------------------------------
SPELLWEAVING_SPELLS: Dict[int, Tuple[str, int]] = {
    601: ("Arcane Circle",       1),
    602: ("Gift Of Renewal",     1),
    603: ("Immolating Weapon",   1),
    604: ("Attune Weapon",       1),
    605: ("Thunderstorm",        2),
    606: ("Nature's Fury",       2),
    607: ("Summon Fey",          2),
    608: ("Summon Fiend",        2),
    609: ("Reaper Form",         3),
    610: ("Wildfire",            3),
    611: ("Essence Of Wind",     3),
    612: ("Dryad Allure",        3),
    613: ("Ethereal Voyage",     4),
    614: ("Word Of Death",       4),
    615: ("Gift Of Life",        4),
    616: ("Arcane Empowerment",  4),
}

# ---------------------------------------------------------------------------
# Mysticism spells (IDs 701–716)
# ---------------------------------------------------------------------------
MYSTICISM_SPELLS: Dict[int, Tuple[str, int]] = {
    701: ("Nether Bolt",         1),
    702: ("Healing Stone",       1),
    703: ("Purge Magic",         2),
    704: ("Enchant",             2),
    705: ("Sleep",               2),
    706: ("Eagle Strike",        2),
    707: ("Animated Weapon",     3),
    708: ("Stone Form",          3),
    709: ("Spell Trigger",       3),
    710: ("Mass Sleep",          3),
    711: ("Cleansing Winds",     4),
    712: ("Bombard",             4),
    713: ("Spell Plague",        4),
    714: ("Hail Storm",          4),
    715: ("Nether Cyclone",      5),
    716: ("Rising Colossus",     5),
}

# ---------------------------------------------------------------------------
# Combined lookup
# ---------------------------------------------------------------------------
ALL_EXTENDED_SPELLS: Dict[int, Tuple[str, int]] = {
    **NECROMANCY_SPELLS,
    **CHIVALRY_SPELLS,
    **BUSHIDO_SPELLS,
    **NINJITSU_SPELLS,
    **SPELLWEAVING_SPELLS,
    **MYSTICISM_SPELLS,
}

ALL_SPELL_NAME_TO_ID: Dict[str, int] = {
    name.lower(): sid for sid, (name, _) in ALL_EXTENDED_SPELLS.items()
}

# Also include Magery
from client.packets import SPELLS as MAGERY_SPELLS, SPELL_NAME_TO_ID as MAGERY_NAME_TO_ID
ALL_SPELL_NAME_TO_ID.update(MAGERY_NAME_TO_ID)

SCHOOL_FOR_ID = {}
for sid in MAGERY_SPELLS:      SCHOOL_FOR_ID[sid] = SpellSchool.MAGERY
for sid in NECROMANCY_SPELLS:  SCHOOL_FOR_ID[sid] = SpellSchool.NECROMANCY
for sid in CHIVALRY_SPELLS:    SCHOOL_FOR_ID[sid] = SpellSchool.CHIVALRY
for sid in BUSHIDO_SPELLS:     SCHOOL_FOR_ID[sid] = SpellSchool.BUSHIDO
for sid in NINJITSU_SPELLS:    SCHOOL_FOR_ID[sid] = SpellSchool.NINJITSU
for sid in SPELLWEAVING_SPELLS:SCHOOL_FOR_ID[sid] = SpellSchool.SPELLWEAVING
for sid in MYSTICISM_SPELLS:   SCHOOL_FOR_ID[sid] = SpellSchool.MYSTICISM


# ---------------------------------------------------------------------------
# Packet builders for non-Magery schools
# ---------------------------------------------------------------------------
import struct

def build_necro_spell(spell_id: int) -> bytes:
    """Necromancy: 0xF3 UseSpell packet used by some shards; fallback 0x12."""
    # Many shards use the same 0x12 macro system with offset IDs
    sid = spell_id - 100
    spell_str = str(sid).encode("ascii")
    length = 1 + 2 + 2 + len(spell_str) + 1
    pkt = bytearray(length)
    pkt[0] = 0x12
    struct.pack_into(">H", pkt, 1, length)
    pkt[3] = 0x58  # necro cast subcommand
    pkt[4] = 0x20
    pkt[5:5+len(spell_str)] = spell_str
    return bytes(pkt)

def build_chivalry_spell(spell_id: int) -> bytes:
    """Chivalry: 0x12 with subcommand 0x5A."""
    sid = spell_id - 200
    spell_str = str(sid).encode("ascii")
    length = 1 + 2 + 2 + len(spell_str) + 1
    pkt = bytearray(length)
    pkt[0] = 0x12
    struct.pack_into(">H", pkt, 1, length)
    pkt[3] = 0x5A
    pkt[4] = 0x20
    pkt[5:5+len(spell_str)] = spell_str
    return bytes(pkt)

def build_generic_extended_spell(spell_id: int, subcommand: int) -> bytes:
    """Generic 0x12 macro spell packet."""
    spell_str = str(spell_id).encode("ascii")
    length = 1 + 2 + 2 + len(spell_str) + 1
    pkt = bytearray(length)
    pkt[0] = 0x12
    struct.pack_into(">H", pkt, 1, length)
    pkt[3] = subcommand
    pkt[4] = 0x20
    pkt[5:5+len(spell_str)] = spell_str
    return bytes(pkt)

SCHOOL_SUBCOMMAND = {
    SpellSchool.MAGERY:       0x56,
    SpellSchool.NECROMANCY:   0x58,
    SpellSchool.CHIVALRY:     0x5A,
    SpellSchool.BUSHIDO:      0x5C,
    SpellSchool.NINJITSU:     0x5C,
    SpellSchool.SPELLWEAVING: 0x5E,
    SpellSchool.MYSTICISM:    0x5E,
}

def build_spell_packet(spell_id: int) -> bytes:
    """Universal spell packet builder for any school."""
    school = SCHOOL_FOR_ID.get(spell_id, SpellSchool.MAGERY)
    sub = SCHOOL_SUBCOMMAND.get(school, 0x56)
    # Normalise ID to per-school offset
    if school == SpellSchool.NECROMANCY:
        local_id = spell_id - 100
    elif school == SpellSchool.CHIVALRY:
        local_id = spell_id - 200
    elif school == SpellSchool.BUSHIDO:
        local_id = spell_id - 400
    elif school == SpellSchool.NINJITSU:
        local_id = spell_id - 500
    elif school == SpellSchool.SPELLWEAVING:
        local_id = spell_id - 600
    elif school == SpellSchool.MYSTICISM:
        local_id = spell_id - 700
    else:
        local_id = spell_id

    spell_str = str(local_id).encode("ascii")
    length = 1 + 2 + 2 + len(spell_str) + 1
    pkt = bytearray(length)
    pkt[0] = 0x12
    struct.pack_into(">H", pkt, 1, length)
    pkt[3] = sub
    pkt[4] = 0x20
    pkt[5:5+len(spell_str)] = spell_str
    return bytes(pkt)


# ---------------------------------------------------------------------------
# Spellbook data class extension
# ---------------------------------------------------------------------------

from game.state import Spellbook as BaseSpellbook

class ExtendedSpellbook(BaseSpellbook):
    """
    Extends the base Spellbook to support multi-school spellbooks.
    school: one of SpellSchool.*
    """

    def __init__(self, serial: int, school: int = SpellSchool.MAGERY):
        super().__init__(serial=serial)
        self.school = school

    def spell_name(self, spell_id: int) -> str:
        all_spells = {**MAGERY_SPELLS, **{k: (v[0], v[0], 0) for k, v in ALL_EXTENDED_SPELLS.items()}}
        entry = all_spells.get(spell_id)
        return entry[0] if entry else f"Spell {spell_id}"

    def known_spells_info(self):
        result = []
        for sid in sorted(self.spells):
            if sid in MAGERY_SPELLS:
                name, _, circle = MAGERY_SPELLS[sid]
                result.append({"id": sid, "name": name, "circle": circle, "school": "Magery"})
            elif sid in ALL_EXTENDED_SPELLS:
                name, circle = ALL_EXTENDED_SPELLS[sid]
                school_name = {
                    SpellSchool.NECROMANCY:   "Necromancy",
                    SpellSchool.CHIVALRY:     "Chivalry",
                    SpellSchool.BUSHIDO:      "Bushido",
                    SpellSchool.NINJITSU:     "Ninjitsu",
                    SpellSchool.SPELLWEAVING: "Spellweaving",
                    SpellSchool.MYSTICISM:    "Mysticism",
                }.get(SCHOOL_FOR_ID.get(sid, 0), "Unknown")
                result.append({"id": sid, "name": name, "circle": circle, "school": school_name})
        return result
