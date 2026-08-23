"""
Tests for ruleir.expr — the sandboxed expression and dice evaluator.

Two things are being protected here:
  1. Correctness of dice notation, since every rule resolution depends on it.
  2. The sandbox, since expressions may originate from an LLM reading a PDF.
"""

import random
import unittest

from ruleir.expr import ExpressionEvaluator, ExpressionError


class TestDiceNotation(unittest.TestCase):
    def setUp(self):
        self.e = ExpressionEvaluator(random.Random(12345))

    def test_single_die_in_range(self):
        for _ in range(200):
            self.assertIn(self.e.evaluate("1d6").value, range(1, 7))

    def test_implicit_count(self):
        r = self.e.evaluate("d100")
        self.assertIn(r.value, range(1, 101))
        self.assertEqual(r.rolls[0].notation, "1d100")

    def test_multiple_dice_sum(self):
        r = self.e.evaluate("2d10")
        self.assertEqual(len(r.rolls[0].dice), 2)
        self.assertEqual(r.value, sum(r.rolls[0].dice))
        self.assertIn(r.value, range(2, 21))

    def test_drop_lowest(self):
        for _ in range(100):
            r = self.e.evaluate("3d6L1")
            roll = r.rolls[0]
            self.assertEqual(len(roll.dice), 3)
            self.assertEqual(len(roll.kept), 2)
            self.assertEqual(roll.kept, sorted(roll.dice)[1:])

    def test_drop_highest(self):
        for _ in range(100):
            r = self.e.evaluate("4d6H1")
            roll = r.rolls[0]
            self.assertEqual(len(roll.kept), 3)
            self.assertEqual(roll.kept, sorted(roll.dice)[:-1])

    def test_exploding_die_adds_dice(self):
        # A d2 explodes often; with 400 rolls at least one must have exploded.
        e = ExpressionEvaluator(random.Random(7))
        self.assertTrue(any(len(e.evaluate("1d2!").rolls[0].dice) > 1 for _ in range(400)))

    def test_exploding_is_capped(self):
        # d2 explodes on half of all rolls; the cap must still terminate.
        e = ExpressionEvaluator(random.Random(3))
        for _ in range(50):
            self.assertLessEqual(len(e.evaluate("1d2!").rolls[0].dice), 200)

    def test_rolls_are_recorded_for_display(self):
        r = self.e.evaluate("1d6 + 2d10", {})
        self.assertEqual([x.notation for x in r.rolls], ["1d6", "2d10"])

    def test_dice_inside_arithmetic(self):
        r = self.e.evaluate("min(10, 1d6 + stat + adds)", {"stat": 3, "adds": 1})
        self.assertLessEqual(r.value, 10)
        self.assertGreaterEqual(r.value, 5)


class TestDeterminism(unittest.TestCase):
    """The equivalence harness replays transcripts through two engines; it
    only works if a seed fully determines the dice."""

    def test_same_seed_same_results(self):
        def run(seed):
            e = ExpressionEvaluator(random.Random(seed))
            return [e.evaluate("1d6 + 2d10").value for _ in range(100)]

        self.assertEqual(run(99), run(99))
        self.assertNotEqual(run(99), run(100))


class TestContextAndFunctions(unittest.TestCase):
    def setUp(self):
        self.e = ExpressionEvaluator(random.Random(1))

    def test_names_bound_from_context(self):
        self.assertEqual(self.e.evaluate("stat + adds", {"stat": 3, "adds": 2}).value, 5)

    def test_indexing_challenge_dice(self):
        ctx = {"score": 8, "c": [3, 5]}
        self.assertTrue(self.e.eval_bool("score > c[0] and score > c[1]", ctx))
        self.assertFalse(self.e.eval_bool("score > c[0] and score > 9", ctx))

    def test_count_for_debility_expressions(self):
        # Ironsworn max momentum is 10 minus one per debility (SRD:232).
        ctx = {"conditions": ["wounded", "shaken"]}
        self.assertEqual(self.e.evaluate("10 - count(conditions)", ctx).value, 8)

    def test_clamp(self):
        self.assertEqual(self.e.evaluate("clamp(15, 0, 10)").value, 10)
        self.assertEqual(self.e.evaluate("clamp(-9, -6, 10)").value, -6)

    def test_ternary_for_conditional_rules(self):
        self.assertEqual(self.e.evaluate("2 if n == 0 else (1 if n == 1 else 0)", {"n": 1}).value, 1)

    def test_eval_int_rejects_non_numeric(self):
        with self.assertRaises(ExpressionError):
            self.e.eval_int("'text'")

    def test_unknown_name_is_an_error(self):
        with self.assertRaises(ExpressionError):
            self.e.evaluate("mystery + 1", {})


class TestSandbox(unittest.TestCase):
    """Expressions may come from an LLM reading an untrusted PDF. None of
    these may ever evaluate."""

    def setUp(self):
        self.e = ExpressionEvaluator(random.Random(1))

    def test_blocks_dangerous_expressions(self):
        attacks = [
            "__import__('os').system('id')",
            "().__class__.__bases__[0].__subclasses__()",
            "open('/etc/passwd').read()",
            "(1).__class__",
            "[x for x in range(10**9)]",
            "eval('1+1')",
            "exec('x=1')",
            "exit()",
            "globals()",
        ]
        for attack in attacks:
            with self.subTest(attack=attack):
                with self.assertRaises(ExpressionError):
                    self.e.evaluate(attack, {})

    def test_blocks_resource_exhaustion(self):
        for attack in ["9**9**9", "999999d6", "1d999999", "101d6"]:
            with self.subTest(attack=attack):
                with self.assertRaises(ExpressionError):
                    self.e.evaluate(attack, {})

    def test_rejects_non_string_expression(self):
        with self.assertRaises(ExpressionError):
            self.e.evaluate(None)  # type: ignore[arg-type]

    def test_impossible_drop_is_an_error(self):
        with self.assertRaises(ExpressionError):
            self.e.evaluate("3d6L9")


if __name__ == "__main__":
    unittest.main()
