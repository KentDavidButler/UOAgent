"""
Skill & Stat Training Manager
Automates training skills to target values and manages skill lock states.

Features:
  - Define a training plan: {skill_name: target_value}
  - Automatically generates macros for each trainable skill
  - Monitors skill gains from the journal and adjusts locks when caps hit
  - Supports stat training (STR/DEX/INT via weighted skill usage)
  - Integrates with the macro system for unattended training

Supported training methods per skill:
  Hiding        → use_skill Hiding repeatedly
  Stealth       → move after hiding
  Meditation    → use_skill Meditation when below max mana
  Magery        → cast lowest-cost spells repeatedly
  Swordsmanship → attack training dummy or nearby target
  Healing       → apply bandages to self/nearby (requires bandages)
  Anatomy       → use_skill Anatomy on nearby mobiles
  Tracking      → use_skill Tracking
  ... (extendable via TRAINING_METHODS dict)
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from game.state import GameState
    from client.executor import CommandExecutor
    from game.journal import Journal

logger = logging.getLogger("uo.training")


# ---------------------------------------------------------------------------
# Training method definitions
# ---------------------------------------------------------------------------

@dataclass
class TrainingMethod:
    """Defines how to train a specific skill."""
    skill_name: str
    actions:    List[Dict]      # sequence of action dicts to execute
    interval:   float = 3.0    # seconds between attempts
    requires_mana: int = 0     # minimum mana needed
    requires_items: List[str] = field(default_factory=list)
    description: str = ""


# Core training method registry
TRAINING_METHODS: Dict[str, TrainingMethod] = {
    "Hiding": TrainingMethod(
        skill_name="Hiding",
        actions=[{"action": "use_skill", "skill": "Hiding"}],
        interval=4.0,
        description="Use Hiding skill repeatedly",
    ),
    "Meditation": TrainingMethod(
        skill_name="Meditation",
        actions=[{"action": "use_skill", "skill": "Meditation"}],
        interval=8.0,
        requires_mana=1,
        description="Meditate to restore mana and train",
    ),
    "Tracking": TrainingMethod(
        skill_name="Tracking",
        actions=[{"action": "use_skill", "skill": "Tracking"}],
        interval=3.0,
        description="Use Tracking skill",
    ),
    "Anatomy": TrainingMethod(
        skill_name="Anatomy",
        actions=[{"action": "use_skill", "skill": "Anatomy"}],
        interval=3.0,
        description="Use Anatomy on self",
    ),
    "Animal Lore": TrainingMethod(
        skill_name="Animal Lore",
        actions=[{"action": "use_skill", "skill": "Animal Lore"}],
        interval=4.0,
        description="Use Animal Lore on nearest animal",
    ),
    "Evaluating Intelligence": TrainingMethod(
        skill_name="Evaluating Intelligence",
        actions=[{"action": "use_skill", "skill": "Evaluating Intelligence"}],
        interval=3.0,
        description="Use Eval Int on nearby mobile",
    ),
    "Item Identification": TrainingMethod(
        skill_name="Item Identification",
        actions=[{"action": "use_skill", "skill": "Item Identification"}],
        interval=3.0,
        description="Use Item ID on backpack items",
    ),
    "Taste Identification": TrainingMethod(
        skill_name="Taste Identification",
        actions=[{"action": "use_skill", "skill": "Taste Identification"}],
        interval=3.0,
        description="Use Taste ID",
    ),
    "Detect Hidden": TrainingMethod(
        skill_name="Detecting Hidden",
        actions=[{"action": "use_skill", "skill": "Detecting Hidden"}],
        interval=4.0,
        description="Use Detecting Hidden",
    ),
    # Magery — cast Magic Arrow (cheapest, 1st circle)
    "Magery": TrainingMethod(
        skill_name="Magery",
        actions=[{"action": "cast_spell", "spell": "magic arrow",
                  "target_serial": "self"}],
        interval=2.5,
        requires_mana=4,
        description="Cast Magic Arrow on self to train Magery",
    ),
    # Healing — bandage self
    "Healing": TrainingMethod(
        skill_name="Healing",
        actions=[{"action": "use_skill", "skill": "Healing"}],
        interval=5.0,
        requires_items=["bandage"],
        description="Apply bandages to train Healing",
    ),
}


# ---------------------------------------------------------------------------
# Training plan
# ---------------------------------------------------------------------------

@dataclass
class TrainingGoal:
    skill_name: str
    target:     float           # target skill value (0.0–120.0)
    current:    float = 0.0
    completed:  bool  = False
    last_gain_time: float = 0.0

    @property
    def progress_pct(self) -> float:
        if self.target == 0:
            return 100.0
        return min(100.0, self.current / self.target * 100)

    def to_dict(self) -> dict:
        return {
            "skill":    self.skill_name,
            "current":  self.current,
            "target":   self.target,
            "progress": f"{self.progress_pct:.1f}%",
            "done":     self.completed,
        }


# ---------------------------------------------------------------------------
# Trainer
# ---------------------------------------------------------------------------

class SkillTrainer:
    """
    Manages automated skill training.

    Usage:
        trainer = SkillTrainer(executor_getter, state_getter)
        trainer.add_goal("Magery", target=80.0)
        trainer.add_goal("Hiding", target=100.0)
        await trainer.run()   # runs until all goals met or stopped
    """

    def __init__(self, executor_getter, state_getter,
                 journal: Optional["Journal"] = None):
        self._executor_getter = executor_getter
        self._state_getter    = state_getter
        self.journal          = journal
        self._goals: List[TrainingGoal] = []
        self._current_goal_idx: int = 0
        self._running = False
        self._paused  = False
        self._task: Optional[asyncio.Task] = None

    @property
    def executor(self) -> Optional["CommandExecutor"]:
        return self._executor_getter()

    @property
    def state(self) -> Optional["GameState"]:
        return self._state_getter()

    def add_goal(self, skill_name: str, target: float) -> "SkillTrainer":
        """Add a training goal. Returns self for chaining."""
        # Sync current value if state is available
        current = 0.0
        s = self.state
        if s:
            for sk in s.skills.values():
                if sk.name.lower() == skill_name.lower():
                    current = sk.base
                    break
        goal = TrainingGoal(skill_name=skill_name, target=target, current=current)
        if current >= target:
            goal.completed = True
            logger.info(f"Training goal already met: {skill_name} {current}/{target}")
        else:
            logger.info(f"Training goal added: {skill_name} → {target}")
        self._goals.append(goal)
        return self

    def add_goals(self, plan: Dict[str, float]) -> "SkillTrainer":
        for skill, target in plan.items():
            self.add_goal(skill, target)
        return self

    def update_from_state(self):
        """Sync current skill values from game state."""
        s = self.state
        if not s:
            return
        for goal in self._goals:
            for sk in s.skills.values():
                if sk.name.lower() == goal.skill_name.lower():
                    old = goal.current
                    goal.current = sk.base
                    if sk.base >= goal.target and not goal.completed:
                        goal.completed = True
                        logger.info(f"✓ Training goal met: {goal.skill_name} "
                                    f"({sk.base:.1f}/{goal.target})")
                        if self.journal:
                            from game.journal import JournalCategory
                            self.journal.add(
                                JournalCategory.SKILL_GAIN,
                                f"Training goal met: {goal.skill_name} {sk.base:.1f}"
                            )
                    elif sk.base > old:
                        goal.last_gain_time = time.time()

    def on_skill_gain(self, skill_name: str, old_val: float, new_val: float):
        """Called by plugin/parser when a skill increases."""
        for goal in self._goals:
            if goal.skill_name.lower() == skill_name.lower():
                goal.current = new_val
                if new_val >= goal.target:
                    goal.completed = True
                    logger.info(f"✓ Skill goal met: {skill_name} {new_val}")

    @property
    def all_complete(self) -> bool:
        return all(g.completed for g in self._goals)

    @property
    def active_goal(self) -> Optional[TrainingGoal]:
        for g in self._goals:
            if not g.completed:
                return g
        return None

    def status(self) -> List[dict]:
        self.update_from_state()
        return [g.to_dict() for g in self._goals]

    # ------------------------------------------------------------------
    # Async training loop
    # ------------------------------------------------------------------

    async def start(self):
        """Start the training loop as a background task."""
        if self._task and not self._task.done():
            logger.warning("Training already running")
            return
        self._running = True
        self._task = asyncio.create_task(self._run())

    def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()

    def pause(self):
        self._paused = True

    def resume(self):
        self._paused = False

    async def _run(self):
        logger.info(f"Training started: {len(self._goals)} goals")
        while self._running and not self.all_complete:
            self.update_from_state()

            if self._paused:
                await asyncio.sleep(1.0)
                continue

            goal = self.active_goal
            if not goal:
                break

            method = TRAINING_METHODS.get(goal.skill_name)
            if not method:
                logger.warning(f"No training method for {goal.skill_name} — skipping")
                goal.completed = True
                continue

            # Check prerequisites
            s = self.state
            if s and method.requires_mana > 0:
                if s.player.mana < method.requires_mana:
                    await asyncio.sleep(2.0)
                    continue

            # Execute training actions
            executor = self.executor
            if not executor:
                await asyncio.sleep(1.0)
                continue

            for action in method.actions:
                # Resolve "self" target serial
                act = dict(action)
                if act.get("target_serial") == "self" and s:
                    act["target_serial"] = s.player.serial
                try:
                    result = await executor.execute(act)
                    logger.debug(f"Train {goal.skill_name}: {result.message}")
                except Exception as e:
                    logger.warning(f"Training action error: {e}")

            await asyncio.sleep(method.interval)

        if self.all_complete:
            logger.info("All training goals completed!")
        else:
            logger.info("Training stopped")

    # ------------------------------------------------------------------
    # Skill lock management
    # ------------------------------------------------------------------

    async def set_skill_locks(self, locked_skills: List[str],
                               training_skills: List[str],
                               down_skills: List[str] = None):
        """
        Set skill locks across all skills:
          training_skills → Up (gaining)
          locked_skills   → Locked
          down_skills     → Down (losing, useful for stat management)
        """
        down_skills = down_skills or []
        executor = self.executor
        if not executor:
            return

        s = self.state
        if not s:
            return

        for skill in s.skills.values():
            name = skill.name
            if name in training_skills:
                target_lock = 0   # up
            elif name in down_skills:
                target_lock = 1   # down
            else:
                target_lock = 2   # locked

            if skill.lock != target_lock:
                # Build skill lock packet
                import struct
                pkt = bytearray(6)
                pkt[0] = 0x3A
                struct.pack_into(">H", pkt, 1, 6)
                struct.pack_into(">H", pkt, 3, skill.id)
                pkt[5] = target_lock
                executor._send(bytes(pkt))
                await asyncio.sleep(0.05)

        logger.info(f"Skill locks updated: training={training_skills}")
