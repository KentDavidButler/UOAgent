"""
Gump Parser & Responder
Gumps are UO's dialog/UI system — vendor windows, resurrection menus,
context menus, quest dialogs, bank boxes, skill menus, etc.

This module:
  1. Parses incoming gump packets (0xB0 generic gump, 0x7C simple gump)
  2. Maintains a stack of open gumps with their layouts and options
  3. Lets the AI agent or operator respond to gumps by button/index
  4. Handles known gump patterns (resurrection, skill lock, vendor)

UO gump layout string format (brief):
  { resizepic x y id w h }  – background panel
  { button x y up_id down_id type page_id button_id }
  { text x y color text_id }
  { htmlgump x y w h text_id has_bg has_scroll }
  { checkbox x y on_id off_id status switch_id }
  { radio x y on_id off_id status group_id }
  Strings are sent separately in the strings section.
"""

import struct
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("uo.gump")


# ---------------------------------------------------------------------------
# Gump element types
# ---------------------------------------------------------------------------

@dataclass
class GumpButton:
    x: int; y: int
    up_id: int; down_id: int
    type_: int; page: int; button_id: int
    label: str = ""


@dataclass
class GumpText:
    x: int; y: int
    color: int; text_id: int
    text: str = ""


@dataclass
class GumpCheckbox:
    x: int; y: int
    checked: bool; switch_id: int
    label: str = ""


@dataclass
class GumpRadio:
    x: int; y: int
    selected: bool; group_id: int
    label: str = ""


@dataclass
class GumpHtml:
    x: int; y: int; w: int; h: int
    text: str = ""


# ---------------------------------------------------------------------------
# Parsed gump
# ---------------------------------------------------------------------------

@dataclass
class Gump:
    serial:     int                               # gump owner serial
    gump_id:    int                               # gump type ID
    x: int = 0; y: int = 0
    buttons:    List[GumpButton]   = field(default_factory=list)
    texts:      List[GumpText]     = field(default_factory=list)
    checkboxes: List[GumpCheckbox] = field(default_factory=list)
    radios:     List[GumpRadio]    = field(default_factory=list)
    htmls:      List[GumpHtml]     = field(default_factory=list)
    strings:    List[str]          = field(default_factory=list)
    raw_layout: str = ""

    def get_string(self, idx: int) -> str:
        if 0 <= idx < len(self.strings):
            return self.strings[idx]
        return ""

    def button(self, button_id: int) -> Optional[GumpButton]:
        for b in self.buttons:
            if b.button_id == button_id:
                return b
        return None

    def find_button_by_label(self, label: str) -> Optional[GumpButton]:
        ll = label.lower()
        for b in self.buttons:
            if ll in b.label.lower():
                return b
        return None

    def all_text(self) -> str:
        parts = []
        for t in self.texts:
            s = self.get_string(t.text_id)
            if s: parts.append(s)
        for h in self.htmls:
            if h.text: parts.append(h.text)
        return " | ".join(parts)

    def to_dict(self) -> dict:
        return {
            "serial":   hex(self.serial),
            "gump_id":  hex(self.gump_id),
            "text":     self.all_text()[:300],
            "buttons":  [{"id": b.button_id, "label": b.label}
                         for b in self.buttons if b.label],
            "checkboxes": [{"id": c.switch_id, "label": c.label,
                            "checked": c.checked} for c in self.checkboxes],
        }

    def summary(self) -> str:
        return (f"Gump[{hex(self.gump_id)}] serial={hex(self.serial)} "
                f"buttons={len(self.buttons)} text={self.all_text()[:80]!r}")


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def _tokenize_layout(layout: str) -> List[List[str]]:
    """Split the layout string into command lists."""
    tokens = []
    i = 0
    while i < len(layout):
        if layout[i] == '{':
            end = layout.find('}', i)
            if end == -1:
                break
            inner = layout[i+1:end].strip()
            tokens.append(inner.split())
            i = end + 1
        else:
            i += 1
    return tokens


def parse_gump_packet(data: bytes) -> Optional[Gump]:
    """Parse 0xB0 generic gump packet."""
    if len(data) < 21:
        return None
    try:
        serial  = struct.unpack_from(">I", data, 1)[0]
        gump_id = struct.unpack_from(">I", data, 5)[0]
        x       = struct.unpack_from(">I", data, 9)[0]
        y       = struct.unpack_from(">I", data, 13)[0]

        layout_len = struct.unpack_from(">H", data, 17)[0]
        layout = data[19:19 + layout_len].decode("ascii", errors="replace")
        offset = 19 + layout_len

        str_count = struct.unpack_from(">H", data, offset)[0]; offset += 2
        strings = []
        for _ in range(str_count):
            slen = struct.unpack_from(">H", data, offset)[0] * 2; offset += 2
            s = data[offset:offset+slen].decode("utf-16-be", errors="replace")
            strings.append(s); offset += slen

        gump = Gump(serial=serial, gump_id=gump_id, x=x, y=y,
                    strings=strings, raw_layout=layout)
        _apply_layout(gump, layout)
        return gump
    except Exception as e:
        logger.warning(f"Gump parse error: {e}")
        return None


def _apply_layout(gump: Gump, layout: str):
    tokens = _tokenize_layout(layout)
    for cmd in tokens:
        if not cmd:
            continue
        kind = cmd[0].lower()
        try:
            if kind == "button":
                # button x y up_id down_id type page button_id
                b = GumpButton(
                    x=int(cmd[1]), y=int(cmd[2]),
                    up_id=int(cmd[3]), down_id=int(cmd[4]),
                    type_=int(cmd[5]), page=int(cmd[6]),
                    button_id=int(cmd[7])
                )
                gump.buttons.append(b)

            elif kind == "text":
                # text x y color text_id
                t = GumpText(x=int(cmd[1]), y=int(cmd[2]),
                             color=int(cmd[3]), text_id=int(cmd[4]))
                t.text = gump.get_string(t.text_id)
                gump.texts.append(t)

            elif kind == "htmlgump":
                # htmlgump x y w h text_id has_bg has_scroll
                text = gump.get_string(int(cmd[5])) if len(cmd) > 5 else ""
                gump.htmls.append(GumpHtml(
                    x=int(cmd[1]), y=int(cmd[2]),
                    w=int(cmd[3]), h=int(cmd[4]),
                    text=text
                ))

            elif kind == "checkbox":
                # checkbox x y on_id off_id status switch_id
                gump.checkboxes.append(GumpCheckbox(
                    x=int(cmd[1]), y=int(cmd[2]),
                    checked=int(cmd[5]) != 0,
                    switch_id=int(cmd[6])
                ))

            elif kind == "radio":
                # radio x y on_id off_id status group_id
                gump.radios.append(GumpRadio(
                    x=int(cmd[1]), y=int(cmd[2]),
                    selected=int(cmd[5]) != 0,
                    group_id=int(cmd[6])
                ))

            elif kind == "croppedtext":
                # croppedtext x y w h color text_id
                t = GumpText(x=int(cmd[1]), y=int(cmd[2]),
                             color=int(cmd[5]) if len(cmd) > 5 else 0,
                             text_id=int(cmd[6]) if len(cmd) > 6 else 0)
                t.text = gump.get_string(t.text_id)
                gump.texts.append(t)

        except (IndexError, ValueError):
            pass  # malformed command — skip

    # Associate text labels with preceding buttons (heuristic)
    _label_buttons(gump)


def _label_buttons(gump: Gump):
    """Heuristically match button positions to nearby text labels."""
    for button in gump.buttons:
        best_text = ""
        best_dist = 999
        for text in gump.texts:
            if not text.text:
                continue
            dy = abs(text.y - button.y)
            dx = abs(text.x - button.x)
            if dy < 20 and dx < 200:
                dist = dy * 2 + dx
                if dist < best_dist:
                    best_dist = dist
                    best_text = text.text
        if best_text:
            button.label = best_text


# ---------------------------------------------------------------------------
# Gump response builder
# ---------------------------------------------------------------------------

def build_gump_response(serial: int, gump_id: int,
                         button_id: int,
                         switches: Optional[List[int]] = None,
                         text_entries: Optional[List[Tuple[int, str]]] = None
                         ) -> bytes:
    """
    0xB1 – Generic gump response.
    switches:     list of active checkbox/radio switch IDs
    text_entries: list of (entry_id, text) tuples for text input fields
    """
    switches     = switches or []
    text_entries = text_entries or []

    # Calculate encoded text entries
    text_bytes = []
    for entry_id, text in text_entries:
        encoded = text.encode("utf-16-be")
        text_bytes.append(struct.pack(">HH", entry_id, len(text)) + encoded)

    total_text_len = sum(len(b) for b in text_bytes)
    length = (1 + 2 + 4 + 4 + 4 +        # header + serial + gump_id + button
              4 + len(switches)*4 +        # switch count + switches
              4 + total_text_len)          # text count + text data

    pkt = bytearray(length)
    pkt[0] = 0xB1
    struct.pack_into(">H", pkt, 1, length)
    struct.pack_into(">I", pkt, 3, serial)
    struct.pack_into(">I", pkt, 7, gump_id)
    struct.pack_into(">I", pkt, 11, button_id)
    struct.pack_into(">I", pkt, 15, len(switches))
    offset = 19
    for sw in switches:
        struct.pack_into(">I", pkt, offset, sw); offset += 4
    struct.pack_into(">I", pkt, offset, len(text_entries)); offset += 4
    for tb in text_bytes:
        pkt[offset:offset+len(tb)] = tb; offset += len(tb)
    return bytes(pkt)


def build_close_gump(serial: int, gump_id: int) -> bytes:
    """Close a gump without pressing any button (button_id=0)."""
    return build_gump_response(serial, gump_id, button_id=0)


# ---------------------------------------------------------------------------
# Known gump IDs and auto-responders
# ---------------------------------------------------------------------------

KNOWN_GUMPS = {
    0x0000: "Generic",
    0x000A: "Paperdoll",
    0x0019: "Status",
    0x0030: "Character Creation",
    0x0046: "Resurrection",
    0x005A: "Guild",
    0x0060: "Skill Selection",
    0x0086: "Context Menu",
    0x0198: "Vendor Buy",
    0x0208: "Vendor Sell",
}


class GumpManager:
    """
    Tracks open gumps and provides context-aware auto-response suggestions.
    """

    def __init__(self):
        self._open: Dict[int, Gump] = {}   # gump_id → Gump
        self.last: Optional[Gump] = None

    def on_gump_open(self, gump: Gump):
        self._open[gump.gump_id] = gump
        self.last = gump
        logger.info(f"Gump opened: {gump.summary()}")

    def on_gump_close(self, gump_id: int):
        self._open.pop(gump_id, None)

    def close_all(self):
        self._open.clear()

    def is_open(self, gump_id: int) -> bool:
        return gump_id in self._open

    @property
    def open_gumps(self) -> List[Gump]:
        return list(self._open.values())

    def to_context_list(self) -> List[dict]:
        return [g.to_dict() for g in self._open.values()]

    # ------------------------------------------------------------------
    # Auto-response suggestions
    # ------------------------------------------------------------------

    def suggest_response(self, gump: Gump,
                          player_is_dead: bool = False) -> Optional[dict]:
        """
        Return a suggested action dict for well-known gump types,
        or None if manual/AI handling is needed.
        """
        gid = gump.gump_id

        # Resurrection gump (ID varies per shard but usually has "Resurrect")
        if player_is_dead:
            b = gump.find_button_by_label("Resurrect")
            if b:
                return {
                    "action": "gump_response",
                    "serial": gump.serial,
                    "gump_id": gid,
                    "button_id": b.button_id,
                }

        # Context menu — look for obvious choices
        text = gump.all_text().lower()
        if "vendor" in text or "buy" in text or "sell" in text:
            b = gump.find_button_by_label("Buy")
            if b:
                return {
                    "action": "gump_response",
                    "serial": gump.serial,
                    "gump_id": gid,
                    "button_id": b.button_id,
                }

        return None   # let AI handle it

    def for_agent_context(self) -> Optional[dict]:
        """Summarise open gumps for the AI agent."""
        if not self._open:
            return None
        return {
            "open_gumps": self.to_context_list(),
            "count": len(self._open),
        }
