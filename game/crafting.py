"""
Crafting Manager
Automates UO crafting skills by managing the gump-based crafting menus.

UO crafting flow:
  1. Double-click a crafting tool (hammer, needle, saw, mortar, etc.)
  2. Server opens a crafting gump (varies per skill)
  3. Player selects category → item → clicks "Make" or "Make Last"
  4. Server processes the craft; success/fail message appears
  5. Repeat

This module:
  - Knows the gump layout for each crafting skill
  - Tracks material requirements for each recipe
  - Builds a crafting queue (what to make and how many)
  - Monitors backpack for materials
  - Integrates with GumpAIResponder to handle menus automatically
  - Supports "Make Last" optimization for bulk crafting
"""

import logging
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("uo.crafting")


# ---------------------------------------------------------------------------
# Crafting skills
# ---------------------------------------------------------------------------

class CraftSkill(Enum):
    BLACKSMITHY  = auto()
    TAILORING    = auto()
    CARPENTRY    = auto()
    ALCHEMY      = auto()
    INSCRIPTION  = auto()
    BOWCRAFT     = auto()
    TINKERING    = auto()
    COOKING      = auto()


# Tool graphics for each skill
CRAFT_TOOLS: Dict[CraftSkill, List[int]] = {
    CraftSkill.BLACKSMITHY: [0x13E3, 0xFBB],  # smith's hammer, tongs
    CraftSkill.TAILORING:   [0x0F9D, 0x0F9C],  # sewing kit, scissors
    CraftSkill.CARPENTRY:   [0x1034, 0x1035],  # saw
    CraftSkill.ALCHEMY:     [0x0E9B, 0x0E9C],  # mortar & pestle
    CraftSkill.INSCRIPTION: [0x0FBF],           # blank scroll
    CraftSkill.BOWCRAFT:    [0x13B2],           # fletcher's tool (varies)
    CraftSkill.TINKERING:   [0x1EB8, 0x1EB9],  # tinker's tools
    CraftSkill.COOKING:     [0x0DF8, 0x0DE1],  # flour sack / pan
}


# ---------------------------------------------------------------------------
# Recipe definition
# ---------------------------------------------------------------------------

@dataclass
class Material:
    """A required material for a recipe."""
    graphic:  int
    name:     str
    amount:   int


@dataclass
class Recipe:
    """Defines how to craft an item."""
    name:        str
    skill:       CraftSkill
    skill_req:   float              # minimum skill to attempt
    materials:   List[Material]     # what's consumed
    gump_cat:    int  = 0           # gump category button ID
    gump_item:   int  = 0           # gump item button ID
    makes:       int  = 1           # items produced per craft
    exceptional_chance: float = 0.0  # % chance of exceptional at skill 100

    def check_materials(self, backpack: Dict) -> Tuple[bool, List[str]]:
        """
        Check if backpack contains all required materials.
        Returns (can_craft, missing_items).
        """
        missing = []
        for mat in self.materials:
            total = sum(
                item.amount for item in backpack.values()
                if item.graphic == mat.graphic
            )
            if total < mat.amount:
                missing.append(f"{mat.name} (need {mat.amount}, have {total})")
        return len(missing) == 0, missing

    def to_dict(self) -> dict:
        return {
            "name":      self.name,
            "skill":     self.skill.name,
            "skill_req": self.skill_req,
            "materials": [{"name": m.name, "amount": m.amount} for m in self.materials],
        }


# ---------------------------------------------------------------------------
# Common recipes
# ---------------------------------------------------------------------------

# Iron ingot graphic
_IRON = 0x1BF2

RECIPES: Dict[str, Recipe] = {
    # Blacksmithy
    "dagger":           Recipe("Dagger",           CraftSkill.BLACKSMITHY, 0.0,
                               [Material(_IRON, "Iron Ingot", 2)],
                               gump_cat=1, gump_item=1),
    "short sword":      Recipe("Short Sword",       CraftSkill.BLACKSMITHY, 31.0,
                               [Material(_IRON, "Iron Ingot", 7)],
                               gump_cat=1, gump_item=4),
    "katana":           Recipe("Katana",            CraftSkill.BLACKSMITHY, 59.5,
                               [Material(_IRON, "Iron Ingot", 8)],
                               gump_cat=1, gump_item=9),
    "plate chest":      Recipe("Plate Chest",       CraftSkill.BLACKSMITHY, 66.0,
                               [Material(_IRON, "Iron Ingot", 30)],
                               gump_cat=3, gump_item=3),
    "plate helm":       Recipe("Plate Helm",        CraftSkill.BLACKSMITHY, 62.5,
                               [Material(_IRON, "Iron Ingot", 15)],
                               gump_cat=3, gump_item=1),

    # Alchemy
    "greater heal potion":   Recipe("Greater Heal Potion",   CraftSkill.ALCHEMY, 55.0,
                                    [Material(0x0F7B, "Blood Moss", 1),
                                     Material(0x0F85, "Ginseng", 1),
                                     Material(0x0E24, "Empty Bottle", 1)],
                                    gump_cat=2, gump_item=3),
    "greater cure potion":   Recipe("Greater Cure Potion",   CraftSkill.ALCHEMY, 55.0,
                                    [Material(0x0F84, "Garlic", 1),
                                     Material(0x0F87, "Nightshade", 1),
                                     Material(0x0E24, "Empty Bottle", 1)],
                                    gump_cat=2, gump_item=6),
    "explosion potion":      Recipe("Explosion Potion",      CraftSkill.ALCHEMY, 60.0,
                                    [Material(0x0F7A, "Black Pearl", 1),
                                     Material(0x0F8C, "Sulfurous Ash", 1),
                                     Material(0x0E24, "Empty Bottle", 1)],
                                    gump_cat=3, gump_item=1),

    # Tailoring
    "leather chest":    Recipe("Leather Chest",     CraftSkill.TAILORING, 63.1,
                               [Material(0x1081, "Cut Leather", 12)],
                               gump_cat=2, gump_item=1),
    "cloth robe":       Recipe("Robe",              CraftSkill.TAILORING, 30.2,
                               [Material(0x1766, "Cloth", 16)],
                               gump_cat=1, gump_item=3),

    # Inscription
    "recall scroll":    Recipe("Recall Scroll",     CraftSkill.INSCRIPTION, 45.0,
                               [Material(0x0FBF, "Blank Scroll", 1),
                                Material(0x0F7A, "Black Pearl", 1),
                                Material(0x0F7B, "Blood Moss", 1),
                                Material(0x0F86, "Mandrake Root", 1)],
                               gump_cat=4, gump_item=8),
}


# ---------------------------------------------------------------------------
# Crafting queue item
# ---------------------------------------------------------------------------

@dataclass
class CraftJob:
    recipe: Recipe
    count:  int               # how many to make
    made:   int  = 0
    failed: int  = 0

    @property
    def remaining(self) -> int:
        return max(0, self.count - self.made)

    @property
    def done(self) -> bool:
        return self.remaining == 0

    def to_dict(self) -> dict:
        return {
            "name":    self.recipe.name,
            "count":   self.count,
            "made":    self.made,
            "failed":  self.failed,
            "remaining": self.remaining,
        }


# ---------------------------------------------------------------------------
# Crafting manager
# ---------------------------------------------------------------------------

class CraftingManager:
    """
    Manages a queue of crafting jobs and drives the crafting gumps.

    Usage (from an executor/plugin):
        mgr = CraftingManager()
        mgr.queue("katana", 5)
        mgr.queue("plate chest", 2)

        # In game loop when crafting gump opens:
        action = mgr.next_gump_action(gump, state)
        if action:
            await executor.execute(action)
    """

    def __init__(self):
        self._queue: List[CraftJob] = []
        self._tool_serial: int = 0
        self._make_last_available = False

    @property
    def is_crafting(self) -> bool:
        return len(self._queue) > 0 and not self._queue[0].done

    @property
    def current_job(self) -> Optional[CraftJob]:
        for job in self._queue:
            if not job.done:
                return job
        return None

    def queue(self, recipe_name: str, count: int = 1) -> bool:
        recipe = RECIPES.get(recipe_name.lower())
        if not recipe:
            logger.warning(f"Unknown recipe: {recipe_name!r}")
            return False
        self._queue.append(CraftJob(recipe=recipe, count=count))
        logger.info(f"Queued: {count}x {recipe.name}")
        return True

    def clear(self):
        self._queue.clear()

    def queue_status(self) -> List[dict]:
        return [j.to_dict() for j in self._queue]

    def find_tool(self, backpack: Dict, skill: CraftSkill) -> Optional[int]:
        """Return serial of a crafting tool for the given skill, or None."""
        tool_graphics = CRAFT_TOOLS.get(skill, [])
        for item in backpack.values():
            if item.graphic in tool_graphics:
                return item.serial
        return None

    def check_materials(self, state) -> Tuple[bool, List[str]]:
        """Check if current job has enough materials."""
        job = self.current_job
        if not job:
            return False, ["No active job"]
        ok, missing = job.recipe.check_materials(state.backpack)
        return ok, missing

    # ------------------------------------------------------------------
    # Gump interaction
    # ------------------------------------------------------------------

    def next_gump_action(self, gump, state) -> Optional[Dict]:
        """
        Given an open crafting gump, return the next action to perform.
        Returns None if no crafting job is active.
        """
        job = self.current_job
        if not job:
            return None

        # Check materials
        ok, missing = job.recipe.check_materials(state.backpack)
        if not ok:
            logger.warning(f"Missing materials for {job.recipe.name}: {missing}")
            # Mark job failed
            job.failed += 1
            if job.failed >= 3:
                self._queue.remove(job)
                logger.warning(f"Job {job.recipe.name} abandoned (no materials)")
            return None

        # Try "Make Last" button (saves clicks in bulk crafting)
        make_last = gump.find_button_by_label("Make Last")
        if make_last and self._make_last_available:
            return {
                "action":    "gump_response",
                "serial":    gump.serial,
                "gump_id":   gump.gump_id,
                "button_id": make_last.button_id,
            }

        # Navigate: category first, then item
        r = job.recipe
        if r.gump_cat:
            cat_btn = gump.button(r.gump_cat)
            if cat_btn:
                return {
                    "action":    "gump_response",
                    "serial":    gump.serial,
                    "gump_id":   gump.gump_id,
                    "button_id": cat_btn.button_id,
                }

        if r.gump_item:
            item_btn = gump.button(r.gump_item)
            if item_btn:
                self._make_last_available = True
                return {
                    "action":    "gump_response",
                    "serial":    gump.serial,
                    "gump_id":   gump.gump_id,
                    "button_id": item_btn.button_id,
                }

        return None

    def on_craft_success(self):
        """Call when a craft succeeds (journal message detected)."""
        job = self.current_job
        if job:
            job.made += 1
            logger.info(f"Crafted: {job.recipe.name} ({job.made}/{job.count})")
            if job.done:
                logger.info(f"Job complete: {job.recipe.name}")

    def on_craft_fail(self):
        """Call when a craft fails."""
        job = self.current_job
        if job:
            job.failed += 1
            logger.debug(f"Craft failed: {job.recipe.name} (fail #{job.failed})")

    def start_craft_action(self, state) -> Optional[Dict]:
        """
        Returns an action to open the crafting gump by double-clicking
        the appropriate tool, if one is in the backpack.
        """
        job = self.current_job
        if not job:
            return None
        tool_serial = self.find_tool(state.backpack, job.recipe.skill)
        if not tool_serial:
            logger.warning(f"No {job.recipe.skill.name} tool in backpack")
            return None
        self._tool_serial = tool_serial
        return {"action": "use_item", "item_serial": tool_serial}
