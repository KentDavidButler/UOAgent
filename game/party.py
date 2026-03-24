"""
Party & Guild System
Tracks party members, handles party invites, party chat, and guild state.

UO party protocol:
  0xBF sub-cmd 0x06 – party invite (from leader)
  0xBF sub-cmd 0x07 – remove member
  0xBF sub-cmd 0x08 – party message (from member)
  0xBF sub-cmd 0x09 – party chat (private between two members)
  0xBF sub-cmd 0x02 – party attributes update (HP bars for members)
  0xBF sub-cmd 0x01 – add member

Guild info arrives via gump (0xB0) — we parse name from context window.
"""

import struct
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

logger = logging.getLogger("uo.party")


# ---------------------------------------------------------------------------
# Party member
# ---------------------------------------------------------------------------

@dataclass
class PartyMember:
    serial:   int
    name:     str = "Unknown"
    hits:     int = 0
    max_hits: int = 0
    mana:     int = 0
    max_mana: int = 0
    stamina:  int = 0
    max_stamina: int = 0
    x: int = 0
    y: int = 0
    map_id: int = 0

    @property
    def hits_pct(self) -> float:
        return round(self.hits / max(self.max_hits, 1) * 100, 1)

    def to_dict(self) -> dict:
        return {
            "serial":   hex(self.serial),
            "name":     self.name,
            "hits_pct": self.hits_pct,
            "pos":      {"x": self.x, "y": self.y, "map": self.map_id},
        }


# ---------------------------------------------------------------------------
# Party
# ---------------------------------------------------------------------------

class Party:
    def __init__(self):
        self.members: Dict[int, PartyMember] = {}
        self.leader_serial: int = 0
        self.pending_invite_from: Optional[int] = None   # inviter serial

    @property
    def has_party(self) -> bool:
        return len(self.members) > 0

    def add_member(self, serial: int, name: str = "Unknown"):
        if serial not in self.members:
            self.members[serial] = PartyMember(serial=serial, name=name)
            logger.info(f"Party: {name} joined")

    def remove_member(self, serial: int):
        m = self.members.pop(serial, None)
        if m:
            logger.info(f"Party: {m.name} left")

    def update_stats(self, serial: int, hits: int, max_hits: int,
                     mana: int = 0, max_mana: int = 0,
                     stamina: int = 0, max_stamina: int = 0):
        m = self.members.get(serial)
        if m:
            m.hits = hits; m.max_hits = max_hits
            m.mana = mana; m.max_mana = max_mana
            m.stamina = stamina; m.max_stamina = max_stamina

    def to_dict(self) -> dict:
        return {
            "has_party": self.has_party,
            "leader":    hex(self.leader_serial) if self.leader_serial else None,
            "members":   [m.to_dict() for m in self.members.values()],
            "pending_invite": hex(self.pending_invite_from) if self.pending_invite_from else None,
        }


# ---------------------------------------------------------------------------
# Guild
# ---------------------------------------------------------------------------

@dataclass
class GuildInfo:
    name:    str = ""
    abbrev:  str = ""
    serial:  int = 0
    rank:    str = ""
    members: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name":   self.name,
            "abbrev": self.abbrev,
            "rank":   self.rank,
        }


# ---------------------------------------------------------------------------
# Packet builders
# ---------------------------------------------------------------------------

def build_party_accept(leader_serial: int) -> bytes:
    """Accept a party invite."""
    pkt = bytearray(11)
    pkt[0] = 0xBF
    struct.pack_into(">H", pkt, 1, 11)
    struct.pack_into(">H", pkt, 3, 0x0006)
    struct.pack_into(">I", pkt, 5, leader_serial)
    return bytes(pkt)


def build_party_decline(leader_serial: int) -> bytes:
    """Decline a party invite."""
    pkt = bytearray(11)
    pkt[0] = 0xBF
    struct.pack_into(">H", pkt, 1, 11)
    struct.pack_into(">H", pkt, 3, 0x0008)   # decline = 0x08 with 0-serial
    struct.pack_into(">I", pkt, 5, 0)
    return bytes(pkt)


def build_party_message(text: str, target_serial: int = 0) -> bytes:
    """
    Send a message to the party or a specific party member.
    target_serial=0 → party-wide message.
    """
    encoded = text.encode("utf-16-be")
    is_private = target_serial != 0
    sub = 0x03 if is_private else 0x04
    base = 7 + (4 if is_private else 0)
    length = base + len(encoded) + 2
    pkt = bytearray(length)
    pkt[0] = 0xBF
    struct.pack_into(">H", pkt, 1, length)
    struct.pack_into(">H", pkt, 3, sub)
    offset = 5
    if is_private:
        struct.pack_into(">I", pkt, offset, target_serial)
        offset += 4
    pkt[offset:offset + len(encoded)] = encoded
    return bytes(pkt)


def build_add_party_member(target_serial: int) -> bytes:
    """Invite someone to party."""
    pkt = bytearray(11)
    pkt[0] = 0xBF
    struct.pack_into(">H", pkt, 1, 11)
    struct.pack_into(">H", pkt, 3, 0x0001)
    struct.pack_into(">I", pkt, 5, target_serial)
    return bytes(pkt)


def build_remove_party_member(target_serial: int) -> bytes:
    """Remove / kick party member."""
    pkt = bytearray(11)
    pkt[0] = 0xBF
    struct.pack_into(">H", pkt, 1, 11)
    struct.pack_into(">H", pkt, 3, 0x0002)
    struct.pack_into(">I", pkt, 5, target_serial)
    return bytes(pkt)


# ---------------------------------------------------------------------------
# Packet parser hooks
# ---------------------------------------------------------------------------

def parse_party_packet(data: bytes, party: Party) -> Optional[str]:
    """
    Parse 0xBF party sub-commands. Returns an event description or None.
    """
    if len(data) < 5:
        return None
    sub = struct.unpack_from(">H", data, 3)[0]

    if sub == 0x0001:   # add member
        count = data[5]
        offset = 6
        leader = struct.unpack_from(">I", data, offset)[0]; offset += 4
        party.leader_serial = leader
        for _ in range(count):
            if offset + 4 > len(data):
                break
            serial = struct.unpack_from(">I", data, offset)[0]; offset += 4
            party.add_member(serial)
        return f"Party updated: {count} members"

    elif sub == 0x0002:  # remove member
        if len(data) >= 9:
            serial = struct.unpack_from(">I", data, 5)[0]
            party.remove_member(serial)
            return f"Member {hex(serial)} removed from party"

    elif sub == 0x0006:  # invite received
        if len(data) >= 9:
            inviter = struct.unpack_from(">I", data, 5)[0]
            party.pending_invite_from = inviter
            return f"Party invite from {hex(inviter)}"

    elif sub in (0x0003, 0x0004):  # party message
        try:
            raw = data[5:]
            text = raw.decode("utf-16-be", errors="replace").rstrip("\x00")
            return f"Party: {text}"
        except Exception:
            pass

    elif sub == 0x0007:   # party stats update
        offset = 5
        while offset + 10 <= len(data):
            serial   = struct.unpack_from(">I", data, offset)[0]; offset += 4
            hits     = struct.unpack_from(">H", data, offset)[0]; offset += 2
            max_hits = struct.unpack_from(">H", data, offset)[0]; offset += 2
            mana     = struct.unpack_from(">H", data, offset)[0]; offset += 2
            max_mana = struct.unpack_from(">H", data, offset)[0]; offset += 2
            stam     = struct.unpack_from(">H", data, offset)[0]; offset += 2
            max_stam = struct.unpack_from(">H", data, offset)[0]; offset += 2
            party.update_stats(serial, hits, max_hits, mana, max_mana, stam, max_stam)
        return None

    return None
