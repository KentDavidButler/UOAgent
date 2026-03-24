"""
Vendor Interaction System
Handles buying from and selling to NPC vendors.

UO vendor protocol:
  1. Double-click the vendor NPC → server opens buy/sell gumps
  2. Server sends 0x74 (vendor buy list) or 0x9E (vendor sell list)
  3. Client responds with 0x3B (buy) or 0x9F (sell) with item list

This module:
  - Parses vendor buy/sell lists from server packets
  - Provides high-level buy_item() / sell_item() methods
  - Lets the AI agent browse what a vendor sells and make purchase decisions
  - Tracks vendor state so the agent knows what's available
"""

import struct
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("uo.vendor")


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class VendorItem:
    """An item listed in a vendor's buy gump."""
    serial:    int
    graphic:   int
    color:     int
    amount:    int
    price:     int
    name:      str = ""

    def to_dict(self) -> dict:
        return {
            "serial":  hex(self.serial),
            "graphic": hex(self.graphic),
            "name":    self.name or f"item_{hex(self.graphic)}",
            "amount":  self.amount,
            "price":   self.price,
        }


@dataclass
class SellItem:
    """An item we can sell to a vendor."""
    serial:    int
    graphic:   int
    color:     int
    amount:    int
    price:     int           # what vendor will pay per unit
    name:      str = ""

    def to_dict(self) -> dict:
        return {
            "serial": hex(self.serial),
            "name":   self.name or f"item_{hex(self.graphic)}",
            "amount": self.amount,
            "price":  self.price,
        }


@dataclass
class VendorSession:
    """Active vendor interaction state."""
    vendor_serial: int
    vendor_name:   str = "Vendor"
    buy_list:      List[VendorItem] = field(default_factory=list)
    sell_list:     List[SellItem]   = field(default_factory=list)
    container_serial: int = 0

    def can_afford(self, item: VendorItem, gold: int) -> bool:
        return gold >= item.price * item.amount

    def total_cost(self, purchases: List[Tuple[VendorItem, int]]) -> int:
        return sum(item.price * qty for item, qty in purchases)

    def find_by_name(self, name: str) -> Optional[VendorItem]:
        nl = name.lower()
        for item in self.buy_list:
            if nl in item.name.lower():
                return item
        return None

    def to_dict(self) -> dict:
        return {
            "vendor":   self.vendor_name,
            "serial":   hex(self.vendor_serial),
            "buy_list": [i.to_dict() for i in self.buy_list[:30]],
            "sell_list": [i.to_dict() for i in self.sell_list[:20]],
        }


# ---------------------------------------------------------------------------
# Packet parsers
# ---------------------------------------------------------------------------

def parse_buy_list(data: bytes) -> Tuple[int, List[VendorItem]]:
    """
    Parse 0x74 – vendor buy list.
    Returns (vendor_serial, [VendorItem, ...])
    """
    vendor_serial = struct.unpack_from(">I", data, 1)[0]
    item_count = data[5]
    items = []
    offset = 6
    for _ in range(item_count):
        if offset + 7 > len(data):
            break
        price    = struct.unpack_from(">I", data, offset)[0]; offset += 4
        name_len = struct.unpack_from(">H", data, offset)[0]; offset += 2
        name = data[offset:offset + name_len].decode("ascii", errors="replace")
        offset += name_len
        items.append(VendorItem(
            serial=0, graphic=0, color=0, amount=1,
            price=price, name=name
        ))
    return vendor_serial, items


def parse_buy_container(data: bytes, session: VendorSession):
    """
    0x3C container contents packet received for vendor's buy container.
    Fills in serial/graphic/color/amount for the buy list items.
    """
    count = struct.unpack_from(">H", data, 3)[0]
    offset = 5
    for i in range(count):
        if offset + 19 > len(data) or i >= len(session.buy_list):
            break
        item_serial  = struct.unpack_from(">I", data, offset)[0]; offset += 4
        item_graphic = struct.unpack_from(">H", data, offset)[0]; offset += 2
        offset += 1   # unknown
        amount       = struct.unpack_from(">H", data, offset)[0]; offset += 2
        offset += 4   # x, y
        container    = struct.unpack_from(">I", data, offset)[0]; offset += 4
        color        = struct.unpack_from(">H", data, offset)[0]; offset += 2

        session.container_serial = container
        if i < len(session.buy_list):
            v = session.buy_list[i]
            v.serial  = item_serial
            v.graphic = item_graphic
            v.color   = color
            v.amount  = amount


def parse_sell_list(data: bytes) -> Tuple[int, List[SellItem]]:
    """
    Parse 0x9E – vendor sell list.
    Returns (vendor_serial, [SellItem, ...])
    """
    vendor_serial = struct.unpack_from(">I", data, 1)[0]
    count = struct.unpack_from(">H", data, 5)[0]
    items = []
    offset = 7
    for _ in range(count):
        if offset + 14 > len(data):
            break
        item_serial  = struct.unpack_from(">I", data, offset)[0]; offset += 4
        item_graphic = struct.unpack_from(">H", data, offset)[0]; offset += 2
        color        = struct.unpack_from(">H", data, offset)[0]; offset += 2
        amount       = struct.unpack_from(">H", data, offset)[0]; offset += 2
        price        = struct.unpack_from(">H", data, offset)[0]; offset += 2
        name_len     = struct.unpack_from(">H", data, offset)[0]; offset += 2
        name = data[offset:offset + name_len].decode("ascii", errors="replace")
        offset += name_len
        items.append(SellItem(
            serial=item_serial, graphic=item_graphic, color=color,
            amount=amount, price=price, name=name,
        ))
    return vendor_serial, items


# ---------------------------------------------------------------------------
# Packet builders
# ---------------------------------------------------------------------------

def build_buy_request(vendor_serial: int,
                      purchases: List[Tuple[int, int, int]]) -> bytes:
    """
    0x3B – Buy items from vendor.
    purchases: list of (item_serial, amount, price) tuples
    """
    count = len(purchases)
    length = 1 + 2 + 4 + 1 + count * 7 + 1
    pkt = bytearray(length)
    pkt[0] = 0x3B
    struct.pack_into(">H", pkt, 1, length)
    struct.pack_into(">I", pkt, 3, vendor_serial)
    pkt[7] = 0x02   # buy flag
    offset = 8
    for serial, amount, price in purchases:
        pkt[offset] = 0x1A
        struct.pack_into(">I", pkt, offset + 1, serial)
        struct.pack_into(">H", pkt, offset + 5, amount)
        offset += 7
    return bytes(pkt)


def build_sell_request(vendor_serial: int,
                       sales: List[Tuple[int, int]]) -> bytes:
    """
    0x9F – Sell items to vendor.
    sales: list of (item_serial, amount) tuples
    """
    count = len(sales)
    length = 1 + 2 + 4 + 2 + count * 6
    pkt = bytearray(length)
    pkt[0] = 0x9F
    struct.pack_into(">H", pkt, 1, length)
    struct.pack_into(">I", pkt, 3, vendor_serial)
    struct.pack_into(">H", pkt, 7, count)
    offset = 9
    for serial, amount in sales:
        struct.pack_into(">I", pkt, offset, serial)
        struct.pack_into(">H", pkt, offset + 4, amount)
        offset += 6
    return bytes(pkt)


# ---------------------------------------------------------------------------
# High-level vendor manager
# ---------------------------------------------------------------------------

class VendorManager:
    """
    Tracks active vendor sessions and provides buy/sell helpers.
    Hooked into the packet parser via callbacks.
    """

    def __init__(self):
        self.active_session: Optional[VendorSession] = None
        self._sessions: Dict[int, VendorSession] = {}

    # ------------------------------------------------------------------
    # Packet hooks (called by parser)
    # ------------------------------------------------------------------

    def on_buy_list(self, data: bytes):
        vendor_serial, items = parse_buy_list(data)
        session = self._sessions.get(vendor_serial)
        if not session:
            session = VendorSession(vendor_serial=vendor_serial)
            self._sessions[vendor_serial] = session
        session.buy_list = items
        self.active_session = session
        logger.info(f"Vendor buy list: {len(items)} items from {hex(vendor_serial)}")

    def on_sell_list(self, data: bytes):
        vendor_serial, items = parse_sell_list(data)
        session = self._sessions.get(vendor_serial)
        if not session:
            session = VendorSession(vendor_serial=vendor_serial)
            self._sessions[vendor_serial] = session
        session.sell_list = items
        self.active_session = session
        logger.info(f"Vendor sell list: {len(items)} items from {hex(vendor_serial)}")

    def on_container_contents(self, data: bytes, container_serial: int):
        """Match container contents to open vendor session."""
        for session in self._sessions.values():
            if (session.container_serial == container_serial or
                    session.container_serial == 0):
                parse_buy_container(data, session)
                return

    def set_vendor_name(self, vendor_serial: int, name: str):
        session = self._sessions.get(vendor_serial)
        if session:
            session.vendor_name = name

    # ------------------------------------------------------------------
    # Build buy/sell packets
    # ------------------------------------------------------------------

    def buy_items(self, purchases: List[Tuple[str, int]],
                  player_gold: int) -> Optional[bytes]:
        """
        Buy items by name.
        purchases: [(item_name, quantity), ...]
        Returns packet bytes or None if session not available.
        """
        if not self.active_session:
            logger.warning("No active vendor session")
            return None

        buy_list = []
        total = 0
        for name, qty in purchases:
            item = self.active_session.find_by_name(name)
            if not item:
                logger.warning(f"Vendor item not found: {name}")
                continue
            if not item.serial:
                logger.warning(f"Item {name} has no serial yet")
                continue
            cost = item.price * qty
            total += cost
            buy_list.append((item.serial, qty, item.price))

        if not buy_list:
            return None

        if total > player_gold:
            logger.warning(f"Cannot afford {total} gp (have {player_gold})")
            return None

        return build_buy_request(self.active_session.vendor_serial, buy_list)

    def sell_all_by_name(self, item_name: str) -> Optional[bytes]:
        """Sell all items matching a name from the sell list."""
        if not self.active_session:
            return None
        items = [(i.serial, i.amount)
                 for i in self.active_session.sell_list
                 if item_name.lower() in i.name.lower()]
        if not items:
            return None
        return build_sell_request(self.active_session.vendor_serial, items)

    def close_session(self):
        self.active_session = None
