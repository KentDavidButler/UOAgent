"""
Combat Tactics Engine
Rule-based safety layer that runs BEFORE the AI agent is consulted.

The tactics engine handles time-critical survival decisions that the LLM
may be too slow to react to (LLM calls take 0.5–2s; combat ticks every
200–400ms in UO). It short-circuits the normal AI loop when:

  • HP drops below critical threshold → force heal
  • Poisoned → force cure
  • Surrounded by multiple attackers → consider fleeing
  • Out of mana mid-cast → force Meditation
  • War mode not set while being attacked

The engine returns a TacticsDecision which the client uses:
  PASS    → let the AI agent decide normally
  EXECUTE → use the embedded action immediately, skip AI
  WAIT    → throttle AI calls (e.g. mid-cast, after heal, etc.)
"""

import time
import logging
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Dict, List, Optional

from game.state import GameState, Mobile
from game.journal import Journal, JournalCategory

logger = logging.getLogger("uo.tactics")


class TacticsOutcome(Enum):
    PASS    = auto()   # let the AI decide
    EXECUTE = auto()   # use embedded action now
    WAIT    = auto()   # skip this tick entirely


@dataclass
class TacticsDecision:
    outcome: TacticsOutcome
    action:  Optional[Dict[str, Any]] = None
    reason:  str = ""

    @classmethod
    def pass_(cls, reason: str = "") -> "TacticsDecision":
        return cls(TacticsOutcome.PASS, reason=reason)

    @classmethod
    def execute(cls, action: dict, reason: str = "") -> "TacticsDecision":
        return cls(TacticsOutcome.EXECUTE, action=action, reason=reason)

    @classmethod
    def wait(cls, reason: str = "") -> "TacticsDecision":
        return cls(TacticsOutcome.WAIT, reason=reason)


# ---------------------------------------------------------------------------
# Configurable thresholds
# ---------------------------------------------------------------------------

@dataclass
class TacticsConfig:
    # HP thresholds (percentage 0–100)
    critical_hp_pct:   float = 20.0   # force heal at or below this
    low_hp_pct:        float = 40.0   # prefer healing over attacking
    flee_hp_pct:       float = 15.0   # flee if < this and overwhelmed

    # Mana
    low_mana_pct:      float = 15.0   # use Meditation if low
    min_mana_to_cast:  int   = 4      # minimum mana to attempt a spell

    # Combat
    max_attackers_before_flee: int = 3   # flee if > N mobiles attacking
    flee_direction_attempts:   int = 4   # try N directions to run

    # Spell preferences
    prefer_greater_heal:   bool = True   # use GH over Heal when possible
    auto_cure_poison:      bool = True
    auto_war_mode:         bool = True   # enable war mode when attacked
    auto_accept_party:     bool = False  # auto-accept party invites

    # Timing
    heal_cooldown:         float = 2.0   # seconds between forced heals
    cure_cooldown:         float = 3.0   # seconds between forced cures


# ---------------------------------------------------------------------------
# Tactics engine
# ---------------------------------------------------------------------------

class TacticsEngine:
    """
    Evaluates survival-critical conditions each tick and either passes
    control to the AI or injects an immediate action.
    """

    def __init__(self, config: Optional[TacticsConfig] = None,
                 journal: Optional[Journal] = None):
        self.config  = config or TacticsConfig()
        self.journal = journal
        self._last_heal_time:   float = 0.0
        self._last_cure_time:   float = 0.0
        self._last_flee_time:   float = 0.0
        self._cast_in_progress: bool  = False
        self._flee_dirs = ["north", "east", "south", "west",
                           "northeast", "northwest", "southeast", "southwest"]
        self._flee_index = 0

    # ------------------------------------------------------------------
    # Main evaluation
    # ------------------------------------------------------------------

    def evaluate(self, state: GameState) -> TacticsDecision:
        """
        Called each game tick. Returns a TacticsDecision.
        Order matters — higher priority checks come first.
        """
        p = state.player

        # ── 1. Dead → never override, AI handles it ──────────────────
        if p.is_dead:
            return TacticsDecision.pass_("player is dead")

        # ── 2. Target cursor pending → wait for executor to respond ──
        if state.target_id is not None:
            return TacticsDecision.wait("target cursor pending")

        # ── 3. Critical HP → force heal NOW ──────────────────────────
        if p.hits_pct <= self.config.critical_hp_pct:
            result = self._try_heal(state)
            if result:
                return result

        # ── 4. Auto cure poison ───────────────────────────────────────
        if p.is_poisoned and self.config.auto_cure_poison:
            result = self._try_cure(state)
            if result:
                return result

        # ── 5. Enable war mode if under attack ───────────────────────
        if self.config.auto_war_mode and not p.in_war_mode:
            attackers = state.get_attackers()
            if attackers:
                self._log("Enabling war mode (under attack)")
                return TacticsDecision.execute(
                    {"action": "war_mode", "enabled": True},
                    reason="under attack, war mode off"
                )

        # ── 6. Flee if critically low and overwhelmed ─────────────────
        if (p.hits_pct <= self.config.flee_hp_pct and
                len(state.get_attackers()) >= self.config.max_attackers_before_flee):
            result = self._try_flee(state)
            if result:
                return result

        # ── 7. Low mana → Meditation ──────────────────────────────────
        if (p.mana_pct <= self.config.low_mana_pct and
                p.in_war_mode and p.mana > 0):
            skill = self._find_skill(state, "Meditation")
            if skill and skill.get("value", 0) >= 20.0:
                self._log("Low mana, meditating")
                return TacticsDecision.execute(
                    {"action": "use_skill", "skill": "Meditation"},
                    reason="low mana"
                )

        # ── 8. Low HP but not critical → suggest heal ────────────────
        if p.hits_pct <= self.config.low_hp_pct:
            # Don't force heal — let AI know it should prioritise
            # (we pass but the context already highlights this)
            pass

        # ── 9. Auto accept party invite ───────────────────────────────
        if (self.config.auto_accept_party and
                state.party and state.party.pending_invite_from):
            return TacticsDecision.execute(
                {"action": "accept_party_invite"},
                reason="auto-accept party invite"
            )

        return TacticsDecision.pass_("no urgent condition")

    # ------------------------------------------------------------------
    # Healing logic
    # ------------------------------------------------------------------

    def _try_heal(self, state: GameState) -> Optional[TacticsDecision]:
        now = time.time()
        if now - self._last_heal_time < self.config.heal_cooldown:
            return None   # still on cooldown

        p = state.player
        if p.mana < self.config.min_mana_to_cast:
            return None   # not enough mana

        sb = state.spellbook
        player_serial = p.serial

        # Try Greater Heal first if configured
        if self.config.prefer_greater_heal and sb and sb.has_spell(29):  # ID 29 = Greater Heal
            if p.mana >= 11:
                self._last_heal_time = now
                self._log(f"Critical HP ({p.hits_pct:.0f}%) — casting Greater Heal")
                return TacticsDecision.execute(
                    {"action": "cast_spell", "spell": "greater heal",
                     "target_serial": player_serial},
                    reason=f"critical HP {p.hits_pct:.0f}%"
                )

        # Try regular Heal
        if sb and sb.has_spell(4):   # ID 4 = Heal
            if p.mana >= 4:
                self._last_heal_time = now
                self._log(f"Critical HP ({p.hits_pct:.0f}%) — casting Heal")
                return TacticsDecision.execute(
                    {"action": "cast_spell", "spell": "heal",
                     "target_serial": player_serial},
                    reason=f"critical HP {p.hits_pct:.0f}%"
                )

        # Try Chivalry: Close Wounds
        if sb and sb.has_spell(202):
            self._last_heal_time = now
            self._log("Critical HP — casting Close Wounds (Chivalry)")
            return TacticsDecision.execute(
                {"action": "cast_spell", "spell": "close wounds",
                 "target_serial": player_serial},
                reason="critical HP, chivalry heal"
            )

        return None

    # ------------------------------------------------------------------
    # Cure logic
    # ------------------------------------------------------------------

    def _try_cure(self, state: GameState) -> Optional[TacticsDecision]:
        now = time.time()
        if now - self._last_cure_time < self.config.cure_cooldown:
            return None

        p = state.player
        sb = state.spellbook
        if not sb:
            return None

        # Arch Cure (ID 25) or Cure (ID 11)
        for spell_id, name, mana_cost in [(25, "arch cure", 11), (11, "cure", 6)]:
            if sb.has_spell(spell_id) and p.mana >= mana_cost:
                self._last_cure_time = now
                self._log("Poisoned — casting cure")
                return TacticsDecision.execute(
                    {"action": "cast_spell", "spell": name,
                     "target_serial": p.serial},
                    reason="poisoned"
                )

        # Necromancy: Poison Strike doesn't cure — skip
        # Chivalry: Cleanse By Fire (ID 201)
        if sb.has_spell(201) and p.mana >= 4:
            self._last_cure_time = now
            return TacticsDecision.execute(
                {"action": "cast_spell", "spell": "cleanse by fire",
                 "target_serial": p.serial},
                reason="poisoned, chivalry cure"
            )

        return None

    # ------------------------------------------------------------------
    # Flee logic
    # ------------------------------------------------------------------

    def _try_flee(self, state: GameState) -> Optional[TacticsDecision]:
        now = time.time()
        if now - self._last_flee_time < 0.5:
            return None

        # Pick a direction away from nearest attacker
        attackers = state.get_attackers()
        if not attackers:
            return None

        closest = min(attackers,
                      key=lambda m: m.distance_to(state.player.x, state.player.y))
        dx = state.player.x - closest.x
        dy = state.player.y - closest.y

        # Choose direction opposite to attacker
        if abs(dx) >= abs(dy):
            flee_dir = "east" if dx > 0 else "west"
        else:
            flee_dir = "south" if dy > 0 else "north"

        self._last_flee_time = now
        self._log(f"Fleeing {flee_dir} (HP {state.player.hits_pct:.0f}%, "
                  f"{len(attackers)} attackers)")
        return TacticsDecision.execute(
            {"action": "run", "direction": flee_dir},
            reason=f"critically low HP, {len(attackers)} attackers"
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _find_skill(state: GameState, name: str) -> Optional[dict]:
        nl = name.lower()
        for s in state.skill_summary():
            if s["name"].lower() == nl:
                return s
        return None

    def _log(self, msg: str):
        logger.info(f"[Tactics] {msg}")
        if self.journal:
            self.journal.add(JournalCategory.COMBAT, f"[Tactics] {msg}")

    # ------------------------------------------------------------------
    # Priority target selection
    # ------------------------------------------------------------------

    def pick_attack_target(self, state: GameState) -> Optional[Mobile]:
        """
        Select the best target to attack using priority rules:
          1. Already-attacking mobs (they started it)
          2. Murderers (red) within range
          3. Criminals (grey) within range
          4. Enemies (orange) within range
          5. Nearest evil mobile otherwise
        """
        mobs = state.get_nearby_mobiles(radius=10)

        def priority(m: Mobile) -> int:
            if m.is_dead: return 99
            if m.is_attacking_player: return 0
            if m.notoriety == 6: return 1   # murderer
            if m.notoriety == 4: return 2   # criminal
            if m.notoriety == 5: return 3   # enemy
            if m.notoriety == 3: return 10  # neutral
            return 50

        candidates = [m for m in mobs
                      if not m.is_dead and m.alignment in ("evil",)
                      or m.is_attacking_player]
        if not candidates:
            return None

        candidates.sort(key=priority)
        return candidates[0] if candidates else None

    def should_heal_party_member(self, state: GameState) -> Optional[int]:
        """
        Returns serial of lowest-HP party member who needs healing, or None.
        Requires state.party to be populated.
        """
        if not hasattr(state, 'party') or not state.party:
            return None
        threshold = 50.0
        worst = None
        worst_pct = threshold
        for m in state.party.members.values():
            if m.hits_pct < worst_pct:
                worst_pct = m.hits_pct
                worst = m.serial
        return worst
