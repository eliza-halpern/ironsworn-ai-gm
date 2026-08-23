"""
ruleir.validate — check every expression in an IR against the names it can see.

Three moves in the hand-authored Ironsworn IR raised on any invocation, all for
the same reason: a `when` guard or an `args` value referenced a name that exists
nowhere — `unprepared_overflow`, `rank_value`, `xp_available`. Nothing caught
them, because an expression is only evaluated when its branch is reached, and
those branches were rare.

Schema validation cannot find this: the expression is a well-formed string. It
needs a pass that knows what the sheet can supply. Extracted IRs will produce
the same class of error more often, not less, so this runs at load.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

from ruleir.expr import DICE_RE, ExpressionEvaluator
from ruleir.schema import (
    AdjustEffect, AwardXpEffect, ChooseEffect, CreateTrackEffect, GrantOptionEffect,
    InvokeMoveEffect, MarkProgressEffect, Move, RuleIR, SetEffect, SetRankEffect,
    UnmarkProgressEffect,
)

__all__ = ["ValidationIssue", "validate_ir", "expression_names"]

# Names the engine binds during resolution, beyond the sheet's own.
RUNTIME_NAMES = {
    "score", "c", "dice", "tier", "modifiers", "stat", "adds", "progress",
    "action_die", "value", "amount", "level", "rank", "target_name",
    "has_combat_track", "has_journey_track", "has_vow_track", "items",
    "conditions", "stats",
}


@dataclass
class ValidationIssue:
    where: str
    expression: str
    problem: str

    def __str__(self) -> str:
        return f"{self.where}: {self.problem} in {self.expression!r}"


def expression_names(expr: str) -> Set[str]:
    """Free variable names in an expression, ignoring dice tokens and calls."""
    stripped = DICE_RE.sub("0", expr)
    try:
        tree = ast.parse(stripped, mode="eval")
    except SyntaxError:
        return set()
    called = {n.func.id for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - called


def _sheet_names(ir: RuleIR) -> Set[str]:
    names = set(RUNTIME_NAMES)
    names |= set(ir.context_names)
    names |= {s.id for s in ir.sheet.stats}
    names |= {r.id for r in ir.sheet.resources}
    names |= set(ir.sheet.flags)
    names |= set(ir.sheet.derived)
    names |= set(ir.sheet.axes)
    names |= {f"{c.id}_used" for c in ir.sheet.containers}
    names |= {f"{c.id}_items" for c in ir.sheet.containers}
    names |= {"xp_earned", "xp_spent", "xp_available"}
    return names


def _walk(effects: Iterable[Any]):
    for e in effects:
        yield e
        if isinstance(e, ChooseEffect):
            for option in e.options:
                yield from _walk(option.effects)
        elif isinstance(e, GrantOptionEffect):
            yield from _walk(e.on_hit)
            yield from _walk(e.on_miss)
        elif isinstance(e, InvokeMoveEffect):
            yield from _walk(e.on_hit)
            yield from _walk(e.on_miss)


def _expressions_of(effect) -> List[tuple]:
    """
    Which of an effect's fields are expressions.

    `SetEffect.value` is deliberately excluded: a string there is a *literal*,
    which is how `weapon = "unarmed"` and `position = "risky"` work. Treating it
    as an expression produced three false positives on the first run.
    """
    out = []
    when = getattr(effect, "when", None)
    if when:
        out.append(("when", when))
    attrs = ("times", "ticks", "count", "adds") if isinstance(effect, SetEffect) \
        else ("value", "times", "ticks", "count", "adds")
    for attr in attrs:
        v = getattr(effect, attr, None)
        if isinstance(v, str):
            out.append((attr, v))
    if isinstance(effect, InvokeMoveEffect):
        for k, v in (effect.args or {}).items():
            if isinstance(v, str) and k != "text":
                out.append((f"args.{k}", v))
    return out


def validate_ir(ir: RuleIR, strict: bool = False) -> List[ValidationIssue]:
    """
    Every expression an IR contains, checked against the names it can see.

    Also verifies that conditions, resources, tracks and ranks referenced by
    effects actually exist — the same "references something undefined" class,
    caught statically rather than on the one turn that reaches the branch.
    """
    issues: List[ValidationIssue] = []
    known = _sheet_names(ir)
    conditions = {c.id for c in ir.sheet.conditions}
    resources = {r.id for r in ir.sheet.resources} | {s.id for s in ir.sheet.stats}
    ranks = {r.id for r in ir.sheet.tracks.ranks}
    evaluator = ExpressionEvaluator()

    def check_expr(where: str, label: str, expr: str):
        try:
            ast.parse(DICE_RE.sub("0", expr), mode="eval")
        except SyntaxError as exc:
            issues.append(ValidationIssue(where, expr, f"{label} is not valid syntax ({exc.msg})"))
            return
        unknown = expression_names(expr) - known
        if unknown:
            issues.append(ValidationIssue(
                where, expr, f"{label} references undefined {sorted(unknown)}"))

    for profile in ir.resolution:
        for label, expr in [("score", profile.score), ("pool", profile.pool or "")]:
            if expr:
                check_expr(f"resolution.{profile.id}", label, expr)
        for tier in profile.tiers:
            check_expr(f"resolution.{profile.id}.{tier.id}", "when", tier.when)
        for mod in profile.modifiers:
            check_expr(f"resolution.{profile.id}.{mod.id}", "when", mod.when)

    for rd in ir.sheet.resources:
        for label, expr in (("max_expr", rd.max_expr), ("reset_expr", rd.reset_expr)):
            if expr:
                check_expr(f"sheet.{rd.id}", label, expr)
        if rd.underflow_to and rd.underflow_to not in resources:
            issues.append(ValidationIssue(f"sheet.{rd.id}", rd.underflow_to,
                                          "underflow_to names an unknown resource"))
    for name, expr in ir.sheet.derived.items():
        check_expr(f"sheet.derived.{name}", name, expr)

    move_ids = {m.id for m in ir.moves}
    table_ids = {t.id for t in ir.tables}

    for move in ir.moves:
        if move.requires:
            check_expr(f"moves.{move.id}", "requires", move.requires)
        for bonus in move.trigger.bonuses:
            if bonus.when:
                check_expr(f"moves.{move.id}.bonus", "when", bonus.when)
        groups = [("setup", move.setup), ("always", move.always)]
        groups += [(f"outcomes.{k}", v.effects) for k, v in move.outcomes.items()]
        groups += [(f"rule[{i}]", r.effects) for i, r in enumerate(move.outcome_rules)]
        for rule in move.outcome_rules:
            check_expr(f"moves.{move.id}.outcome_rule", "when", rule.when)

        for group_name, group in groups:
            for effect in _walk(group):
                where = f"moves.{move.id}.{group_name}"
                for label, expr in _expressions_of(effect):
                    check_expr(where, label, expr)
                if isinstance(effect, (AdjustEffect, SetEffect)):
                    if (effect.target not in resources
                            and effect.target not in ir.sheet.flags
                            and effect.op == "adjust"):
                        issues.append(ValidationIssue(
                            where, effect.target, "adjust targets an unknown resource"))
                if effect.op in ("add_condition", "remove_condition"):
                    if effect.condition not in conditions:
                        issues.append(ValidationIssue(
                            where, effect.condition, "unknown condition"))
                if isinstance(effect, (CreateTrackEffect, SetRankEffect)):
                    for r in (getattr(effect, "rank", None),
                              getattr(effect, "default_rank", None)):
                        if r and r not in ranks:
                            issues.append(ValidationIssue(where, r, "unknown rank"))
                if isinstance(effect, InvokeMoveEffect) and effect.move:
                    if effect.move not in move_ids:
                        issues.append(ValidationIssue(where, effect.move, "unknown move"))
                if effect.op == "roll_table" and effect.table not in table_ids:
                    issues.append(ValidationIssue(where, effect.table, "unknown table"))
                if isinstance(effect, AwardXpEffect) and effect.by_rank:
                    pass

    for table in ir.tables:
        covered = set()
        for row in table.rows:
            covered |= set(range(row.min, row.max + 1))
            for effect in _walk(row.effects):
                for label, expr in _expressions_of(effect):
                    check_expr(f"tables.{table.id}", label, expr)
        m = re.match(r"(\d*)d(\d+)", table.dice)
        if m:
            top = int(m.group(2)) * (int(m.group(1)) or 1)
            missing = sorted(set(range(1, top + 1)) - covered)
            if missing:
                issues.append(ValidationIssue(
                    f"tables.{table.id}", table.dice,
                    f"{len(missing)} roll(s) resolve to no row, e.g. {missing[:5]}"))

    if strict and issues:
        raise ValueError("; ".join(str(i) for i in issues[:10]))
    return issues
