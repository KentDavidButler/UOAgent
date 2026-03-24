"""
Macro Recorder & Playback
Records sequences of player actions and plays them back on demand.

Use cases:
  - Record a healing rotation for the tactics engine to replay
  - Record a crafting sequence and loop it
  - Create a skill-training macro (e.g. hide → wait → repeat)
  - Save a vendor buy list and re-run it on login
  - Let the AI "learn" common action sequences

Macros are saved as JSON and can be loaded from disk.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from client.executor import CommandExecutor

logger = logging.getLogger("uo.macro")


# ---------------------------------------------------------------------------
# Macro step
# ---------------------------------------------------------------------------

@dataclass
class MacroStep:
    action:  Dict[str, Any]
    delay:   float = 0.0    # seconds to wait AFTER this action
    comment: str   = ""

    def to_dict(self) -> dict:
        d = {"action": self.action}
        if self.delay:
            d["delay"] = self.delay
        if self.comment:
            d["comment"] = self.comment
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "MacroStep":
        return cls(
            action  = d["action"],
            delay   = d.get("delay", 0.0),
            comment = d.get("comment", ""),
        )


# ---------------------------------------------------------------------------
# Macro definition
# ---------------------------------------------------------------------------

@dataclass
class Macro:
    name:       str
    steps:      List[MacroStep] = field(default_factory=list)
    loop:       bool  = False       # repeat until stopped
    loop_delay: float = 0.5         # seconds between loops
    description: str  = ""

    def to_dict(self) -> dict:
        return {
            "name":        self.name,
            "description": self.description,
            "loop":        self.loop,
            "loop_delay":  self.loop_delay,
            "steps":       [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Macro":
        m = cls(
            name        = d["name"],
            description = d.get("description", ""),
            loop        = d.get("loop", False),
            loop_delay  = d.get("loop_delay", 0.5),
        )
        for step_d in d.get("steps", []):
            m.steps.append(MacroStep.from_dict(step_d))
        return m

    def add(self, action: dict, delay: float = 0.3,
            comment: str = "") -> "Macro":
        """Fluent API for building macros in code."""
        self.steps.append(MacroStep(action=action, delay=delay, comment=comment))
        return self


# ---------------------------------------------------------------------------
# Recording session
# ---------------------------------------------------------------------------

class MacroRecorder:
    """Records actions in real time, then saves them as a Macro."""

    def __init__(self):
        self._recording: Optional[Macro] = None
        self._last_action_time: float = 0.0

    @property
    def is_recording(self) -> bool:
        return self._recording is not None

    def start(self, name: str, description: str = "") -> Macro:
        self._recording = Macro(name=name, description=description)
        self._last_action_time = time.monotonic()
        logger.info(f"Macro recording started: {name!r}")
        return self._recording

    def record_action(self, action: dict, comment: str = ""):
        """Call this whenever an action is executed during recording."""
        if not self._recording:
            return
        now = time.monotonic()
        delay = round(now - self._last_action_time, 2)
        self._last_action_time = now
        step = MacroStep(action=action, delay=max(0.1, delay), comment=comment)
        self._recording.steps.append(step)
        logger.debug(f"Recorded: {action} (delay {delay:.2f}s)")

    def stop(self) -> Optional[Macro]:
        macro = self._recording
        self._recording = None
        if macro:
            logger.info(f"Macro recording stopped: {len(macro.steps)} steps")
        return macro

    def discard(self):
        self._recording = None


# ---------------------------------------------------------------------------
# Playback engine
# ---------------------------------------------------------------------------

class MacroPlayer:
    """
    Async macro playback. Integrates with CommandExecutor.
    Only one macro can play at a time.
    """

    def __init__(self, executor_getter):
        self._executor_getter = executor_getter
        self._task: Optional[asyncio.Task] = None
        self._current_macro: Optional[Macro] = None
        self._stop_requested = False
        self._step_index = 0
        self._loop_count = 0

    @property
    def is_playing(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def current_macro(self) -> Optional[Macro]:
        return self._current_macro

    async def play(self, macro: Macro, on_complete=None) -> bool:
        """Start playing a macro. Returns False if already playing."""
        if self.is_playing:
            logger.warning(f"Already playing {self._current_macro.name!r}")
            return False
        self._current_macro = macro
        self._stop_requested = False
        self._step_index = 0
        self._loop_count = 0
        self._task = asyncio.create_task(self._run(macro, on_complete))
        return True

    def stop(self):
        """Request the current macro to stop after its current step."""
        self._stop_requested = True
        if self._task:
            self._task.cancel()
        logger.info("Macro stop requested")

    def status(self) -> dict:
        if not self.is_playing:
            return {"playing": False}
        m = self._current_macro
        return {
            "playing":     True,
            "macro":       m.name if m else "",
            "step":        self._step_index,
            "total_steps": len(m.steps) if m else 0,
            "loop":        self._loop_count,
        }

    async def _run(self, macro: Macro, on_complete):
        executor = self._executor_getter()
        if not executor:
            logger.error("Macro: executor not available")
            return

        logger.info(f"Playing macro: {macro.name!r} ({len(macro.steps)} steps, "
                    f"loop={macro.loop})")
        try:
            while not self._stop_requested:
                for i, step in enumerate(macro.steps):
                    if self._stop_requested:
                        break
                    self._step_index = i

                    if step.comment:
                        logger.debug(f"Macro step: {step.comment}")

                    result = await executor.execute(step.action)
                    if not result.success:
                        logger.warning(f"Macro step failed: {result.message}")

                    if step.delay > 0:
                        await asyncio.sleep(step.delay)

                if not macro.loop or self._stop_requested:
                    break
                self._loop_count += 1
                await asyncio.sleep(macro.loop_delay)

            logger.info(f"Macro {macro.name!r} completed "
                        f"({self._loop_count} loops)")
        except asyncio.CancelledError:
            logger.info(f"Macro {macro.name!r} cancelled")
        finally:
            self._current_macro = None
            if on_complete:
                on_complete()


# ---------------------------------------------------------------------------
# Macro library (load/save from disk)
# ---------------------------------------------------------------------------

class MacroLibrary:
    """Manages a collection of saved macros on disk."""

    def __init__(self, directory: str = "macros"):
        self.directory = Path(directory)
        self.directory.mkdir(exist_ok=True)
        self._macros: Dict[str, Macro] = {}
        self._load_all()

    def _load_all(self):
        for path in self.directory.glob("*.json"):
            try:
                with open(path) as f:
                    m = Macro.from_dict(json.load(f))
                    self._macros[m.name] = m
                    logger.debug(f"Loaded macro: {m.name}")
            except Exception as e:
                logger.warning(f"Failed to load {path}: {e}")

    def save(self, macro: Macro) -> Path:
        self._macros[macro.name] = macro
        path = self.directory / f"{macro.name.replace(' ', '_')}.json"
        with open(path, "w") as f:
            json.dump(macro.to_dict(), f, indent=2)
        logger.info(f"Saved macro: {macro.name} → {path}")
        return path

    def get(self, name: str) -> Optional[Macro]:
        return self._macros.get(name)

    def list(self) -> List[str]:
        return sorted(self._macros.keys())

    def delete(self, name: str) -> bool:
        macro = self._macros.pop(name, None)
        if macro:
            path = self.directory / f"{name.replace(' ', '_')}.json"
            if path.exists():
                path.unlink()
            return True
        return False

    # ------------------------------------------------------------------
    # Built-in macro templates
    # ------------------------------------------------------------------

    @staticmethod
    def make_hide_macro() -> Macro:
        """Training macro for Hiding/Stealth."""
        return (
            Macro(name="Train Hiding", loop=True, loop_delay=2.0,
                  description="Repeatedly use Hiding skill to train it")
            .add({"action": "use_skill", "skill": "Hiding"}, delay=4.0)
        )

    @staticmethod
    def make_meditation_macro() -> Macro:
        """Repeatedly meditate to restore mana."""
        return (
            Macro(name="Meditate", loop=True, loop_delay=1.0)
            .add({"action": "use_skill", "skill": "Meditation"}, delay=8.0)
        )

    @staticmethod
    def make_heal_rotation() -> Macro:
        """Emergency heal rotation."""
        return (
            Macro(name="Heal Rotation", loop=False,
                  description="Cast heal + greater heal back to back")
            .add({"action": "cast_spell", "spell": "heal",
                  "target_serial": "self"}, delay=1.5, comment="First heal")
            .add({"action": "cast_spell", "spell": "greater heal",
                  "target_serial": "self"}, delay=2.0, comment="Follow-up GH")
        )

    @staticmethod
    def make_vendor_restock(vendor_serial_hex: str,
                            items: List[tuple]) -> Macro:
        """
        Macro that opens a vendor and buys specific items.
        items: [(item_name, qty), ...]
        """
        macro = Macro(name="Vendor Restock", loop=False)
        macro.add({"action": "double_click",
                   "serial": vendor_serial_hex}, delay=1.0, comment="Open vendor")
        macro.add({"action": "vendor_buy",
                   "items": [{"name": n, "qty": q} for n, q in items]},
                  delay=0.5, comment="Buy items")
        return macro
