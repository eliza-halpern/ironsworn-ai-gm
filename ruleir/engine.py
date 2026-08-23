"""
ruleir.engine — generic resolution driven by ResolutionProfiles.

Replaces the hardcoded ``1d6 + stat vs 2d10`` in game/mechanics.py. Nothing here
knows what Ironsworn is; the dice, the outcome tiers, and the match rule all come
from the IR.

Three corrections from the conformance audit land here:

  D-001  No momentum is paid by outcome tier. The old engine granted +2/-1 on
         every action roll, which is not an Ironsworn rule — momentum comes from
         individual move outcomes (SRD:184). This module returns a tier and
         nothing else; effects are the movesʼ business.
  D-002  A match is a narrative cue, not a mechanical amplifier (SRD:157).
  D-007  Negative momentum equal to the action die cancels it (SRD:222), and the
         exact-odds enumeration accounts for it.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ruleir.expr import ExpressionEvaluator, Roll
from ruleir.schema import ResolutionProfile, RuleIR

__all__ = ["Resolution", "BurnOption", "ResolutionEngine"]


@dataclass
class Resolution:
    """The outcome of one roll: which tier, what was rolled, and why."""

    tier: str
    score: int
    challenge: List[int]
    dice: List[int] = field(default_factory=list)   # the pool, for set-based rules
    rolls: List[Roll] = field(default_factory=list)
    modifiers: List[str] = field(default_factory=list)   # e.g. ["match"]
    cues: List[str] = field(default_factory=list)        # narrative prompts
    formula: str = ""
    action_die_cancelled: bool = False

    @property
    def matched(self) -> bool:
        return "match" in self.modifiers


@dataclass
class BurnOption:
    """
    What burning momentum would achieve on this roll (SRD:201).

    Offered to the player rather than applied — burning is always optional, and
    saving momentum for a more crucial moment is a real choice.
    """

    available: bool
    would_become: Optional[str] = None
    momentum: int = 0
    reset_to: int = 0
    cancels: List[int] = field(default_factory=list)


class ResolutionEngine:
    """Executes ResolutionProfiles. Stateless apart from its RNG."""

    def __init__(self, ir: RuleIR, rng: Optional[random.Random] = None):
        self.ir = ir
        self.rng = rng or random.Random()
        self.expr = ExpressionEvaluator(self.rng)

    # ── core resolution ─────────────────────────────────────────────

    def resolve(self, profile: ResolutionProfile, context: Dict[str, Any],
                pinned_score: Optional[List[int]] = None,
                pinned_challenge: Optional[List[int]] = None) -> Resolution:
        ctx = dict(context)
        ctx.setdefault("adds", 0)
        ctx.setdefault("stat", 0)
        ctx.setdefault("momentum", 0)

        rolls: List[Roll] = []
        cancelled = False
        dice: List[int] = []

        # A pool is rolled once and exposed to every later expression as `dice`,
        # so a rule can be a predicate over the set rather than over a total.
        if profile.pool:
            pool_result = self.expr.evaluate(profile.pool, ctx)
            dice = list(pool_result.value) if isinstance(pool_result.value, (list, tuple)) else []
            rolls.extend(pool_result.rolls)
            ctx["dice"] = dice

        # Score. Negative momentum matching the action die cancels it (SRD:222).
        if profile.negative_momentum_cancels_die and pinned_score is None:
            score, score_rolls, cancelled = self._score_with_momentum_rule(profile, ctx)
        else:
            result = self.expr.evaluate(profile.score, ctx, pinned=pinned_score)
            score, score_rolls = int(result.value), result.rolls
        rolls.extend(score_rolls)

        # Challenge dice.
        challenge: List[int] = []
        for i, die_expr in enumerate(profile.challenge):
            pin = [pinned_challenge[i]] if pinned_challenge is not None else None
            result = self.expr.evaluate(die_expr, ctx, pinned=pin)
            challenge.append(int(result.value))
            rolls.extend(result.rolls)

        tier = self._classify(profile, score, challenge, ctx)
        modifiers, cues, tier = self._apply_modifiers(profile, tier, score, challenge, ctx)

        return Resolution(
            tier=tier, score=score, challenge=challenge, dice=dice, rolls=rolls,
            modifiers=modifiers, cues=cues, action_die_cancelled=cancelled,
            formula=self._formula(profile, score, challenge, ctx, cancelled),
        )

    def _score_with_momentum_rule(self, profile: ResolutionProfile, ctx: Dict[str, Any]):
        """
        SRD:222 — when momentum is below 0 and equals the action die, the action
        die is cancelled; the score is stat + adds alone.
        """
        terms = self.expr.dice_terms(profile.score)
        if not terms:
            result = self.expr.evaluate(profile.score, ctx)
            return int(result.value), result.rolls, False

        count, sides = terms[0]
        action_die = sum(self.rng.randint(1, sides) for _ in range(count))
        momentum = int(ctx.get("momentum", 0) or 0)
        cancelled = momentum < 0 and abs(momentum) == action_die

        effective = 0 if cancelled else action_die
        result = self.expr.evaluate(profile.score, ctx, pinned=[effective])
        rolls = [Roll(notation=f"{count}d{sides}", dice=[action_die],
                      kept=[] if cancelled else [action_die],
                      total=0 if cancelled else action_die)]
        return int(result.value), rolls, cancelled

    def _classify(self, profile: ResolutionProfile, score: int,
                  challenge: List[int], ctx: Dict[str, Any]) -> str:
        scope = dict(ctx, score=score, c=challenge, dice=ctx.get("dice", []))
        for tier in profile.tiers:
            if self.expr.eval_bool(tier.when, scope):
                return tier.id
        return profile.tiers[-1].id if profile.tiers else "miss"

    def _apply_modifiers(self, profile: ResolutionProfile, tier: str, score: int,
                         challenge: List[int], ctx: Dict[str, Any]):
        scope = dict(ctx, score=score, c=challenge, dice=ctx.get("dice", []))
        modifiers: List[str] = []
        cues: List[str] = []
        for mod in profile.modifiers:
            if self.expr.eval_bool(mod.when, scope):
                modifiers.append(mod.id)
                if mod.cue:
                    cues.append(mod.cue)
                # Ironsworn leaves `promotes` empty: a match changes the story,
                # not the mechanics (D-002).
                if tier in mod.promotes:
                    tier = mod.promotes[tier]
        return modifiers, cues, tier

    def _formula(self, profile, score, challenge, ctx, cancelled) -> str:
        parts = f"score {score}"
        if cancelled:
            parts += " (action die cancelled by negative momentum)"
        return f"{parts} vs {', '.join(map(str, challenge))}"

    # ── momentum burn (SRD:201) ─────────────────────────────────────

    def burn_option(self, profile: ResolutionProfile, resolution: Resolution,
                    momentum: int, reset_to: int, ctx: Dict[str, Any]) -> BurnOption:
        """
        What burning would do to this result. Burning cancels any challenge die
        strictly below the momentum value, then resets momentum.
        """
        if not profile.allow_momentum_burn or momentum <= 0:
            return BurnOption(available=False)

        cancels = [d for d in resolution.challenge if d < momentum]
        if not cancels:
            return BurnOption(available=False)

        # A cancelled die can no longer beat the score.
        survivors = [d if d >= momentum else -1 for d in resolution.challenge]
        new_tier = self._classify(profile, resolution.score, survivors, ctx)
        if new_tier == resolution.tier:
            return BurnOption(available=False)

        return BurnOption(available=True, would_become=new_tier, momentum=momentum,
                          reset_to=reset_to, cancels=cancels)

    def reroll(self, profile: ResolutionProfile, resolution: Resolution,
               context: Dict[str, Any], scope: str = "any") -> Resolution:
        """
        Roll again and reclassify, keeping the parts the scope excludes.

        The new result stands whether or not it is better — the book offers a
        reroll, not a best-of-two.
        """
        ctx = dict(context)
        fresh = self.resolve(profile, ctx)
        if scope == "action":
            return self._rebuild(profile, ctx, fresh.score, resolution.challenge,
                                 fresh.rolls + resolution.rolls[1:])
        if scope == "challenge":
            return self._rebuild(profile, ctx, resolution.score, fresh.challenge,
                                 resolution.rolls[:1] + fresh.rolls)
        return fresh

    def _rebuild(self, profile, ctx, score, challenge, rolls) -> Resolution:
        tier = self._classify(profile, score, challenge, ctx)
        modifiers, cues, tier = self._apply_modifiers(profile, tier, score, challenge, ctx)
        return Resolution(tier=tier, score=score, challenge=list(challenge),
                          dice=ctx.get("dice", []), rolls=rolls,
                          modifiers=modifiers, cues=cues,
                          formula=self._formula(profile, score, challenge, ctx, False))

    # ── exact probability ───────────────────────────────────────────

    def odds(self, profile: ResolutionProfile, context: Dict[str, Any]) -> Dict[str, float]:
        """
        Exact outcome probabilities by enumerating the whole dice space.

        Generic over any profile: the score and challenge expressions are
        inspected for their dice, and every combination is evaluated with the
        real tier logic. For Ironsworn's action roll that is 6 x 10 x 10 = 600
        combinations, reproducing the old hand-written enumeration exactly.
        """
        ctx = dict(context)
        ctx.setdefault("adds", 0)
        ctx.setdefault("stat", 0)
        momentum = int(ctx.get("momentum", 0) or 0)

        score_terms = self.expr.dice_terms(profile.score)
        challenge_terms = [self.expr.dice_terms(c) for c in profile.challenge]

        score_space = [self._term_space(t) for t in score_terms]
        challenge_space = [self._term_space(t[0]) if t else [0] for t in challenge_terms]

        counts: Dict[str, int] = {}
        total = 0
        for score_dice in itertools.product(*score_space) if score_space else [()]:
            pinned = list(score_dice)
            if profile.negative_momentum_cancels_die and pinned and momentum < 0:
                if abs(momentum) == pinned[0]:
                    pinned[0] = 0
            score = int(self.expr.evaluate(profile.score, ctx, pinned=pinned).value)
            for challenge in itertools.product(*challenge_space):
                tier = self._classify(profile, score, list(challenge), ctx)
                _, _, tier = self._apply_modifiers(profile, tier, score, list(challenge), ctx)
                counts[tier] = counts.get(tier, 0) + 1
                total += 1

        tier_ids = [t.id for t in profile.tiers]
        for mod in profile.modifiers:
            tier_ids.extend(mod.promotes.values())
        return {tid: counts.get(tid, 0) / total for tid in dict.fromkeys(tier_ids)}

    @staticmethod
    def _term_space(term) -> List[int]:
        """Every total a (count, sides) dice term can produce."""
        count, sides = term
        if count == 1:
            return list(range(1, sides + 1))
        return list(range(count, count * sides + 1))
