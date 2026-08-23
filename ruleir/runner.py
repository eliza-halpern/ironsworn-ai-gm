"""
ruleir.runner — executes a move end to end.

This is the piece that makes the IR live. It replaces roughly 590 lines of
per-move Python in agent/graph.py: apply_pay_the_price, trigger_suffer_move,
process_suffer_chain, handle_progress_effects, apply_critical_progress_effects
and apply_resource_updates all become one loop over declarative effects.

A move runs in a fixed order:

    1. setup effects          (Enter the Fray creating a foe track)
    2. pick the roll option   (player choice, or highest/lowest of the options)
    3. resolve                (ResolutionEngine, via the move's profile)
    4. outcome effects        (the tier's effects, choices included)
    5. always effects         (applied whatever the result)
    6. settle grants          (spend a fleeting bonus; fire its on_hit/on_miss)

Nothing here is Ironsworn-specific. Which stat a move rolls, what a weak hit
costs, and whether a miss chains into another move are all read from the IR.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ruleir.effects import EffectInterpreter, EffectLog, PendingChoice
from ruleir.engine import BurnOption, Resolution, ResolutionEngine
from ruleir.schema import Move, RuleIR
from ruleir.sheet import Sheet

__all__ = ["MoveResult", "MoveRunner", "MoveError", "MoveNotAvailable"]


class MoveError(ValueError):
    """Raised when a move cannot be run as defined."""


class MoveNotAvailable(MoveError):
    """
    Raised when a move's precondition does not hold — Strike without
    initiative, End the Fight with no foe.

    Distinct from MoveError because this is a legal game state the agent should
    recover from by suggesting a different move, not a defect in the IR.
    """

    def __init__(self, move_id: str, reason: str):
        self.move_id, self.reason = move_id, reason
        super().__init__(f"{move_id}: {reason}")


@dataclass
class MoveResult:
    """Everything one move did, in a form the UI and the harness can both read."""

    move_id: str
    name: str
    tier: Optional[str] = None
    resolution: Optional[Resolution] = None
    stat_used: Optional[str] = None
    adds: int = 0
    logs: List[EffectLog] = field(default_factory=list)
    outcome_id: Optional[str] = None      # which outcome rule fired, when rules are used
    burn: Optional[BurnOption] = None
    chained: List["MoveResult"] = field(default_factory=list)

    @property
    def is_hit(self) -> bool:
        return self.tier in ("strong_hit", "weak_hit")

    def flatten(self) -> List[EffectLog]:
        """This move's logs plus every chained move's, in order."""
        out = list(self.logs)
        for child in self.chained:
            out.extend(child.flatten())
        return out


class MoveRunner:
    """
    Runs moves against a Sheet.

    *chooser* resolves `choose` effects and, when a move offers several roll
    options under `player_choice`, picks which one to roll. *on_burn* is offered
    a BurnOption when burning momentum would change the result.
    """

    MAX_DEPTH = 6

    def __init__(self, ir: RuleIR, sheet: Sheet, rng: Optional[random.Random] = None,
                 chooser: Optional[Callable[[PendingChoice], List[int]]] = None,
                 on_burn: Optional[Callable[[BurnOption], bool]] = None,
                 party=None, actor: Optional[str] = None):
        self.ir = ir
        self.sheet = sheet
        self.rng = rng or random.Random()
        self.engine = ResolutionEngine(ir, self.rng)
        self.chooser = chooser
        self.on_burn = on_burn
        self.party = party
        self.actor = actor
        self._interp = EffectInterpreter(
            ir, self.rng, chooser=chooser,
            invoke_move=lambda mid, args, depth: self._invoke(mid, args, depth),
            party=party, actor=actor,
        )
        self._chain: List[MoveResult] = []

    # ── entry point ─────────────────────────────────────────────────

    def run(self, move_id: str, context: Optional[Dict[str, Any]] = None,
            depth: int = 0) -> MoveResult:
        if depth > self.MAX_DEPTH:
            raise MoveError(f"move chain exceeded depth {self.MAX_DEPTH}")

        move = self.ir.move(move_id)
        if move is None:
            raise MoveError(f"unknown move {move_id!r}")

        ctx = dict(context or {})
        # "Once per fight" (Turn the Tide, SRD:1416).
        if move.once_per:
            key = f"{move.id}@{move.once_per}"
            if key in self.sheet.used_once:
                label = move.once_per_label or move.once_per
                raise MoveNotAvailable(
                    move.id, f"{move.name} can only be used once per {label}.")
        if move.requires:
            scope = {**self.sheet.eval_context(), **ctx,
                     "has_combat_track": self.sheet.get_track("combat") is not None,
                     "has_journey_track": self.sheet.get_track("journey") is not None,
                     "has_vow_track": self.sheet.get_track("vow") is not None}
            if not self.engine.expr.eval_bool(move.requires, scope):
                raise MoveNotAvailable(
                    move.id, move.requires_text or f"requires: {move.requires}")

        result = MoveResult(move_id=move.id, name=move.name)

        outer, self._chain = self._chain, []
        try:
            if move.once_per:
                self.sheet.used_once.add(f"{move.id}@{move.once_per}")
            result.logs.extend(self._interp.apply(move.setup, self.sheet, ctx, depth))

            if move.resolution:
                self._resolve(move, result, ctx, depth)
            result.logs.extend(self._interp.apply(move.always, self.sheet, ctx, depth))
        finally:
            result.chained, self._chain = self._chain, outer

        return result

    # ── resolution ──────────────────────────────────────────────────

    def _resolve(self, move: Move, result: MoveResult, ctx: Dict[str, Any], depth: int) -> None:
        profile = self.ir.profile(move.resolution)
        if profile is None:
            raise MoveError(f"move {move.id!r} references unknown profile {move.resolution!r}")

        stat_name, stat_value = self._pick_roll_option(move, ctx)
        result.stat_used = stat_name

        # Fleeting bonuses are spent here, and their conditional effects settle
        # once the tier is known.
        spent = [g for g in self.sheet.grants if g.applies(move.id)]
        adds = int(ctx.get("adds", 0)) + self.sheet.consume_grants(move.id) \
            + self.sheet.asset_bonus(move.id)

        # Conditional trigger bonuses — "+1 if you share a bond" and friends.
        # Where `when` is present the bonus applies automatically; where it is
        # absent the condition is fictional and the bonus is offered, so a
        # player or GM confirms rather than the engine guessing.
        for bonus in move.trigger.bonuses:
            if bonus.applies_to and stat_name not in bonus.applies_to:
                continue
            if bonus.when:
                # The guard must see the call context, not just the sheet:
                # "add +1 if you share a bond with *them*" needs to know who
                # `them` is. Defaults keep an absent target falsy rather than
                # raising.
                scope = {"target_name": "", **self.sheet.eval_context(), **ctx}
                if self.engine.expr.eval_bool(bonus.when, scope):
                    adds += bonus.adds
                    result.logs.append(EffectLog(
                        op="bonus", target=move.id, delta=bonus.adds,
                        message=f"+{bonus.adds}: {bonus.text or bonus.when}"))
            elif ctx.get(f"bonus_{bonus.text[:20]}") or ctx.get("apply_bonuses"):
                adds += bonus.adds
                result.logs.append(EffectLog(
                    op="bonus", target=move.id, delta=bonus.adds,
                    message=f"+{bonus.adds}: {bonus.text}"))
            elif self.chooser is not None:
                choice = PendingChoice(
                    prompt=f"{bonus.text or 'Conditional bonus'} (+{bonus.adds})?",
                    options=["Yes", "No"], source=move.id)
                if (self.chooser(choice) or [1])[0] == 0:
                    adds += bonus.adds
                    result.logs.append(EffectLog(
                        op="bonus", target=move.id, delta=bonus.adds,
                        message=f"+{bonus.adds}: {bonus.text}"))
        result.adds = adds

        roll_ctx = {
            **self.sheet.eval_context(),
            # Declared axes default to their first value unless the caller sets one.
            **{axis: values[0] for axis, values in self.ir.sheet.axes.items() if values},
            **ctx,
            "stat": stat_value,
            "adds": adds,
            "progress": self._progress_for(move),
        }
        result.resolution = self.engine.resolve(profile, roll_ctx)
        result.tier = result.resolution.tier
        # Companion Endure Harm keys a rule on "a miss with a 1 on your action
        # die" (SRD:1663), which needs the raw die, not the score.
        roll_ctx["action_die"] = (result.resolution.rolls[0].total
                                  if result.resolution.rolls else 0)

        # A reroll is offered before burn: both change the result after the
        # fact, and the book lets the player see the roll first.
        if move.reroll is not None and self.chooser is not None:
            scope = {"target_name": "", **self.sheet.eval_context(), **ctx}
            available = (not move.reroll.when
                         or self.engine.expr.eval_bool(move.reroll.when, scope))
            if available:
                prompt = PendingChoice(
                    prompt=move.reroll.text or "Reroll?",
                    options=["Reroll", "Keep the result"], source=move.id)
                if (self.chooser(prompt) or [1])[0] == 0:
                    before = result.resolution.tier
                    result.resolution = self.engine.reroll(
                        profile, result.resolution, roll_ctx, move.reroll.scope)
                    result.tier = result.resolution.tier
                    result.logs.append(EffectLog(
                        op="reroll", target=move.id,
                        message=f"Rerolled: {before} -> {result.tier}"))

        # Momentum burn is offered, never applied silently (SRD:201).
        if profile.allow_momentum_burn and self.on_burn is not None:
            option = self.engine.burn_option(
                profile, result.resolution, self.sheet.get("momentum"),
                self.sheet.resource_reset("momentum"), roll_ctx)
            result.burn = option
            if option.available and self.on_burn(option):
                result.tier = option.would_become
                self.sheet.set_resource("momentum", option.reset_to)
                result.logs.append(EffectLog(
                    op="burn_momentum", target="momentum", value=option.reset_to,
                    message=f"Burned momentum: {result.resolution.tier} -> "
                            f"{option.would_become}, momentum reset to {option.reset_to}"))

        for cue in result.resolution.cues:
            result.logs.append(EffectLog(op="cue", message=cue))

        outcome = self._select_outcome(move, result, roll_ctx)
        if outcome:
            result.logs.extend(self._interp.apply(outcome.effects, self.sheet, ctx, depth))

        for grant in spent:
            conditional = grant.on_hit if result.is_hit else grant.on_miss
            if conditional:
                result.logs.extend(self._interp.apply(conditional, self.sheet, ctx, depth))

    def _select_outcome(self, move: Move, result: MoveResult, roll_ctx: Dict[str, Any]):
        """
        Choose which outcome applies.

        `outcome_rules` are tested in order against the full resolution context,
        so a system whose result depends on more than the tier — Blades reads
        both tier and position — can express it. Falls back to the tier-keyed
        dict, which is what every single-axis system uses.
        """
        if move.outcome_rules:
            scope = dict(roll_ctx,
                         tier=result.tier,
                         score=result.resolution.score if result.resolution else 0,
                         dice=result.resolution.dice if result.resolution else [],
                         modifiers=result.resolution.modifiers if result.resolution else [])
            for rule in move.outcome_rules:
                if self.engine.expr.eval_bool(rule.when, scope):
                    result.outcome_id = rule.id or rule.when
                    return rule
            return None
        return move.outcomes.get(result.tier)

    def _pick_roll_option(self, move: Move, ctx: Dict[str, Any]):
        """Choose which stat or track the move rolls, per its trigger method."""
        options = move.trigger.roll_options
        if not options:
            return None, 0

        def value_of(option) -> int:
            if option.using == "stat" and option.stat:
                return self.sheet.get(option.stat)
            if option.using == "resource" and option.resource:
                return self.sheet.get(option.resource)
            if option.using == "asset":
                companion = self.sheet.get_companion()
                return companion.health if companion else 0
            if option.using == "progress":
                return self._progress_for(move)
            return 0

        def name_of(option) -> str:
            return option.stat or option.resource or option.using

        # An explicit choice from the caller wins.
        wanted = ctx.get("stat") if isinstance(ctx.get("stat"), str) else ctx.get("roll_option")
        if wanted:
            match = next((o for o in options if name_of(o) == wanted), None)
            if match is None:
                raise MoveError(f"{move.id!r} cannot roll {wanted!r}; "
                                f"options are {[name_of(o) for o in options]}")
            return name_of(match), value_of(match)

        if move.trigger.method == "highest":
            best = max(options, key=value_of)
            return name_of(best), value_of(best)
        if move.trigger.method == "lowest":
            worst = min(options, key=value_of)
            return name_of(worst), value_of(worst)

        if len(options) == 1:
            return name_of(options[0]), value_of(options[0])

        if self.chooser is not None:
            choice = PendingChoice(
                prompt=f"{move.name}: which approach?",
                options=[o.text or name_of(o) for o in options], source=move.id)
            picked = self.chooser(choice)
            index = picked[0] if isinstance(picked, list) else int(picked)
            if not 0 <= index < len(options):
                raise MoveError(f"roll-option index {index} out of range for {move.id!r}")
            return name_of(options[index]), value_of(options[index])

        # No chooser: take the strongest option rather than failing outright.
        best = max(options, key=value_of)
        return name_of(best), value_of(best)

    def _progress_for(self, move: Move) -> int:
        for option in move.trigger.roll_options:
            if option.using == "progress" and option.track_type:
                track = self.sheet.get_track(option.track_type)
                return track.progress_score if track else 0
        return 0

    # ── chaining ────────────────────────────────────────────────────

    def _invoke(self, move_id: Optional[str], args: Dict[str, Any],
                depth: int) -> List[EffectLog]:
        """
        Run a nested move for an `invoke_move` effect, recording it as a child.

        When the effect is a player-choice invocation — Ironsworn's "make another
        move now (not a progress move)" — the target is picked here from the
        currently legal moves, minus any excluded resolution profile.
        """
        logs: List[EffectLog] = []
        args = dict(args)
        player_choice = args.pop("_player_choice", False)
        excluded = set(args.pop("_exclude_resolution", []) or [])
        adds = args.pop("_adds", 0)
        on_hit = args.pop("_on_hit", []) or []
        on_miss = args.pop("_on_miss", []) or []

        if player_choice:
            options = [m for m in self.ir.moves
                       if not m.reactive
                       and m.resolution
                       and m.resolution not in excluded
                       and self._is_available(m)]
            if not options:
                return [EffectLog(op="invoke_move",
                                  message="no legal move available to make now")]
            if self.chooser is None:
                return [EffectLog(op="invoke_move",
                                  message="a move choice is required but no chooser is wired")]
            choice = PendingChoice(prompt="Make another move now.",
                                   options=[m.name for m in options])
            picked = self.chooser(choice)
            index = picked[0] if isinstance(picked, list) else int(picked)
            if not 0 <= index < len(options):
                raise MoveError(f"move-choice index {index} out of range")
            move_id = options[index].id
            logs.append(EffectLog(op="invoke_move", target=move_id,
                                  message=f"Make another move now: {options[index].name}"))

        if adds:
            args["adds"] = int(args.get("adds", 0)) + int(adds)

        child = self.run(move_id, args, depth=depth)
        self._chain.append(child)

        conditional = on_hit if child.is_hit else on_miss
        if conditional:
            logs.extend(self._interp.apply(conditional, self.sheet, {}, depth))
        return logs

    def _is_available(self, move) -> bool:
        if not move.requires:
            return True
        scope = {**self.sheet.eval_context(),
                 "has_combat_track": self.sheet.get_track("combat") is not None,
                 "has_journey_track": self.sheet.get_track("journey") is not None,
                 "has_vow_track": self.sheet.get_track("vow") is not None}
        try:
            return self.engine.expr.eval_bool(move.requires, scope)
        except Exception:
            return True
