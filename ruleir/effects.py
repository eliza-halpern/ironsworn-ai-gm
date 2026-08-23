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
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ruleir.expr import ExpressionEvaluator
from ruleir.schema import (
    AddConditionEffect, AddItemEffect, AdjustEffect, AwardXpEffect, ChooseEffect,
    ClearProgressEffect, CreateTrackEffect, GrantOptionEffect, InvokeMoveEffect,
    MarkProgressEffect, RemoveConditionEffect, RemoveItemEffect, RollTableEffect,
    RuleIR, SetEffect, SetRankEffect, UnmarkProgressEffect,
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
                 invoke_move: Optional[Callable[[str, Dict[str, Any], int], List[EffectLog]]] = None,
                 party=None, actor: Optional[str] = None):
        # *party* and *actor* are how an effect reaches beyond the character
        # making the move. Both optional: a solo game passes neither and every
        # scope collapses to "self".
        self.party = party
        self.actor = actor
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

    def _text(self, value, context) -> str:
        """
        Resolve a name field. "{target_name}" substitutes from the call context,
        so a vow is recorded as "Find the Lost Heir" rather than as the literal
        placeholder — which is what happened before templating existed.
        """
        if not isinstance(value, str):
            return value
        def sub(m):
            return str(context.get(m.group(1), m.group(0)))
        return re.sub(r"\{(\w+)\}", sub, value)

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

        # Party scopes fan the same adjustment out to several sheets.
        if e.scope in ("party", "allies", "ally") and self.party is not None:
            logs: List[EffectLog] = []
            for target in self.party.targets(e.scope, self.actor,
                                             context.get("ally") or context.get("target_name")):
                before = target.get(e.target)
                after, _ = target.adjust(e.target, delta)
                logs.append(EffectLog(op="adjust", target=e.target, delta=after - before,
                                      value=after,
                                      message=f"{target.name}: {e.target} {after - before:+d} -> {after}",
                                      detail={"scope": e.scope, "member": target.name}))
            return logs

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
            # "If your health is 0, suffer -momentum equal to any remaining
            # -health" (SRD:1589). Carries the unabsorbed remainder, not the
            # requested delta.
            if rd and rd.underflow_to and delta < 0 and sheet.last_remainder:
                spill = sheet.last_remainder
                after_spill, _ = sheet.adjust(rd.underflow_to, -spill)
                logs.append(EffectLog(
                    op="adjust", target=rd.underflow_to, delta=-spill, value=after_spill,
                    message=f"{spill} unabsorbed {e.target} -> {rd.underflow_to} "
                            f"-{spill} -> {after_spill}"))
            if rd:
                hook = rd.on_underflow_move if delta < 0 else rd.on_overflow_move
                if hook and self.invoke_move:
                    edge = "minimum" if delta < 0 else "maximum"
                    logs.append(EffectLog(op="bound", target=e.target,
                                          message=f"{e.target} reached its {edge}"))
                    if delta > 0 and rd.overflow_reset is not None:
                        sheet.set_resource(e.target, rd.overflow_reset)
                    logs.extend(self.invoke_move(hook, {"amount": abs(delta)}, depth + 1))

        # SRD:1015 — a shared resource is one value; mirror it to the party.
        if self.party is not None and self.party.is_shared_resource(e.target):
            self.party.sync_resource(e.target, sheet.resources.get(e.target, 0))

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
        # A party-scoped mark happens on each member's own track — bonds are
        # personal even when the move is made together (SRD:1272).
        if e.scope != "self" and self.party is not None:
            logs: List[EffectLog] = []
            personal = e.model_copy(update={"scope": "self"})
            for target in self.party.targets(e.scope, self.actor,
                                             context.get("ally") or context.get("target_name")):
                logs.extend(self._mark_progress(personal, target, context, depth))
            return logs

        track = sheet.get_track(e.track_type, e.track)
        if track is None:
            return [EffectLog(op="mark_progress", target=e.track_type,
                              message=f"no active {e.track_type} track")]

        times = self._amount(e.times, sheet, context)
        if e.mode == "flat":
            # Bonds always mark 1 tick and are not given a challenge rank
            # (SRD:265), so rank-sized marking cannot express them.
            added = sum(track.mark(e.ticks) for _ in range(max(0, times)))
        else:
            rank = self.ir.rank(track.rank)
            if rank is None:
                raise EffectError(f"unknown rank {track.rank!r} on track {track.name!r}")
            # Ironsworn marks once per point of harm (SRD:300), so a 3-harm
            # strike on a dangerous foe marks three times, not once.
            added = sum(track.mark(rank.ticks_per_mark) for _ in range(max(0, times)))
        if self.party is not None and self.party.is_shared_track(e.track_type):
            self.party.sync_track(e.track_type, track)
        return [EffectLog(op="mark_progress", target=track.name, delta=added,
                          value=track.progress_score,
                          message=f"{track.name}: +{added} ticks -> {track.display()}",
                          detail={"track_type": e.track_type, "times": times})]

    def _clear_progress(self, e: ClearProgressEffect, sheet, context, depth) -> List[EffectLog]:
        removed = sheet.remove_track(e.track_type, e.track)
        if removed is None:
            return []
        if not sheet.tracks_of(e.track_type):
            sheet.clear_scope(e.track_type)
        # A shared challenge is one track the party marks together (SRD:292),
        # so it has to exist on every sheet from the moment it is created —
        # not only once someone marks it.
        if self.party is not None and self.party.is_shared_track(e.track_type):
            self.party.sync_track(e.track_type, track)
            for member in self.party:
                member.sheet.clear_scope(e.track_type)
        return [EffectLog(op="clear_progress", target=removed.name,
                          message=f"{removed.name}: track cleared")]

    def _add_item(self, e: AddItemEffect, sheet, context, depth) -> List[EffectLog]:
        size = self._amount(e.size, sheet, context)
        item_id = self._text(e.item, context)
        item = Item(id=item_id, name=self._text(e.name, context) or item_id,
                    size=size, tags=list(e.tags))
        became_full = sheet.add_item(e.container, item)
        logs = [EffectLog(op="add_item", target=e.container, value=item_id,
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
        item_id = self._text(e.item, context)
        if sheet.remove_item(e.container, item_id):
            return [EffectLog(op="remove_item", target=e.container, value=item_id,
                              message=f"{item_id} removed from {e.container}")]
        return []

    def _create_track(self, e: CreateTrackEffect, sheet, context, depth) -> List[EffectLog]:
        name = self._text(e.name, context) if e.name else None
        if not name or "{" in name:
            name = context.get("target_name") or ""
        if not name:
            # Never let two unnamed tracks of a type silently collide — a second
            # vow would otherwise be swallowed by the first.
            existing = len(sheet.tracks_of(e.track_type))
            name = e.track_type.title() + (f" {existing + 1}" if existing else "")
        rank = e.rank or context.get("rank") or e.default_rank
        if rank is None:
            ladder = sheet.rank_ladder()
            rank = ladder[len(ladder) // 2] if ladder else "standard"
        existing = sheet.get_track(e.track_type, name)
        if existing is not None and not e.replace:
            return [EffectLog(op="create_track", target=name,
                              message=f"{name} is already under way")]
        track = sheet.add_track(e.track_type, name, rank)
        if e.boxes:
            track.boxes = e.boxes
        # A new fight resets once-per-fight limits. Resetting on *start* rather
        # than on end is deliberate: a fight the player walks away from never
        # ends cleanly, and Turn the Tide should still return.
        sheet.clear_scope(e.track_type)
        # A shared challenge is one track the party marks together (SRD:292),
        # so it has to exist on every sheet from the moment it is created —
        # not only once someone marks it.
        if self.party is not None and self.party.is_shared_track(e.track_type):
            self.party.sync_track(e.track_type, track)
            for member in self.party:
                member.sheet.clear_scope(e.track_type)
        return [EffectLog(op="create_track", target=name, value=rank,
                          message=f"{e.track_type} started: {name} ({rank})",
                          detail={"track_type": e.track_type, "rank": rank})]

    def _unmark_progress(self, e: UnmarkProgressEffect, sheet, context, depth) -> List[EffectLog]:
        track = sheet.get_track(e.track_type, e.track)
        if track is None:
            return []
        if e.keep_boxes is not None:
            target_ticks = e.keep_boxes * track.ticks_per_box
            removed = sheet.unmark(track, max(0, track.ticks - target_ticks))
        elif e.mode == "flat" or e.ticks is not None:
            per = self._amount(e.ticks, sheet, context) if e.ticks is not None else 1
            removed = sheet.unmark(track, per * self._amount(e.times, sheet, context))
        else:
            rank = self.ir.rank(track.rank)
            per = rank.ticks_per_mark if rank else track.ticks_per_box
            removed = sheet.unmark(track, per * self._amount(e.times, sheet, context))
        if not removed:
            return []
        return [EffectLog(op="unmark_progress", target=track.name, delta=-removed,
                          value=track.progress_score,
                          message=f"{track.name}: -{removed} ticks -> {track.display()}")]

    def _set_rank(self, e: SetRankEffect, sheet, context, depth) -> List[EffectLog]:
        track = sheet.get_track(e.track_type, e.track)
        if track is None:
            return []
        before = track.rank
        after = sheet.set_track_rank(track, e.rank, e.delta)
        if before == after:
            return [EffectLog(op="set_rank", target=track.name,
                              message=f"{track.name} is already {after}")]
        return [EffectLog(op="set_rank", target=track.name, value=after,
                          message=f"{track.name}: rank {before} -> {after}")]

    def _award_xp(self, e: AwardXpEffect, sheet, context, depth) -> List[EffectLog]:
        if e.by_rank:
            track = sheet.get_track(e.by_rank)
            rank = self.ir.rank(track.rank) if track else None
            amount = (rank.xp if rank else 0) + e.offset
        else:
            amount = self._amount(e.value, sheet, context)
        amount = max(0, amount)
        if not amount:
            return []
        sheet.xp_earned += amount
        return [EffectLog(op="award_xp", target="xp", delta=amount, value=sheet.xp_earned,
                          message=f"Mark {amount} experience (total {sheet.xp_earned})")]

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
        # A player-choice invocation carries no target; the runner picks one.
        if e.player_choice:
            args = dict(args, _player_choice=True,
                        _exclude_resolution=list(e.exclude_resolution),
                        _adds=e.adds, _on_hit=list(e.on_hit), _on_miss=list(e.on_miss))
        elif e.adds:
            args = dict(args, _adds=e.adds)
        return self.invoke_move(e.move, args, depth + 1)

    def _choose(self, e: ChooseEffect, sheet, context, depth) -> List[EffectLog]:
        available = [(i, opt) for i, opt in enumerate(e.options)
                     if not opt.when or self.expr.eval_bool(opt.when, self._scope(sheet, context))]
        if not available:
            return []

        # SRD:1039 — "each of you may then choose your own benefits."
        if e.per_member and self.party is not None and len(self.party) > 1:
            logs: List[EffectLog] = []
            for member in self.party:
                saved_chooser = self.chooser
                self.chooser = member.controller.choose
                try:
                    per = ChooseEffect(op="choose", prompt=e.prompt, options=e.options,
                                       count=e.count, unique=e.unique, when=e.when)
                    logs.append(EffectLog(op="choose", target=member.id,
                                          message=f"{member.sheet.name}: {e.prompt}"))
                    logs.extend(self._choose(per, member.sheet, context, depth))
                finally:
                    self.chooser = saved_chooser
            return logs

        count = self._amount(e.count, sheet, context) if isinstance(e.count, str) else e.count
        choice = PendingChoice(prompt=e.prompt, options=[o.label for _, o in available],
                               count=min(count, len(available)))
        picked = self.chooser(choice)
        if isinstance(picked, int):
            picked = [picked]
        if not picked:
            raise EffectError(f"chooser returned nothing for {e.prompt!r}")

        # "You may not select a single option more than once" (SRD:1033).
        if e.unique:
            seen, deduped = set(), []
            for index in picked:
                if index not in seen:
                    seen.add(index)
                    deduped.append(index)
            picked = deduped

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
        CreateTrackEffect: _create_track,
        UnmarkProgressEffect: _unmark_progress,
        SetRankEffect: _set_rank,
        AwardXpEffect: _award_xp,
        AddItemEffect: _add_item,
        RemoveItemEffect: _remove_item,
        RollTableEffect: _roll_table,
        InvokeMoveEffect: _invoke_move,
        ChooseEffect: _choose,
        GrantOptionEffect: _grant_option,
    }
