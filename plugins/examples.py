"""
Example Plugin 1 — Kill Counter
Tracks kills, loot value, and session stats. Prints a report on death or shutdown.
"""
from utils.plugins import BasePlugin


class KillCounterPlugin(BasePlugin):
    name        = "Kill Counter"
    version     = "1.0.0"
    description = "Tracks kills and loot per session"
    author      = "uo_agent"

    def on_load(self):
        self.kills    = 0
        self.deaths   = 0
        self.gold_looted = 0
        self.items_looted = []
        self.session_start = __import__("time").time()
        self.log("Kill counter started")

    def on_death(self, serial: int, name: str):
        if self.state and serial == self.state.player.serial:
            self.deaths += 1
            self.log(f"Player died (deaths this session: {self.deaths})")
        else:
            self.kills += 1
            if self.kills % 10 == 0:
                self.log(f"🗡 {self.kills} kills this session")

    def on_item_looted(self, item, corpse_name: str):
        self.items_looted.append(item.name or "unknown")
        # Track gold
        if item.graphic == 0x0EED:  # gold coin graphic
            self.gold_looted += item.amount

    def on_unload(self):
        import time
        elapsed = time.time() - self.session_start
        hours = elapsed / 3600
        self.log(f"Session report: {self.kills} kills, {self.deaths} deaths, "
                 f"{self.gold_looted} gp, {len(self.items_looted)} items looted "
                 f"over {hours:.1f}h")


"""
Example Plugin 2 — Auto Bandage
Uses the Healing skill when HP is low and bandages are in backpack.
Pre-empts the AI agent with a direct action.
"""

class AutoBandagePlugin(BasePlugin):
    name        = "Auto Bandage"
    version     = "1.0.0"
    description = "Uses Healing skill when HP < 40%"

    BANDAGE_GRAPHIC = 0x0E21
    HP_THRESHOLD    = 40.0
    COOLDOWN        = 4.0

    def on_load(self):
        self._last_bandage = 0.0

    def on_pre_action(self, state):
        import time
        p = state.player
        if p.is_dead or p.hits_pct > self.HP_THRESHOLD:
            return None
        if time.time() - self._last_bandage < self.COOLDOWN:
            return None

        # Find bandages in backpack
        bandage = next(
            (item for item in state.backpack.values()
             if item.graphic == self.BANDAGE_GRAPHIC),
            None
        )
        if not bandage:
            return None

        self._last_bandage = time.time()
        # Target self
        return {
            "action": "use_item",
            "item_serial": bandage.serial,
        }


"""
Example Plugin 3 — Reagent Monitor
Warns when spell reagents are running low and suggests restocking.
"""

class ReagentMonitorPlugin(BasePlugin):
    name        = "Reagent Monitor"
    version     = "1.0.0"
    description = "Warns when spell reagents are running low"

    # Graphic → reagent name mapping (standard UO reagents)
    REAGENTS = {
        0x0F7A: ("Black Pearl",      "bp"),
        0x0F7B: ("Blood Moss",       "bm"),
        0x0F84: ("Garlic",           "gl"),
        0x0F85: ("Ginseng",          "gi"),
        0x0F86: ("Mandrake Root",    "mr"),
        0x0F87: ("Nightshade",       "ns"),
        0x0F88: ("Spider's Silk",    "ss"),
        0x0F8C: ("Sulfurous Ash",    "sa"),
        # Necromancy
        0x0F7E: ("Batwing",          "bw"),
        0x0F7C: ("Daemon Blood",     "db"),
        0x0F78: ("Pig Iron",         "pi"),
        0x0F75: ("Nox Crystal",      "nc"),
        0x0F72: ("Grave Dust",       "gd"),
    }

    LOW_THRESHOLD  = 20
    WARN_THRESHOLD = 50

    def on_load(self):
        self._warned: set = set()

    def on_game_state(self, state):
        for item in state.backpack.values():
            info = self.REAGENTS.get(item.graphic)
            if not info:
                continue
            name, key = info
            if item.amount <= self.LOW_THRESHOLD and key not in self._warned:
                self.log(f"⚠ LOW REAGENT: {name} ({item.amount} left)")
                self._warned.add(key)
                if self.journal:
                    from game.journal import JournalCategory
                    self.journal.add(
                        JournalCategory.SYSTEM,
                        f"Low reagent: {name} ({item.amount})"
                    )
            elif item.amount > self.WARN_THRESHOLD and key in self._warned:
                self._warned.discard(key)   # reset warning once restocked
