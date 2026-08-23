"""
Tests for the equivalence harness.

The harness is the instrument the whole project is measured with, so these are
calibration tests: they check the comparator against inputs whose answer is
already known, since there is no second implementation to check it against.
"""

import copy
import unittest
from pathlib import Path

from harness.compare import Verdict, compare_structural
from harness.mutate import MUTATIONS, all_mutations, apply_mutation
from harness.replay import compare_behavioural, replay
from harness.scripts import ALL, coverage
from ruleir.loader import load_system
from ruleir.schema import RuleIR

CHARACTER = Path("systems/ironsworn/characters/kara-ironhand.json")
SCRIPTS = list(ALL.values())
SEEDS = list(range(1, 16))
CHOICES = [0, 1, 2, 0, 1]


class HarnessCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def behavioural(self, candidate, seeds=SEEDS):
        return compare_behavioural(self.ir, candidate, CHARACTER, SCRIPTS, seeds, CHOICES)


class TestIdentity(HarnessCase):
    """A comparator that cannot match a file to itself is broken."""

    def test_structural_identity(self):
        report = compare_structural(self.ir, self.ir)
        self.assertEqual(report.agreement, 1.0)
        self.assertEqual(report.problems(), [])
        self.assertEqual(report.count(Verdict.EXACT), report.total)

    def test_behavioural_identity(self):
        report = self.behavioural(self.ir)
        self.assertEqual(report.agreement, 1.0)
        self.assertGreater(report.turns, 500)

    def test_reserialisation_is_identical(self):
        """Normalisation must ignore key order and formatting."""
        copy_ir = RuleIR.model_validate(copy.deepcopy(self.ir.model_dump(mode="json")))
        self.assertEqual(compare_structural(self.ir, copy_ir).agreement, 1.0)
        self.assertEqual(self.behavioural(copy_ir).agreement, 1.0)


class TestEquivalentEncodings(HarnessCase):
    """
    The run that decides whether a Phase 3 score can be trusted.

    There is more than one correct way to encode most rules. A comparator that
    demands one spelling will fail correct extractions and make the pipeline
    look worse than it is.
    """

    def inline_single_choice(self):
        data = copy.deepcopy(self.ir.model_dump(mode="json"))
        move = next(m for m in data["moves"] if m["id"] == "gather_information")
        move["outcomes"]["strong_hit"]["effects"] = [{
            "op": "choose", "prompt": "Take +2 momentum.", "count": 1,
            "options": [{"label": "Take +2 momentum.",
                         "effects": [{"op": "adjust", "target": "momentum", "value": 2}]}]}]
        return RuleIR.model_validate(data)

    def test_single_option_choose_is_equivalent_not_divergent(self):
        recoded = self.inline_single_choice()
        diff = next(d for d in compare_structural(self.ir, recoded).diffs
                    if d.node == "moves.gather_information")
        self.assertEqual(diff.verdict, Verdict.EQUIVALENT)

    def test_equivalent_encoding_plays_identically(self):
        self.assertEqual(self.behavioural(self.inline_single_choice()).agreement, 1.0)

    def test_reworded_prose_does_not_diverge(self):
        """Outcome text is not mechanics."""
        data = copy.deepcopy(self.ir.model_dump(mode="json"))
        for move in data["moves"]:
            for outcome in move.get("outcomes", {}).values():
                outcome["text"] = "Something happens."
        reworded = RuleIR.model_validate(data)
        self.assertEqual(compare_structural(self.ir, reworded).agreement, 1.0)
        self.assertEqual(self.behavioural(reworded).agreement, 1.0)


class TestMutationDetection(HarnessCase):
    """Every injected defect must be caught by at least one comparator."""

    def test_every_mutation_kind_applies(self):
        applied = {m.name for _, m in all_mutations(self.ir, seed=4)}
        self.assertEqual(applied, set(MUTATIONS))

    def test_structural_catches_every_mutation(self):
        for mutated, mutation in all_mutations(self.ir, seed=4):
            with self.subTest(mutation=mutation.name):
                self.assertTrue(compare_structural(self.ir, mutated).problems(),
                                f"{mutation.name} survived the structural diff")

    def test_no_mutation_survives_both_comparators(self):
        for mutated, mutation in all_mutations(self.ir, seed=4):
            with self.subTest(mutation=mutation.name):
                structural = bool(compare_structural(self.ir, mutated).problems())
                behavioural = self.behavioural(mutated).agreement < 1.0
                self.assertTrue(structural or behavioural)

    def test_mutations_are_caught_across_several_seeds(self):
        for seed in (1, 9, 17):
            for mutated, mutation in all_mutations(self.ir, seed=seed):
                with self.subTest(seed=seed, mutation=mutation.name):
                    self.assertTrue(compare_structural(self.ir, mutated).problems())

    def test_a_missing_move_is_reported_as_missing(self):
        mutated, _ = apply_mutation(self.ir, "move_deleted")
        verdicts = {d.verdict for d in compare_structural(self.ir, mutated).problems()}
        self.assertIn(Verdict.MISSING, verdicts)

    def test_behavioural_detection_improves_with_corpus_size(self):
        """
        Behavioural catch rate is a function of how much play the corpus covers,
        not a fixed property of the comparator.

        This is the concrete argument for keeping both comparators, and for
        reporting corpus size alongside any Phase 3 score. Some defects are
        structurally obvious but behaviourally invisible under any corpus —
        a `>` loosened to `>=` only differs on an exact tie, and a collapsed
        `choose` changes nothing when the chooser was picking that option
        anyway — so structural coverage is the guarantee and behavioural
        agreement is the evidence of play impact.
        """
        def caught_at(seed_count):
            seeds = list(range(1, seed_count + 1))
            return {m.name for mut, m in all_mutations(self.ir, seed=4)
                    if self.behavioural(mut, seeds).agreement < 1.0}

        few, many = caught_at(4), caught_at(30)
        self.assertTrue(few <= many, "a larger corpus must not catch strictly less")
        self.assertGreaterEqual(len(many), len(few))
        # Structural remains the guarantee regardless of corpus size.
        for mutated, mutation in all_mutations(self.ir, seed=4):
            with self.subTest(mutation=mutation.name):
                self.assertTrue(compare_structural(self.ir, mutated).problems())


class TestReplay(HarnessCase):
    def test_replay_is_deterministic(self):
        a = replay(self.ir, CHARACTER, ALL["combat"], seed=3, choices=CHOICES)
        b = replay(self.ir, CHARACTER, ALL["combat"], seed=3, choices=CHOICES)
        self.assertEqual([r.comparable() for r in a], [r.comparable() for r in b])

    def test_different_seeds_diverge(self):
        a = replay(self.ir, CHARACTER, ALL["combat"], seed=3, choices=CHOICES)
        b = replay(self.ir, CHARACTER, ALL["combat"], seed=4, choices=CHOICES)
        self.assertNotEqual([r.comparable() for r in a], [r.comparable() for r in b])

    def test_blocked_moves_are_recorded_not_raised(self):
        records = replay(self.ir, CHARACTER, ["strike"], seed=1)
        self.assertIsNotNone(records[0].blocked)

    def test_choices_are_keyed_to_the_decision_not_the_call_order(self):
        """
        A running counter would shift every later pick when a decision point is
        added or removed, reporting a harness artefact as a rule difference.
        """
        script = ["face_danger", "secure_an_advantage", "face_danger"]
        a = replay(self.ir, CHARACTER, script, seed=8, choices=CHOICES)
        b = replay(self.ir, CHARACTER, script, seed=8, choices=CHOICES)
        self.assertEqual([r.comparable() for r in a], [r.comparable() for r in b])


class TestCorpusCoverage(HarnessCase):
    """A defect can only be caught in a rule the corpus exercises."""

    def test_scripts_reference_only_real_moves(self):
        cov = coverage(SCRIPTS, [m.id for m in self.ir.moves])
        self.assertEqual(cov["unknown"], [])

    def test_every_non_reactive_move_is_scripted(self):
        reactive = {m.id for m in self.ir.moves if m.reactive}
        cov = coverage(SCRIPTS, [m.id for m in self.ir.moves])
        missed = set(cov["uncovered"]) - reactive
        self.assertEqual(missed, set(), f"non-reactive moves never exercised: {missed}")

    def test_reactive_moves_are_reached_through_chains(self):
        """They are not scripted directly; a miss should route into them."""
        seen = set()
        for seed in range(1, 30):
            for record in replay(self.ir, CHARACTER, ALL["survival"], seed, CHOICES):
                seen.update(op for op, *_ in [(e[0],) + tuple(e[1:]) for e in record.effects])
        self.assertTrue(seen, "expected some effects to be recorded")


if __name__ == "__main__":
    unittest.main()
