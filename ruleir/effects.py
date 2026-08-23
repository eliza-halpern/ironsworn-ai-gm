"""
ruleir.effects — interprets the IR's nine effect ops against a Sheet.

Replaces trigger_suffer_move, handle_progress_effects and apply_pay_the_price
in agent/graph.py: roughly 600 lines of per-move Python branching become data
plus this one interpreter.

The op set is deliberately closed. A closed vocabulary is what makes an IR
diffable (two encodings can be compared op by op) and safe (nothing executes
except these), and it is what an extractor has to aim at.

`choose` is the interesting one. The book's "choose one" outcomes are player
decisions (SRD:921, SRD:955, SRD:1354), and the old engine auto-resolved them —
Enter the Fray silently took +2 momentum and discarded the initiative option.
Here a choice suspends the effect run and hands control to a chooser, which the
orchestrator wires to a human-in-the-loop interrupt.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ruleir.expr import ExpressionEvaluator
from ruleir.schema import (
    AddConditionEffect, AddItemEffect, AdjustEffect, ChooseEffect, ClearProgressEffect,
    GrantOptionEffect, InvokeMoveEffect, MarkProgressEffect, RemoveConditionEffect,
    RemoveItemEffect, RollTableEffect, RuleIR, SetEffect,
)
from ruleir.sheet import Grant, Item, Sheet

__all__ = ["EffectLog", "PendingChoice", "EffectInterpreter", "EffectError"]


class EffectError(ValueError):
    """Raised when an effect references something the system does not define."""


@dataclass
class EffectLog:
    """
    One applied effect, in a form both a player and a diff can read.

    The harness compares these sequences between two engines, so the fields are
    the semantic content of the change, not its prose.
    """

    op: str
    target: Optional[str] = None
    delta: Optional[int] = None
    value: Any = None
    message: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)

    def key(self) -> tuple:
        """Comparable identity, ignoring prose. Used by the equivalence harness."""
        return (self.op, self.target, self.delta, self.value)


@dataclass
class PendingChoice:
    """A decision the player must make before the effect run can continue."""

    prompt: str
    options: List[str]
    count: int = 1
    source: Optional[str] = None


class EffectInterpreter:
    """
    Applies effects to a Sheet.

    *chooser* resolves `choose` ops; it receives a PendingChoice and returns the
    indices selected. *invoke_move* runs a nested move for `invoke_move` ops and
    is called as ``invoke_move(move_id, args, depth)`` — the depth is passed so a
    move runner can propagate it back into ``apply()``. Without that, a move that
    invokes itself (a suffer chain, say) escapes the recursion guard entirely.
    Both are injected so this module stays independent of the orchestrator.
    """

    MAX_DEPTH = 8

    def __init__(self, ir: RuleIR, rng: Optional[random.Random] = None,
                 chooser: Optional[Callable[[PendingChoice], List[int]]] = None,
                 invoke_move: Optional[Callable[[str, Dict[str, Any], int], List[EffectLog]]] = None):
        self.ir = ir
        self.rng = rng or random.Random()
        self.expr = ExpressionEvaluator(self.rng)
        self.chooser = chooser or self._default_chooser
        self.invoke_move = invoke_move

    @staticmethod
    def _default_chooser(choice: PendingChoice) -> List[int]:
        raise EffectError(
            f"a choice needs a chooser: {choice.prompt!r} "
            f"({len(choice.options)} options). Wire one to the HITL interrupt."
        )

    # ── entry point ─────────────────────────────────────────────────

    def apply(self, effects: List[Any], sheet: Sheet,
              context: Optional[Dict[str, Any]] = None, depth: int = 0) -> List[EffectLog]:
        if depth > self.MAX_DEPTH:
            raise EffectError(f"effect chain exceeded depth {self.MAX_DEPTH}")

        logs: List[EffectLog] = []
        for effect in effects:
            if not self._guard_passes(effect, sheet, context):
                continue
            logs.extend(self._apply_one(effect, sheet, context or {}, depth))
        return logs

    def _guard_passes(self, effect, sheet: Sheet, context) -> bool:
        when = getattr(effect, "when", None)
        if not when:
            return True
        return self.expr.eval_bool(when, self._scope(sheet, context))

    def _scope(self, sheet: Sheet, context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """
        The names an expression can see: stats, resources, flags, conditions,
        and the schema's derived values — Ironsworn's `harm` among them, which
        Strike's "harm + 1" depends on.
        """
        scope = sheet.eval_context()
        scope.update(context or {})
        return scope

    def _amount(self, value, sheet: Sheet, context) -> int:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return value
        return int(self.expr.eval_int(str(value), self._scope(sheet, context)).value)

    # ── the nine ops ────────────────────────────────────────────────

    def _apply_one(self, effect, sheet: Sheet, context: Dict[str, Any], depth: int) -> List[EffectLog]:
        handler = self._HANDLERS.get(type(effect))
        if handler is None:
            raise EffectError(f"no handler for effect {type(effect).__name__}")
        return handler(self, effect, sheet, context, depth)

    def _adjust(self, e: AdjustEffect, sheet, context, depth) -> List[EffectLog]:
        delta = self._amount(e.value, sheet, context)

        if e.scope == "companion":
            companion = sheet.get_companion(context.get("companion"))
            if companion is None:
                return [EffectLog(op="adjust", target="companion",
                                  message="no companion to affect")]
            before = companion.health or 0
            after = sheet.adjust_companion_health(companion.name, delta)
            return [EffectLog(op="adjust", target=companion.name, delta=after - before,
                              value=after,
                              message=f"{companion.name} health {after - before:+d} -> "
                                      f"{after}/{companion.max_health}",
                              detail={"scope": "companion"})]

        before = sheet.get(e.target)
        after, bounded = sheet.adjust(e.target, delta)
        logs = [EffectLog(op="adjust", target=e.target, delta=after - before,
                          value=after,
                          message=f"{e.target} {after - before:+d} -> {after}")]

        # A resource reaching either bound may trigger a move rather than
        # silently clamping: Ironsworn's Face a Setback at minimum momentum
        # (SRD:226), Blades' trauma at maximum stress.
        if bounded:
            rd = next((r for r in sheet.schema.resources if r.id == e.target), None)
            if rd:
                hook = rd.on_underflow_move if delta < 0 else rd.on_overflow_move
                if hook and self.invoke_move:
                    edge = "minimum" if delta < 0 else "maximum"
                    logs.append(EffectLog(op="bound", target=e.target,
                                          message=f"{e.target} reached its {edge}"))
                    if delta > 0 and rd.overflow_reset is not None:
                        sheet.set_resource(e.target, rd.overflow_reset)
                    logs.extend(self.invoke_move(hook, {"amount": abs(delta)}, depth + 1))

        logs.extend(self._auto_conditions(sheet))
        return logs

    def _set(self, e: SetEffect, sheet, context, depth) -> List[EffectLog]:
        if e.target in sheet.flags or e.target not in sheet.resources:
            value = e.value
            if isinstance(value, str) and value not in ("true", "false"):
                try:
                    value = self.expr.evaluate(value, self._scope(sheet, context)).value
                except Exception:
                    pass
            elif value == "true":
                value = True
            elif value == "false":
                value = False
            sheet.set_flag(e.target, value)
            return [EffectLog(op="set", target=e.target, value=value,
                              message=f"{e.target} = {value}")]

        value = self._amount(e.value, sheet, context)
        after = sheet.set_resource(e.target, value)
        return [EffectLog(op="set", target=e.target, value=after,
                          message=f"{e.target} = {after}")]

    def _add_condition(self, e: AddConditionEffect, sheet, context, depth) -> List[EffectLog]:
        before = set(sheet.conditions)
        changed = sheet.add_condition(e.condition)
        gained = sorted(set(sheet.conditions) - before)
        if not changed:
            return []
        return [EffectLog(op="add_condition", target=c, value=True,
                          message=f"gained condition: {c}") for c in gained]

    def _remove_condition(self, e: RemoveConditionEffect, sheet, context, depth) -> List[EffectLog]:
        if sheet.remove_condition(e.condition):
            return [EffectLog(op="remove_condition", target=e.condition, value=False,
                              message=f"cleared condition: {e.condition}")]
        return []

    def _mark_progress(self, e: MarkProgressEffect, sheet, context, depth) -> List[EffectLog]:
        track = sheet.get_track(e.track_type, e.track)
        if track is None:
            return [EffectLog(op="mark_progress", target=e.track_type,
                              message=f"no active {e.track_type} track")]

        rank = self.ir.rank(track.rank)
        if rank is None:
            raise EffectError(f"unknown rank {track.rank!r} on track {track.name!r}")

        # Ironsworn marks once per point of harm (SRD:300), so a 3-harm strike on
        # a dangerous foe marks three times, not once. `times` carries the harm.
        times = self._amount(e.times, sheet, context)
        added = sum(track.mark(rank.ticks_per_mark) for _ in range(max(0, times)))
        return [EffectLog(op="mark_progress", target=track.name, delta=added,
                          value=track.progress_score,
                          message=f"{track.name}: +{added} ticks -> {track.display()}",
                          detail={"track_type": e.track_type, "times": times})]

    def _clear_progress(self, e: ClearProgressEffect, sheet, context, depth) -> List[EffectLog]:
        removed = sheet.remove_track(e.track_type, e.track)
        if removed is None:
            return []
        return [EffectLog(op="clear_progress", target=removed.name,
                          message=f"{removed.name}: track cleared")]

    def _add_item(self, e: AddItemEffect, sheet, context, depth) -> List[EffectLog]:
        size = self._amount(e.size, sheet, context)
        item = Item(id=e.item, name=e.name or e.item, size=size, tags=list(e.tags))
        became_full = sheet.add_item(e.container, item)
        logs = [EffectLog(op="add_item", target=e.container, value=e.item,
                          message=f"{item.name} added to {e.container} "
                                  f"({sheet.slots_used(e.container)}/{sheet.capacity(e.container)})",
                          detail={"size": size})]
        # Cairn: filling every slot drops the character to 0 HP.
        if became_full:
            cd = sheet._container_def(e.container)
            if cd.on_full_move and self.invoke_move:
                logs.append(EffectLog(op="container_full", target=e.container,
                                      message=f"{e.container} is full"))
                logs.extend(self.invoke_move(cd.on_full_move, {}, depth + 1))
        return logs

    def _remove_item(self, e: RemoveItemEffect, sheet, context, depth) -> List[EffectLog]:
        if sheet.remove_item(e.container, e.item):
            return [EffectLog(op="remove_item", target=e.container, value=e.item,
                              message=f"{e.item} removed from {e.container}")]
        return []

    def _roll_table(self, e: RollTableEffect, sheet, context, depth) -> List[EffectLog]:
        table = self.ir.table(e.table)
        if table is None:
            raise EffectError(f"unknown table {e.table!r}")

        roll = int(self.expr.eval_int(table.dice, self._scope(sheet, context)).value)
        row = table.lookup(roll)
        if row is None:
            return [EffectLog(op="roll_table", target=e.table, value=roll,
                              message=f"{e.table} (d{roll}): no matching row")]

        logs = [EffectLog(op="roll_table", target=e.table, value=roll,
                          message=f"{table.name or e.table} ({roll}): {row.text}",
                          detail={"text": row.text})]
        # The row's own effects apply, so text and mechanics always agree (D-004).
        nested = dict(context)
        if e.bind:
            nested[e.bind] = row.text
        logs.extend(self.apply(row.effects, sheet, nested, depth + 1))
        return logs

    def _invoke_move(self, e: InvokeMoveEffect, sheet, context, depth) -> List[EffectLog]:
        if self.invoke_move is None:
            raise EffectError(f"cannot invoke {e.move!r}: no move runner wired")
        if depth > self.MAX_DEPTH:
            raise EffectError(f"effect chain exceeded depth {self.MAX_DEPTH}")
        args = {k: self._amount(v, sheet, context) if isinstance(v, (int, str)) and k != "text" else v
                for k, v in e.args.items()}
        return self.invoke_move(e.move, args, depth + 1)

    def _choose(self, e: ChooseEffect, sheet, context, depth) -> List[EffectLog]:
        available = [(i, opt) for i, opt in enumerate(e.options)
                     if not opt.when or self.expr.eval_bool(opt.when, self._scope(sheet, context))]
        if not available:
            return []

        choice = PendingChoice(prompt=e.prompt, options=[o.label for _, o in available],
                               count=min(e.count, len(available)))
        picked = self.chooser(choice)
        if isinstance(picked, int):
            picked = [picked]
        if not picked:
            raise EffectError(f"chooser returned nothing for {e.prompt!r}")

        logs: List[EffectLog] = []
        for index in picked[: choice.count]:
            if not 0 <= index < len(available):
                raise EffectError(f"chooser returned out-of-range index {index}")
            _, option = available[index]
            logs.append(EffectLog(op="choose", target=option.label,
                                  message=f"{e.prompt}: {option.label}",
                                  detail={"prompt": e.prompt}))
            logs.extend(self.apply(option.effects, sheet, context, depth + 1))
        return logs

    def _grant_option(self, e: GrantOptionEffect, sheet, context, depth) -> List[EffectLog]:
        sheet.add_grant(Grant(id=e.id, adds=e.adds, applies_to=list(e.applies_to),
                              uses_left=e.expires_after,
                              on_hit=list(e.on_hit), on_miss=list(e.on_miss)))
        scope = ", ".join(e.applies_to) if e.applies_to else "the next move"
        return [EffectLog(op="grant_option", target=e.id, delta=e.adds,
                          message=f"{e.id}: +{e.adds} to {scope}")]

    # ── helpers ─────────────────────────────────────────────────────

    def _auto_conditions(self, sheet: Sheet) -> List[EffectLog]:
        return [EffectLog(op="add_condition", target=c, value=True,
                          message=f"gained condition: {c}")
                for c in sheet.check_resource_conditions()]

    _HANDLERS = {
        AdjustEffect: _adjust,
        SetEffect: _set,
        AddConditionEffect: _add_condition,
        RemoveConditionEffect: _remove_condition,
        MarkProgressEffect: _mark_progress,
        ClearProgressEffect: _clear_progress,
        AddItemEffect: _add_item,
        RemoveItemEffect: _remove_item,
        RollTableEffect: _roll_table,
        InvokeMoveEffect: _invoke_move,
        ChooseEffect: _choose,
        GrantOptionEffect: _grant_option,
    }
