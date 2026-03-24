"""
Item Value Database
Provides gold value estimates for UO items so the agent can make
intelligent loot decisions (loot valuables, skip junk).

Sources for values:
  - Standard UO vendor resale prices (weapons, armor, reagents, regs)
  - Rarity-based heuristics (magic items by intensity)
  - User-configurable override table (loaded from JSON)

The loot priority system assigns each item a score 0-10:
  10 = always loot (gold, gems, scrolls, magic items)
   7 = loot if weight allows (weapons, armor)
   3 = low priority (clothing, low-value reagents)
   0 = skip (bones, worthless items)
"""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("uo.items")


# ---------------------------------------------------------------------------
# Item graphic → (name, base_value_gp, weight, loot_priority) table
# ---------------------------------------------------------------------------
# Values are approximate OSI vendor resale prices in gold pieces.
# loot_priority: 0=skip, 3=low, 5=medium, 7=high, 10=always

ITEM_DB: Dict[int, Tuple[str, int, int, int]] = {
    # Gold coins
    0x0EED: ("Gold Coin",       1,   0,  10),

    # Gems
    0x0F0F: ("Star Sapphire",   150, 1,  10),
    0x0F10: ("Emerald",         150, 1,  10),
    0x0F11: ("Sapphire",        150, 1,  10),
    0x0F12: ("Ruby",            150, 1,  10),
    0x0F13: ("Citrine",         150, 1,  10),
    0x0F14: ("Amethyst",        150, 1,  10),
    0x0F15: ("Tourmaline",      150, 1,  10),
    0x0F16: ("Amber",           150, 1,  10),
    0x0F25: ("Diamond",         500, 1,  10),

    # Reagents (standard magery)
    0x0F7A: ("Black Pearl",     5,   1,   7),
    0x0F7B: ("Blood Moss",      5,   1,   7),
    0x0F84: ("Garlic",          3,   1,   5),
    0x0F85: ("Ginseng",         3,   1,   5),
    0x0F86: ("Mandrake Root",   5,   1,   7),
    0x0F87: ("Nightshade",      5,   1,   7),
    0x0F88: ("Spider's Silk",   5,   1,   7),
    0x0F8C: ("Sulfurous Ash",   5,   1,   7),
    # Necromancy regs
    0x0F7E: ("Batwing",         5,   1,   5),
    0x0F7C: ("Daemon Blood",    5,   1,   5),
    0x0F78: ("Pig Iron",        5,   1,   5),
    0x0F75: ("Nox Crystal",     5,   1,   5),
    0x0F72: ("Grave Dust",      5,   1,   5),

    # Scrolls (level 1-8)
    0x1F2D: ("Recall Scroll",   50,  1,  10),
    0x1F4B: ("Gate Travel Scroll", 60, 1, 10),
    0x1F5E: ("Resurrection Scroll", 100, 1, 10),

    # Bandages
    0x0E21: ("Bandage",         5,   1,   7),

    # Weapons
    0x13F8: ("Katana",          30,  6,   7),
    0x13B9: ("Kryss",           28,  4,   7),
    0x13FD: ("Viking Sword",    35,  10,  7),
    0x13B2: ("Broadsword",      40,  10,  7),
    0x143E: ("Halberd",         50,  15,  5),
    0x1402: ("Long Sword",      30,  10,  7),
    0x0F5C: ("Short Sword",     25,  7,   7),
    0x1E90: ("Staff",           10,  8,   3),
    0x26BD: ("Bow",             30,  5,   7),
    0x26C3: ("Crossbow",        40,  8,   7),

    # Armor
    0x1415: ("Plate Chest",     150, 25,  7),
    0x1413: ("Plate Legs",      120, 20,  7),
    0x1412: ("Plate Arms",      100, 15,  7),
    0x1410: ("Plate Gloves",    90,  10,  7),
    0x1408: ("Plate Helm",      80,  10,  7),
    0x13BF: ("Chain Chest",     100, 20,  5),
    0x13BB: ("Chain Legs",      80,  18,  5),
    0x13C6: ("Leather Chest",   50,  10,  5),
    0x13CA: ("Leather Legs",    40,  9,   5),

    # Ingots / ore
    0x1BF2: ("Iron Ingot",      10,  1,   3),
    0x1BEF: ("Dull Copper Ingot", 12, 1,  3),
    0x1BEE: ("Shadow Iron Ingot",18, 1,   5),
    0x1BEC: ("Copper Ingot",    20,  1,   5),
    0x1BEB: ("Bronze Ingot",    25,  1,   5),
    0x1BEA: ("Gold Ingot",      30,  1,   5),
    0x1BE9: ("Agapite Ingot",   40,  1,   7),
    0x1BE8: ("Verite Ingot",    55,  1,   7),
    0x1BE7: ("Valorite Ingot",  80,  1,   7),

    # Potions
    0x0F0B: ("Lesser Heal Potion",   15, 1, 7),
    0x0F0C: ("Heal Potion",          30, 1, 7),
    0x0F0D: ("Greater Heal Potion",  50, 1, 8),
    0x0F06: ("Lesser Cure Potion",   15, 1, 7),
    0x0F07: ("Cure Potion",          30, 1, 7),
    0x0F08: ("Greater Cure Potion",  50, 1, 8),
    0x0F09: ("Agility Potion",       20, 1, 5),
    0x0F0A: ("Greater Agility Potion",35, 1, 6),
    0x0F01: ("Strength Potion",      20, 1, 5),
    0x0F02: ("Greater Strength Potion",35, 1, 6),
    0x0F04: ("Explosion Potion",     60, 1, 8),
    0x0F05: ("Greater Explosion Potion",80, 1, 8),

    # Runes / other
    0x1F14: ("Blank Rune",       10, 1,  5),
    0x1F13: ("Marked Rune",      20, 1,  7),
    0x0E35: ("Empty Bottle",      2, 1,  0),
    0x0FFF: ("Fish",              5, 1,  0),
    0x097A: ("Log",               2, 2,  0),
    0x1BDD: ("Board",             3, 2,  0),

    # Clothing (usually skip)
    0x1516: ("Robe",              5, 3,  3),
    0x1F03: ("Shirt",             3, 2,  0),
    0x152E: ("Pants",             3, 2,  0),
}

# Item names that always indicate magic / valuable loot
MAGIC_ITEM_KEYWORDS = [
    "vanquishing", "power", "force", "silver", "fortification",
    "hardening", "guarding", "accuracy", "quickness", "haste",
    "spirit", "thunder", "fire", "ice", "lightning", "daemon",
    "ogre", "troll", "valor", "honor", "sacrifice", "justice",
    "slayer", "invulnerability",
]


# ---------------------------------------------------------------------------
# Item value entry
# ---------------------------------------------------------------------------

@dataclass
class ItemValue:
    graphic:        int
    name:           str
    base_value:     int    # gold pieces
    weight:         int    # stones
    loot_priority:  int    # 0-10
    is_magic:       bool   = False
    magic_bonus:    int    = 0   # extra value for magic items

    @property
    def effective_value(self) -> int:
        return self.base_value + self.magic_bonus

    @property
    def value_per_stone(self) -> float:
        if self.weight == 0:
            return float(self.base_value)
        return self.base_value / self.weight

    def should_loot(self, min_priority: int = 5,
                    max_weight: int = 999) -> bool:
        if self.is_magic:
            return True
        if self.loot_priority >= min_priority:
            return self.weight <= max_weight
        return False

    def to_dict(self) -> dict:
        return {
            "graphic":   hex(self.graphic),
            "name":      self.name,
            "value":     self.effective_value,
            "weight":    self.weight,
            "priority":  self.loot_priority,
            "magic":     self.is_magic,
        }


# ---------------------------------------------------------------------------
# Item value database
# ---------------------------------------------------------------------------

class ItemValueDB:
    """
    Provides value estimates and loot priority scores for UO items.

    Usage:
        db = ItemValueDB()
        db.load_custom("my_prices.json")   # optional override
        val = db.get_value(0x13F8)         # Katana
        priority = db.loot_priority(item_serial, graphic, name)
    """

    def __init__(self):
        self._db: Dict[int, ItemValue] = {}
        self._custom: Dict[int, int] = {}    # graphic → override value
        self._name_overrides: Dict[str, int] = {}  # name keyword → priority
        self._build()

    def _build(self):
        for graphic, (name, value, weight, priority) in ITEM_DB.items():
            self._db[graphic] = ItemValue(
                graphic=graphic, name=name, base_value=value,
                weight=weight, loot_priority=priority,
            )

    def load_custom(self, path: str) -> bool:
        """Load a JSON file with custom price/priority overrides."""
        p = Path(path)
        if not p.exists():
            return False
        try:
            with open(p) as f:
                data = json.load(f)
            # Format: {"0x13F8": {"value": 1000, "priority": 9}, ...}
            for key, entry in data.items():
                graphic = int(key, 16) if key.startswith("0x") else int(key)
                if graphic in self._db:
                    if "value" in entry:
                        self._db[graphic].base_value = entry["value"]
                    if "priority" in entry:
                        self._db[graphic].loot_priority = entry["priority"]
                else:
                    name = entry.get("name", f"item_{hex(graphic)}")
                    self._db[graphic] = ItemValue(
                        graphic=graphic, name=name,
                        base_value=entry.get("value", 0),
                        weight=entry.get("weight", 1),
                        loot_priority=entry.get("priority", 5),
                    )
            logger.info(f"Loaded custom item prices: {len(data)} entries from {p}")
            return True
        except Exception as e:
            logger.warning(f"Failed to load custom prices: {e}")
            return False

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def get(self, graphic: int, name: str = "") -> ItemValue:
        """Return an ItemValue for the given graphic, creating a stub if unknown."""
        val = self._db.get(graphic)
        if val:
            # Check for magic keywords in the name
            if name:
                nl = name.lower()
                is_magic = any(kw in nl for kw in MAGIC_ITEM_KEYWORDS)
                if is_magic and not val.is_magic:
                    # Return a modified copy for magic items
                    import copy
                    val = copy.copy(val)
                    val.is_magic = True
                    val.magic_bonus = max(200, val.base_value * 3)
                    val.loot_priority = 10
            return val

        # Unknown item — use name heuristics
        priority = 3
        value = 10
        nl = name.lower() if name else ""

        if any(kw in nl for kw in MAGIC_ITEM_KEYWORDS):
            priority = 10
            value = 500
        elif "scroll" in nl:
            priority = 8; value = 40
        elif any(w in nl for w in ("potion", "elixir")):
            priority = 7; value = 30
        elif any(w in nl for w in ("ingot", "ore")):
            priority = 5; value = 15
        elif any(w in nl for w in ("sword", "axe", "bow", "staff", "blade",
                                    "mace", "hammer", "spear", "lance")):
            priority = 7; value = 25
        elif any(w in nl for w in ("armor", "plate", "chain", "leather",
                                    "helm", "gorget", "pauldron")):
            priority = 6; value = 20
        elif "reagent" in nl or any(nl == r.lower() for r in
                                     ["black pearl","blood moss","garlic","ginseng",
                                      "mandrake root","nightshade","spider's silk",
                                      "sulfurous ash"]):
            priority = 7; value = 5

        return ItemValue(
            graphic=graphic, name=name or f"item_{hex(graphic)}",
            base_value=value, weight=1, loot_priority=priority,
            is_magic=any(kw in nl for kw in MAGIC_ITEM_KEYWORDS),
        )

    def loot_priority(self, graphic: int, name: str = "") -> int:
        return self.get(graphic, name).loot_priority

    def estimate_value(self, graphic: int, name: str = "",
                       amount: int = 1) -> int:
        return self.get(graphic, name).effective_value * amount

    def should_loot(self, graphic: int, name: str = "",
                    min_priority: int = 5, max_weight: int = 50) -> bool:
        return self.get(graphic, name).should_loot(min_priority, max_weight)

    # ------------------------------------------------------------------
    # Loot list scoring
    # ------------------------------------------------------------------

    def score_loot_list(self, items: List[dict],
                        max_total_weight: int = 100,
                        min_priority: int = 4) -> List[dict]:
        """
        Given a list of item dicts from a corpse, return them sorted by
        loot priority (highest first), filtered to those worth taking,
        and respecting total weight budget.

        Input items: [{"serial": "0x...", "graphic": "0x...",
                       "name": "...", "amount": 1}, ...]
        Returns items with added "priority" and "est_value" fields.
        """
        scored = []
        for item in items:
            try:
                graphic = int(item.get("graphic", "0"), 16)
            except (ValueError, TypeError):
                graphic = 0
            name   = item.get("name", "")
            amount = item.get("amount", 1)

            val = self.get(graphic, name)
            if val.loot_priority < min_priority and not val.is_magic:
                continue

            scored.append({
                **item,
                "priority":  val.loot_priority,
                "est_value": val.estimate_value(graphic, name, amount) if hasattr(val, 'estimate_value') else val.effective_value * amount,
                "weight":    val.weight * amount,
            })

        # Sort by priority descending, then value
        scored.sort(key=lambda x: (-x["priority"], -x["est_value"]))

        # Apply weight budget
        result = []
        total_w = 0
        for item in scored:
            w = item.get("weight", 1)
            if total_w + w <= max_total_weight:
                result.append(item)
                total_w += w

        return result

    # ------------------------------------------------------------------
    # Statistics helpers
    # ------------------------------------------------------------------

    def total_value(self, items: List[dict]) -> int:
        """Estimate total gold value of a list of items."""
        total = 0
        for item in items:
            try:
                graphic = int(item.get("graphic", "0"), 16)
            except (ValueError, TypeError):
                graphic = 0
            amount = item.get("amount", 1)
            total += self.estimate_value(graphic, item.get("name", ""), amount)
        return total

    def reagent_stock(self, backpack_items: List[dict]) -> Dict[str, int]:
        """Return counts of each reagent type in backpack."""
        REAGENT_GRAPHICS = {
            0x0F7A, 0x0F7B, 0x0F84, 0x0F85, 0x0F86,
            0x0F87, 0x0F88, 0x0F8C, 0x0F7E, 0x0F7C,
            0x0F78, 0x0F75, 0x0F72,
        }
        stock = {}
        for item in backpack_items:
            try:
                graphic = int(item.get("graphic", "0"), 16)
            except (ValueError, TypeError):
                continue
            if graphic in REAGENT_GRAPHICS:
                val = self.get(graphic)
                name = val.name
                stock[name] = stock.get(name, 0) + item.get("amount", 1)
        return stock
