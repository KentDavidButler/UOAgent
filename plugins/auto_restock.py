"""
Auto-Vendor Restocking Plugin
Monitors backpack reagent/supply counts and automatically navigates
to a known vendor, opens them, and purchases restocks when supplies
drop below configured thresholds.

Configuration (in config.json under "restock"):
{
  "restock": {
    "enabled": true,
    "check_interval": 60,
    "min_reagents": 50,
    "target_reagents": 200,
    "vendors": [
      {
        "name": "Mage Shop",
        "serial": "0x1234",
        "x": 1500,
        "y": 1600,
        "items": [
          {"name": "Black Pearl", "qty": 100},
          {"name": "Blood Moss",  "qty": 100},
          {"name": "Mandrake Root","qty": 100}
        ]
      }
    ]
  }
}
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from utils.plugins import BasePlugin
from game.journal import JournalCategory
from game.items import ItemValueDB

logger = logging.getLogger("uo.restock")


@dataclass
class VendorConfig:
    name:    str
    serial:  int
    x:       int
    y:       int
    items:   List[Dict]   # [{"name": "Black Pearl", "qty": 100}]


class AutoRestockPlugin(BasePlugin):
    """
    Automatically restocks supplies from configured vendor locations.
    """

    name        = "Auto Restock"
    version     = "1.0.0"
    description = "Navigates to vendors and buys reagents when supplies are low"
    author      = "uo_agent"

    def on_load(self):
        cfg = self.client.config.get("restock", {}) if self.client else {}
        self.enabled          = cfg.get("enabled", False)
        self.check_interval   = cfg.get("check_interval", 60)
        self.min_reagents     = cfg.get("min_reagents", 50)
        self.target_reagents  = cfg.get("target_reagents", 200)
        self._vendors: List[VendorConfig] = []
        self._last_check      = 0.0
        self._restocking      = False
        self._db              = ItemValueDB()

        for v in cfg.get("vendors", []):
            serial = v.get("serial", "0")
            if isinstance(serial, str):
                serial = int(serial, 16) if serial.startswith("0x") else int(serial)
            self._vendors.append(VendorConfig(
                name=v.get("name", "Vendor"),
                serial=serial,
                x=v.get("x", 0),
                y=v.get("y", 0),
                items=v.get("items", []),
            ))

        if self.enabled:
            self.log(f"Auto-restock enabled, monitoring {len(self._vendors)} vendor(s)")

    def on_game_state(self, state):
        if not self.enabled or self._restocking:
            return
        now = time.time()
        if now - self._last_check < self.check_interval:
            return
        self._last_check = now
        self._check_supplies(state)

    def _check_supplies(self, state):
        stock = self._db.reagent_stock(list(state.backpack.values()
                                           if hasattr(state.backpack, 'values')
                                           else []))
        # Check each tracked reagent
        needs_restock = False
        low_items = []
        for vendor in self._vendors:
            for item_cfg in vendor.items:
                name = item_cfg["name"]
                current = stock.get(name, 0)
                if current < self.min_reagents:
                    needs_restock = True
                    low_items.append(f"{name}({current})")

        if needs_restock:
            msg = f"Low supplies: {', '.join(low_items)} — restock needed"
            self.log(msg)
            if self.journal:
                self.journal.add(JournalCategory.VENDOR, f"[Restock] {msg}")
            # Inject restock goal into memory if available
            if self.client and hasattr(self.client, 'memory'):
                nearest = self._nearest_vendor(state)
                if nearest:
                    self.client.memory.goals.add(
                        f"Restock supplies at {nearest.name} "
                        f"(navigate to {nearest.x},{nearest.y}, "
                        f"then buy items)",
                        priority=4,
                        deadline_seconds=300,
                    )

    def _nearest_vendor(self, state) -> Optional[VendorConfig]:
        if not self._vendors:
            return None
        p = state.player
        return min(self._vendors,
                   key=lambda v: max(abs(v.x - p.x), abs(v.y - p.y)))

    def on_pre_action(self, state) -> Optional[Dict]:
        """
        If we are very close to a known vendor and need restocking,
        open the vendor automatically.
        """
        if not self.enabled or self._restocking:
            return None

        p = state.player
        for vendor in self._vendors:
            dist = max(abs(vendor.x - p.x), abs(vendor.y - p.y))
            if dist <= 2 and vendor.serial:
                # Check if we need anything
                stock = self._db.reagent_stock(list(state.backpack.values()
                                                    if hasattr(state.backpack, 'values')
                                                    else []))
                needs = any(
                    stock.get(item["name"], 0) < self.target_reagents
                    for item in vendor.items
                )
                if needs and not state.vendor.active_session:
                    self.log(f"Opening vendor {vendor.name} for restock")
                    return {"action": "double_click", "serial": vendor.serial}

        return None

    def on_vendor_open(self, serial: int, name: str):
        """When a vendor opens, schedule purchase of needed items."""
        if not self.enabled:
            return
        # The executor will handle the actual buy via vendor_buy action
        # We inject it as a goal so the AI knows to do it next tick
        if self.client and hasattr(self.client, 'memory'):
            vendor_cfg = next(
                (v for v in self._vendors if v.serial == serial), None
            )
            if vendor_cfg:
                self.log(f"Vendor {name} opened — buying supplies")
                self._restocking = True

    def on_agent_action(self, action: dict, success: bool, message: str):
        if action.get("action") == "vendor_buy" and success:
            self._restocking = False
            self.log("Restock purchase complete")
