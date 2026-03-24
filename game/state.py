"""
Game State Models
All mutable state tracked by the UO headless client.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from client.packets import (
    LAYER_NAMES, NOTORIETY_LABELS, SPELLS, notoriety_alignment
)

# Forward declarations (resolved at runtime to avoid circular imports)
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from game.journal import Journal
    from game.party import Party
    from game.vendor import VendorManager

# ---------------------------------------------------------------------------
# Mobile (player or NPC)
# ---------------------------------------------------------------------------
@dataclass
class Mobile:
    serial: int
    name: str = "Unknown"
    graphic: int = 0
    x: int = 0
    y: int = 0
    z: int = 0
    direction: int = 0
    hits: int = 0
    max_hits: int = 0
    notoriety: int = 3        # default: animal / grey
    is_running: bool = False
    is_dead: bool = False
    flags: int = 0
    is_poisoned: bool = False
    is_female: bool = False
    war_mode: bool = False

    # combat tracking
    is_attacking_player: bool = False
    last_damage_tick: float = 0.0

    @property
    def alignment(self) -> str:
        return notoriety_alignment(self.notoriety)

    @property
    def notoriety_label(self) -> str:
        return NOTORIETY_LABELS.get(self.notoriety, "unknown")

    @property
    def hits_pct(self) -> float:
        if self.max_hits == 0:
            return 0.0
        return round(self.hits / self.max_hits * 100, 1)

    def distance_to(self, x: int, y: int) -> int:
        return max(abs(self.x - x), abs(self.y - y))

    def to_dict(self) -> dict:
        return {
            "serial":     hex(self.serial),
            "name":       self.name,
            "x": self.x, "y": self.y, "z": self.z,
            "hits_pct":   self.hits_pct,
            "notoriety":  self.notoriety_label,
            "alignment":  self.alignment,
            "is_attacking_player": self.is_attacking_player,
            "is_dead":    self.is_dead,
            "is_poisoned":self.is_poisoned,
            "war_mode":   self.war_mode,
        }


# ---------------------------------------------------------------------------
# Item
# ---------------------------------------------------------------------------
@dataclass
class Item:
    serial: int
    graphic: int = 0
    color: int = 0
    amount: int = 1
    name: str = ""
    x: int = 0
    y: int = 0
    z: int = 0
    layer: int = 0
    container_serial: int = 0

    @property
    def layer_name(self) -> str:
        return LAYER_NAMES.get(self.layer, f"layer_{self.layer}")

    def to_dict(self) -> dict:
        return {
            "serial":  hex(self.serial),
            "graphic": hex(self.graphic),
            "name":    self.name or f"item_{hex(self.graphic)}",
            "amount":  self.amount,
            "layer":   self.layer_name,
        }


# ---------------------------------------------------------------------------
# Corpse
# ---------------------------------------------------------------------------
@dataclass
class Corpse:
    serial: int
    x: int
    y: int
    z: int
    name: str = "a corpse"
    graphic: int = 0x2006
    contents: List[Item] = field(default_factory=list)

    def distance_to(self, x: int, y: int) -> int:
        return max(abs(self.x - x), abs(self.y - y))

    def to_dict(self) -> dict:
        return {
            "serial":   hex(self.serial),
            "name":     self.name,
            "x": self.x, "y": self.y,
            "contents": [i.to_dict() for i in self.contents],
        }


# ---------------------------------------------------------------------------
# Player stats
# ---------------------------------------------------------------------------
@dataclass
class PlayerStats:
    name: str = "Player"
    serial: int = 0
    str_: int = 0
    dex: int = 0
    int_: int = 0
    hits: int = 0
    max_hits: int = 0
    stamina: int = 0
    max_stamina: int = 0
    mana: int = 0
    max_mana: int = 0
    gold: int = 0
    armor: int = 0
    weight: int = 0
    max_weight: int = 0
    followers: int = 0
    max_followers: int = 0
    fire_resist: int = 0
    cold_resist: int = 0
    poison_resist: int = 0
    energy_resist: int = 0
    luck: int = 0
    damage_min: int = 0
    damage_max: int = 0
    tithing: int = 0
    x: int = 0
    y: int = 0
    z: int = 0
    map_id: int = 0
    direction: int = 0
    is_dead: bool = False
    in_war_mode: bool = False
    is_poisoned: bool = False
    notoriety: int = 1

    @property
    def hits_pct(self) -> float:
        return round(self.hits / max(self.max_hits, 1) * 100, 1)

    @property
    def mana_pct(self) -> float:
        return round(self.mana / max(self.max_mana, 1) * 100, 1)

    @property
    def stamina_pct(self) -> float:
        return round(self.stamina / max(self.max_stamina, 1) * 100, 1)

    def to_dict(self) -> dict:
        return {
            "name":     self.name,
            "serial":   hex(self.serial),
            "location": {"x": self.x, "y": self.y, "z": self.z, "map": self.map_id},
            "stats": {
                "str": self.str_, "dex": self.dex, "int": self.int_,
                "hits": self.hits, "max_hits": self.max_hits,
                "hits_pct": self.hits_pct,
                "stamina": self.stamina, "max_stamina": self.max_stamina,
                "mana": self.mana, "max_mana": self.max_mana,
                "mana_pct": self.mana_pct,
                "gold": self.gold, "weight": self.weight,
                "fire_resist": self.fire_resist,
                "cold_resist": self.cold_resist,
                "poison_resist": self.poison_resist,
                "energy_resist": self.energy_resist,
            },
            "status": {
                "is_dead":    self.is_dead,
                "in_war_mode": self.in_war_mode,
                "is_poisoned": self.is_poisoned,
            }
        }


# ---------------------------------------------------------------------------
# Skill
# ---------------------------------------------------------------------------
@dataclass
class Skill:
    id: int
    name: str
    base: float = 0.0
    cap: float = 100.0
    lock: int = 0   # 0=up, 1=down, 2=locked

    def to_dict(self) -> dict:
        return {
            "name":  self.name,
            "value": self.base,
            "cap":   self.cap,
            "lock":  ["up", "down", "locked"][self.lock],
        }


# ---------------------------------------------------------------------------
# Spellbook
# ---------------------------------------------------------------------------
@dataclass
class Spellbook:
    serial: int
    spells: List[int] = field(default_factory=list)   # spell IDs known

    def has_spell(self, spell_id: int) -> bool:
        return spell_id in self.spells

    def known_spells_info(self) -> List[dict]:
        result = []
        for sid in sorted(self.spells):
            if sid in SPELLS:
                name, _, circle = SPELLS[sid]
                result.append({"id": sid, "name": name, "circle": circle})
        return result

    def to_dict(self) -> dict:
        return {
            "serial": hex(self.serial),
            "spells": self.known_spells_info(),
        }


# ---------------------------------------------------------------------------
# Full game state
# ---------------------------------------------------------------------------
class GameState:
    def __init__(self):
        self.player = PlayerStats()
        self.skills: Dict[int, Skill] = {}
        self.equipment: Dict[int, Item] = {}     # layer -> Item
        self.backpack: Dict[int, Item] = {}      # serial -> Item
        self.backpack_serial: int = 0
        self.mobiles: Dict[int, Mobile] = {}     # serial -> Mobile
        self.items: Dict[int, Item] = {}         # world items
        self.corpses: Dict[int, Corpse] = {}     # serial -> Corpse
        self.spellbook: Optional[Spellbook] = None
        self.target_id: Optional[int] = None     # pending target cursor
        self.target_type: Optional[int] = None
        self.war_mode: bool = False
        self.sequence: int = 0
        self.connected: bool = False
        self.logged_in: bool = False
        # Extended systems (set by client after init)
        self.journal: Optional["Journal"] = None
        self.party:   Optional["Party"]   = None
        self.vendor:  Optional["VendorManager"] = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def get_nearby_mobiles(self, radius: int = 12) -> List[Mobile]:
        result = []
        for m in self.mobiles.values():
            if m.serial == self.player.serial:
                continue
            d = m.distance_to(self.player.x, self.player.y)
            if d <= radius:
                result.append((d, m))
        result.sort(key=lambda x: x[0])
        return [m for _, m in result]

    def get_nearby_corpses(self, radius: int = 3) -> List[Corpse]:
        result = []
        for c in self.corpses.values():
            d = c.distance_to(self.player.x, self.player.y)
            if d <= radius:
                result.append((d, c))
        result.sort(key=lambda x: x[0])
        return [c for _, c in result]

    def get_attackers(self) -> List[Mobile]:
        return [m for m in self.mobiles.values() if m.is_attacking_player]

    def equipped_items(self) -> List[Item]:
        return sorted(self.equipment.values(), key=lambda i: i.layer)

    def backpack_items(self) -> List[Item]:
        return sorted(self.backpack.values(), key=lambda i: i.name)

    def next_sequence(self) -> int:
        self.sequence = (self.sequence + 1) % 256
        return self.sequence

    def skill_summary(self) -> List[dict]:
        return sorted([s.to_dict() for s in self.skills.values()],
                      key=lambda x: x["name"])

    def to_context_dict(self) -> dict:
        """Full context payload sent to the AI agent."""
        ctx = {
            "player":    self.player.to_dict(),
            "skills":    self.skill_summary(),
            "equipment": [i.to_dict() for i in self.equipped_items()],
            "backpack":  [i.to_dict() for i in self.backpack_items()],
            "spellbook": self.spellbook.to_dict() if self.spellbook else None,
            "nearby_mobiles": [m.to_dict() for m in self.get_nearby_mobiles()],
            "nearby_corpses": [c.to_dict() for c in self.get_nearby_corpses()],
            "attackers": [m.to_dict() for m in self.get_attackers()],
            "war_mode":  self.war_mode,
        }
        if self.journal:
            ctx["recent_events"] = self.journal.for_agent_context(seconds=45)
        if self.party and self.party.has_party:
            ctx["party"] = self.party.to_dict()
        if self.vendor and self.vendor.active_session:
            ctx["vendor"] = self.vendor.active_session.to_dict()
        return ctx
