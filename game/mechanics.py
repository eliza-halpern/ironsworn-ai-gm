import random
from typing import List, Dict, Optional, Any
from core.architecture import (
    IMechanics,
    ResolutionResult,
    OutcomeType,
    DieRoll,
    ActionProposal,
)

# Default Ask the Oracle likelihood thresholds (d100, roll <= threshold = "yes").
# Used as fallback when no rulebook is provided.
ORACLE_LIKELIHOODS = {
    "almost_certain": 90,
    "likely": 75,
    "fifty_fifty": 50,
    "50/50": 50,
    "unlikely": 25,
    "small_chance": 10,
}

# Default Pay the Price table (d100). Used as fallback when no rulebook is provided.
_DEFAULT_PAY_THE_PRICE_TABLE = [
    (1, 2, "Roll again and apply that result but make it worse."),
    (3, 5, "A person or community you trusted loses faith in you, or acts against you."),
    (6, 9, "A person or community you care about is exposed to danger."),
    (10, 16, "You are separated from something or someone."),
    (17, 23, "Your action has an unintended effect."),
    (24, 32, "Something of value is lost or destroyed."),
    (33, 41, "The current situation worsens."),
    (42, 50, "A new danger or foe is revealed."),
    (51, 59, "It causes a delay or puts you at a disadvantage."),
    (60, 68, "It is harmful."),
    (69, 76, "It is stressful."),
    (77, 85, "A surprising development complicates your quest."),
    (86, 90, "It wastes resources."),
    (91, 94, "It forces you to act against your best intentions."),
    (95, 98, "A friend, companion, or ally is put in harm's way (or you are, if alone)."),
    (99, 100, "Roll twice more on this table. Both results occur. If they are the same result, make it worse."),
]


class IronswornMechanics(IMechanics):
    def __init__(self, rulebook=None, rng: Optional[random.Random] = None):
        """
        Optionally accepts a rulebook to load tables from ironsworn.json
        instead of using hardcoded fallbacks.

        *rng* is the source of randomness for every roll this engine makes.
        Pass a seeded ``random.Random`` to make a session reproducible; the
        equivalence harness relies on this to replay a transcript through two
        engines and diff the results. Defaults to an unseeded instance.
        """
        self.rng = rng or random.Random()
        if rulebook and hasattr(rulebook, "get_pay_the_price_table"):
            self._pay_the_price_table = rulebook.get_pay_the_price_table()
        else:
            self._pay_the_price_table = _DEFAULT_PAY_THE_PRICE_TABLE

        if rulebook and hasattr(rulebook, "get_oracle_likelihoods"):
            loaded = rulebook.get_oracle_likelihoods()
            # Merge with defaults so "50/50" alias works alongside "fifty_fifty"
            self._oracle_likelihoods = {**ORACLE_LIKELIHOODS, **loaded}
        else:
            self._oracle_likelihoods = ORACLE_LIKELIHOODS
    def resolve_action(
        self, proposal: ActionProposal, manual_dice: Optional[List[int]] = None
    ) -> ResolutionResult:
        """
        Executes a move using standard Ironsworn mechanics:
        Action Score (d6 + stat + adds) vs Challenge Dice (2d10).
        """

        # 1. Roll the Dice (or use manual values for testing)
        if manual_dice:
            action_die = manual_dice[0]
            challenge1 = manual_dice[1]
            challenge2 = manual_dice[2]
        else:
            action_die = self.rng.randint(1, 6)
            challenge1 = self.rng.randint(1, 10)
            challenge2 = self.rng.randint(1, 10)

        # 2. Calculate Action Score
        # Capped at 10 (Ironsworn Rule: Action score can never exceed 10)
        action_score = min(10, action_die + proposal.base_value + proposal.adds)

        # 3. Determine Outcome
        # Strong Hit: Beat both challenge dice
        # Weak Hit: Beat one challenge die
        # Miss: Beat neither
        successes = 0
        if action_score > challenge1:
            successes += 1
        if action_score > challenge2:
            successes += 1

        if successes == 2:
            outcome = OutcomeType.SUCCESS
        elif successes == 1:
            outcome = OutcomeType.PARTIAL
        else:
            outcome = OutcomeType.FAILURE

        # 4. Check for Matches (The "Twist" Mechanic)
        match_trigger = challenge1 == challenge2

        # Promote to critical outcomes on matches (doubles on challenge dice).
        # A match on a hit = Opportunity (Critical Success).
        # A match on a miss = Complication (Critical Failure).
        if match_trigger:
            if outcome == OutcomeType.SUCCESS:
                outcome = OutcomeType.CRITICAL_SUCCESS
            elif outcome == OutcomeType.FAILURE:
                outcome = OutcomeType.CRITICAL_FAILURE

        # 5. Calculate Resource Updates (Hardcoded defaults for now)
        # In a full game, these would be looked up from the move context.
        # Critical outcomes (matches) get amplified momentum swings.
        resource_updates = {}
        if outcome == OutcomeType.CRITICAL_FAILURE:
            # Complication: harsher momentum penalty than a normal miss
            resource_updates["momentum"] = -2
        elif outcome == OutcomeType.FAILURE:
            resource_updates["momentum"] = -1
        elif outcome == OutcomeType.CRITICAL_SUCCESS:
            # Opportunity: extra momentum reward beyond a normal strong hit
            resource_updates["momentum"] = 3
        elif outcome == OutcomeType.SUCCESS:
            resource_updates["momentum"] = 2

        # 6. Build narrative cues for the storyteller LLM
        narrative_cues: List[str] = []
        if match_trigger:
            if outcome == OutcomeType.CRITICAL_SUCCESS:
                narrative_cues.append(
                    "CRITICAL MATCH on a hit -- opportunity! Something unexpectedly favorable happens. "
                    "The hero gains a significant mechanical advantage: bonus momentum and extra progress."
                )
            elif outcome in (OutcomeType.SUCCESS, OutcomeType.PARTIAL):
                narrative_cues.append(
                    "MATCH on a hit -- opportunity! Something unexpectedly favorable happens."
                )
            elif outcome == OutcomeType.CRITICAL_FAILURE:
                narrative_cues.append(
                    "CRITICAL MATCH on a miss -- complication! Something goes catastrophically wrong. "
                    "The hero suffers amplified consequences: extra momentum loss, doubled harm, and lost progress."
                )
            else:
                narrative_cues.append(
                    "MATCH on a miss -- complication! Something goes catastrophically wrong."
                )

        # 7. Construct the Result Object
        return ResolutionResult(
            outcome=outcome,
            score=action_score,
            rolls=[
                DieRoll("d6", action_die, "Action Die"),
                DieRoll("d10", challenge1, "Challenge Die 1"),
                DieRoll("d10", challenge2, "Challenge Die 2"),
            ],
            match_trigger=match_trigger,
            resource_updates=resource_updates,
            narrative_cues=narrative_cues,
            raw_formula=f"d6({action_die}) + {proposal.stat_to_roll}({proposal.base_value}) + adds({proposal.adds}) vs {challenge1}, {challenge2}",
        )

    def resolve_progress_roll(
        self, progress_score: int, manual_dice: Optional[List[int]] = None
    ) -> ResolutionResult:
        """
        Progress roll: progress score vs 2d10 (no action die, no stat).
        Used for End the Fight, Reach Your Destination, Fulfill Your Vow.
        """
        if manual_dice:
            challenge1 = manual_dice[0]
            challenge2 = manual_dice[1]
        else:
            challenge1 = self.rng.randint(1, 10)
            challenge2 = self.rng.randint(1, 10)

        successes = 0
        if progress_score > challenge1:
            successes += 1
        if progress_score > challenge2:
            successes += 1

        if successes == 2:
            outcome = OutcomeType.SUCCESS
        elif successes == 1:
            outcome = OutcomeType.PARTIAL
        else:
            outcome = OutcomeType.FAILURE

        match_trigger = challenge1 == challenge2

        # Promote to critical outcomes on matches
        if match_trigger:
            if outcome == OutcomeType.SUCCESS:
                outcome = OutcomeType.CRITICAL_SUCCESS
            elif outcome == OutcomeType.FAILURE:
                outcome = OutcomeType.CRITICAL_FAILURE

        # Build narrative cues
        narrative_cues: List[str] = []
        if match_trigger:
            if outcome == OutcomeType.CRITICAL_SUCCESS:
                narrative_cues.append(
                    "CRITICAL MATCH on a hit -- opportunity! Something unexpectedly favorable happens. "
                    "The hero gains a significant mechanical advantage: bonus momentum and extra progress."
                )
            elif outcome in (OutcomeType.SUCCESS, OutcomeType.PARTIAL):
                narrative_cues.append(
                    "MATCH on a hit -- opportunity! Something unexpectedly favorable happens."
                )
            elif outcome == OutcomeType.CRITICAL_FAILURE:
                narrative_cues.append(
                    "CRITICAL MATCH on a miss -- complication! Something goes catastrophically wrong. "
                    "The hero suffers amplified consequences: extra momentum loss, doubled harm, and lost progress."
                )
            else:
                narrative_cues.append(
                    "MATCH on a miss -- complication! Something goes catastrophically wrong."
                )

        return ResolutionResult(
            outcome=outcome,
            score=progress_score,
            rolls=[
                DieRoll("progress", progress_score, "Progress Score"),
                DieRoll("d10", challenge1, "Challenge Die 1"),
                DieRoll("d10", challenge2, "Challenge Die 2"),
            ],
            match_trigger=match_trigger,
            resource_updates={},
            narrative_cues=narrative_cues,
            raw_formula=f"progress({progress_score}) vs {challenge1}, {challenge2}",
        )

    def calculate_progress_odds(self, progress_score: int) -> Dict[str, float]:
        """
        Calculates exact outcome probabilities for a progress roll.
        Progress roll: fixed progress_score vs 2d10 (no action die).
        """
        counts: Dict[OutcomeType, int] = {
            OutcomeType.CRITICAL_SUCCESS: 0,
            OutcomeType.SUCCESS: 0,
            OutcomeType.PARTIAL: 0,
            OutcomeType.FAILURE: 0,
            OutcomeType.CRITICAL_FAILURE: 0,
        }
        # Exact enumeration: only 100 combinations of 2d10
        for c1 in range(1, 11):
            for c2 in range(1, 11):
                successes = (1 if progress_score > c1 else 0) + (
                    1 if progress_score > c2 else 0
                )
                match_trigger = c1 == c2
                if successes == 2:
                    outcome = (
                        OutcomeType.CRITICAL_SUCCESS
                        if match_trigger
                        else OutcomeType.SUCCESS
                    )
                elif successes == 1:
                    outcome = OutcomeType.PARTIAL
                else:
                    outcome = (
                        OutcomeType.CRITICAL_FAILURE
                        if match_trigger
                        else OutcomeType.FAILURE
                    )
                counts[outcome] += 1
        n = 100  # 10 * 10 possible combinations
        return {outcome.value: counts[outcome] / n for outcome in OutcomeType}

    def calculate_odds(self, stat_val: int, adds: int) -> Dict[str, float]:
        """
        Calculates exact outcome probabilities for an action roll.
        Enumerates all 600 combinations of d6 (1-6) × d10 (1-10) × d10 (1-10)
        using the same resolution logic as resolve_action.
        Returns a dict mapping outcome names to probabilities (e.g. {'Success': 0.42}).
        """
        counts: Dict[OutcomeType, int] = {
            OutcomeType.CRITICAL_SUCCESS: 0,
            OutcomeType.SUCCESS: 0,
            OutcomeType.PARTIAL: 0,
            OutcomeType.FAILURE: 0,
            OutcomeType.CRITICAL_FAILURE: 0,
        }
        # Exact enumeration: 6 × 10 × 10 = 600 combinations
        for action_die in range(1, 7):
            action_score = min(10, action_die + stat_val + adds)
            for c1 in range(1, 11):
                for c2 in range(1, 11):
                    successes = (1 if action_score > c1 else 0) + (
                        1 if action_score > c2 else 0
                    )
                    match_trigger = c1 == c2
                    if successes == 2:
                        outcome = (
                            OutcomeType.CRITICAL_SUCCESS
                            if match_trigger
                            else OutcomeType.SUCCESS
                        )
                    elif successes == 1:
                        outcome = OutcomeType.PARTIAL
                    else:
                        outcome = (
                            OutcomeType.CRITICAL_FAILURE
                            if match_trigger
                            else OutcomeType.FAILURE
                        )
                    counts[outcome] += 1
        n = 600  # 6 * 10 * 10 possible combinations
        return {outcome.value: counts[outcome] / n for outcome in OutcomeType}

    # ── Fate Moves ─────────────────────────────────────

    def resolve_oracle_roll(
        self, likelihood: str = "50/50", manual_roll: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Ask the Oracle: roll d100 against a likelihood threshold.
        Thresholds are loaded from ironsworn.json when a rulebook is provided,
        falling back to hardcoded defaults otherwise.
        Returns {"answer": "yes"/"no", "roll": int, "threshold": int, "likelihood": str}.
        """
        threshold = self._oracle_likelihoods.get(
            likelihood.lower().replace(" ", "_"), 50
        )
        roll = manual_roll if manual_roll is not None else self.rng.randint(1, 100)
        answer = "yes" if roll <= threshold else "no"
        return {
            "answer": answer,
            "roll": roll,
            "threshold": threshold,
            "likelihood": likelihood,
        }

    def resolve_pay_the_price(
        self, manual_roll: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Pay the Price: roll d100 on the consequence table.
        Table is loaded from ironsworn.json when a rulebook is provided,
        falling back to hardcoded defaults otherwise.
        Returns {"roll": int, "result": str}.
        """
        roll = manual_roll if manual_roll is not None else self.rng.randint(1, 100)
        for low, high, text in self._pay_the_price_table:
            if low <= roll <= high:
                return {"roll": roll, "result": text}
        return {"roll": roll, "result": "The current situation worsens."}
