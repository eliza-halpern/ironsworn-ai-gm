"""
ruleir.expr — sandboxed evaluation of rule expressions and dice notation.

Rule expressions come from system definitions, which may be authored by an LLM
reading a PDF. They are therefore untrusted input and are never passed to
``eval()``. Evaluation goes through ``simpleeval``, which walks a Python AST
and refuses anything outside an explicit allowlist of operators, names, and
functions — no attribute access, no imports, no comprehensions, no calls to
anything not registered here.

The expression language:

    dice        1d6, 2d10, d100, 3d6L1 (drop 1 lowest), 4d6H1 (drop 1 highest),
                1d6! (explode on max, capped)
    pools       pool(n, sides) -> the list of dice, for systems that read a set
                rather than a sum. With highest/lowest/count_matching.
    names       bound from the evaluation context: stat, adds, momentum, score, c[0] ...
    functions   min, max, abs, floor, ceil, count, clamp, sum,
                pool, d, highest, lowest, count_matching
    operators   + - * / // % , comparisons, and/or/not, ternary

Dice tokens are rewritten to **function calls**, not to literals, so evaluation
is lazy: in ``2d6H1 if pool <= 0 else 3d6L2`` only the taken branch rolls. An
earlier version substituted totals before evaluation, which rolled every branch
and let the untaken one consume RNG — silently breaking seeded replay for any
system whose resolution branches on state. See docs/roadmap/second-system-findings.md (W3).

``pool()`` returns the individual dice rather than a total, so a rule can be a
predicate over the *set* — Blades in the Dark's critical is "two or more 6s in
the pool", which cannot be expressed as a threshold on a sum (W2).
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from simpleeval import EvalWithCompoundTypes, InvalidExpression

__all__ = ["Roll", "EvalResult", "ExpressionError", "ExpressionEvaluator", "DICE_RE"]


class ExpressionError(ValueError):
    """Raised when an expression is malformed, unsafe, or references unknown names."""


# Guard rails. A system definition is untrusted, so an expression must not be
# able to exhaust memory or wedge the process with e.g. "999999d999999".
MAX_DICE_COUNT = 100
MAX_DIE_SIDES = 1000
MAX_EXPLOSIONS = 100

#  count 'd' sides [L|H] keep  [!]
DICE_RE = re.compile(r"\b(\d*)d(\d+)(?:([LH])(\d+))?(!?)", re.IGNORECASE)

# Name the dice function something no rule expression would collide with.
_DICE_FN = "__dice__"


@dataclass
class Roll:
    """One dice expression that was evaluated, with its individual die values."""

    notation: str
    dice: List[int]              # every die rolled, including exploded and dropped
    kept: List[int]              # the dice that counted toward the total
    total: int

    def __str__(self) -> str:
        if len(self.kept) == 1 and len(self.dice) == 1:
            return f"{self.notation}({self.total})"
        return f"{self.notation}({'+'.join(map(str, self.kept))}={self.total})"


@dataclass
class EvalResult:
    """The value of an expression, plus every roll made while producing it."""

    value: Any
    rolls: List[Roll] = field(default_factory=list)

    def __int__(self) -> int:
        return int(self.value)

    def __bool__(self) -> bool:
        return bool(self.value)


def _clamp(value, low, high):
    return max(low, min(high, value))


def _count(seq) -> int:
    """Length of a collection. Used for expressions like ``10 - count(conditions)``."""
    try:
        return len(seq)
    except TypeError:
        raise ExpressionError(f"count() needs a collection, got {type(seq).__name__}")


class ExpressionEvaluator:
    """
    Evaluates rule expressions against a context, using an injected RNG.

    The RNG is a constructor argument rather than module-global state so a
    seeded run is reproducible end to end — the equivalence harness replays a
    transcript through two engines and diffs them, which only works if both
    draw from the same stream.
    """

    ALLOWED_FUNCTIONS = {
        "min": min,
        "max": max,
        "abs": abs,
        "sum": lambda xs: sum(xs),
        "floor": lambda x: math.floor(x),
        "ceil": lambda x: math.ceil(x),
        "count": _count,
        "clamp": _clamp,
        "highest": lambda xs: max(xs) if xs else 0,
        "lowest": lambda xs: min(xs) if xs else 0,
        "count_matching": lambda xs, v: sum(1 for x in xs if x == v),
        "has": lambda xs, v: v in (xs or []),
    }

    def __init__(self, rng: Optional[random.Random] = None):
        self.rng = rng or random.Random()

    # ── dice ────────────────────────────────────────────────────────

    def _roll_dice(self, count: int, sides: int, mode: str = "", keep: int = 0,
                   explode: bool = False) -> Roll:
        if count < 1 or count > MAX_DICE_COUNT:
            raise ExpressionError(f"dice count {count} outside 1..{MAX_DICE_COUNT}")
        if sides < 2 or sides > MAX_DIE_SIDES:
            raise ExpressionError(f"die sides {sides} outside 2..{MAX_DIE_SIDES}")

        dice = [self.rng.randint(1, sides) for _ in range(count)]

        if explode:
            # Each maximum result grants another die. Capped so a 2-sided die
            # cannot spin forever.
            pending = [d for d in dice if d == sides]
            explosions = 0
            while pending and explosions < MAX_EXPLOSIONS:
                pending.pop()
                extra = self.rng.randint(1, sides)
                dice.append(extra)
                explosions += 1
                if extra == sides:
                    pending.append(extra)

        kept = list(dice)
        if mode and keep:
            if keep >= len(kept):
                raise ExpressionError(
                    f"cannot drop {keep} of {len(kept)} dice in '{count}d{sides}{mode}{keep}'"
                )
            ordered = sorted(kept)
            # L1 drops the lowest 1; H1 drops the highest 1.
            kept = ordered[keep:] if mode.upper() == "L" else ordered[:-keep]

        notation = f"{count}d{sides}{mode.upper() if mode else ''}{keep if mode else ''}{'!' if explode else ''}"
        return Roll(notation=notation, dice=dice, kept=kept, total=sum(kept))

    def _rewrite_dice(self, expr: str) -> str:
        """Rewrite dice tokens into calls, so they are rolled only if evaluated."""

        def replace(m: re.Match) -> str:
            count = int(m.group(1)) if m.group(1) else 1
            sides = int(m.group(2))
            mode = (m.group(3) or "").upper()
            keep = int(m.group(4)) if m.group(4) else 0
            explode = bool(m.group(5))
            return f"{_DICE_FN}({count}, {sides}, '{mode}', {keep}, {int(explode)})"

        return DICE_RE.sub(replace, expr)

    def dice_terms(self, expr: str) -> List[tuple]:
        """
        The dice in *expr* as (count, sides) pairs, without rolling.

        Used to enumerate an expression's outcome space for exact probability.
        """
        terms = []
        for m in DICE_RE.finditer(expr):
            terms.append((int(m.group(1)) if m.group(1) else 1, int(m.group(2))))
        return terms

    # ── evaluation ──────────────────────────────────────────────────

    def evaluate(self, expr: str, context: Optional[Dict[str, Any]] = None,
                 pinned: Optional[List[int]] = None) -> EvalResult:
        """
        Evaluate *expr* against *context*, returning its value and any rolls made.

        *pinned* forces dice totals in order rather than rolling them.

        Raises ExpressionError on malformed input, unknown names, or anything
        the sandbox refuses.
        """
        if not isinstance(expr, str):
            raise ExpressionError(f"expression must be a string, got {type(expr).__name__}")

        context = dict(context or {})
        rolls: List[Roll] = []
        supply = list(pinned) if pinned is not None else None

        def dice_call(count, sides, mode="", keep=0, explode=0):
            """Roll, record, and return the total. Called during evaluation."""
            count, sides, keep = int(count), int(sides), int(keep)
            notation = f"{count}d{sides}{mode if mode else ''}{keep if mode else ''}{'!' if explode else ''}"
            if supply is not None:
                if not supply:
                    raise ExpressionError(f"not enough pinned dice values for {expr!r}")
                total = supply.pop(0)
                rolls.append(Roll(notation=notation, dice=[total], kept=[total], total=total))
                return total
            roll = self._roll_dice(count, sides, mode, keep, bool(explode))
            rolls.append(roll)
            return roll.total

        def pool_call(count, sides):
            """Roll a pool and return the individual dice, for set-based rules."""
            count, sides = int(count), int(sides)
            if count <= 0:
                # Systems commonly define a floor case for an empty pool; the
                # rule decides what that means, this just refuses to roll zero.
                return []
            roll = self._roll_dice(count, sides)
            rolls.append(roll)
            return list(roll.dice)

        try:
            rewritten = self._rewrite_dice(expr)
        except ExpressionError:
            raise
        except Exception as exc:
            raise ExpressionError(f"bad dice notation in {expr!r}: {exc}") from exc

        functions = dict(self.ALLOWED_FUNCTIONS)
        functions[_DICE_FN] = dice_call
        functions["pool"] = pool_call
        functions["d"] = lambda n, sides: dice_call(n, sides)

        evaluator = EvalWithCompoundTypes(names=context, functions=functions)
        try:
            value = evaluator.eval(rewritten)
        except InvalidExpression as exc:
            raise ExpressionError(f"cannot evaluate {expr!r}: {exc}") from exc
        except (NameError, KeyError) as exc:
            raise ExpressionError(f"unknown name in {expr!r}: {exc}") from exc
        except Exception as exc:
            raise ExpressionError(f"error evaluating {expr!r}: {exc}") from exc

        return EvalResult(value=value, rolls=rolls)

    def eval_int(self, expr: str, context: Optional[Dict[str, Any]] = None) -> EvalResult:
        """Evaluate and require an integer result."""
        result = self.evaluate(expr, context)
        if isinstance(result.value, bool) or not isinstance(result.value, (int, float)):
            raise ExpressionError(f"{expr!r} produced {result.value!r}, expected a number")
        result.value = int(result.value)
        return result

    def eval_bool(self, expr: str, context: Optional[Dict[str, Any]] = None) -> bool:
        """Evaluate a condition. Used for outcome-tier ``when`` clauses."""
        return bool(self.evaluate(expr, context).value)
