import random
from typing import List, Dict, Optional, Tuple
from core_architecture import (
    IMechanics,
    ResolutionResult,
    OutcomeType,
    DieRoll,
    ActionProposal,
)
from ironsworn_models import IronswornCharacter, StatName

# Monte Carlo sample size for calculate_odds (higher = more accurate, slower)
ODDS_SIMULATION_TRIALS = 100_000


class IronswornMechanics(IMechanics):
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
            action_die = random.randint(1, 6)
            challenge1 = random.randint(1, 10)
            challenge2 = random.randint(1, 10)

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

        # Crit logic: Ironsworn doesn't have "Crit Success" vs "Crit Fail" as distinct data types
        # in the standard rules, but a Match on a Miss is a distinct narrative severity.
        # We handle this by flagging match_trigger=True.

        # 5. Calculate Resource Updates (Hardcoded defaults for now)
        # In a full game, these would be looked up from the move context.
        resource_updates = {}
        if outcome == OutcomeType.FAILURE:
            # Typical consequence: Pay the Price (often -Health, -Spirit, or -Momentum)
            # For this PoC, we just flag a momentum burn
            resource_updates["momentum"] = -1
        elif outcome == OutcomeType.SUCCESS:
            # Typical reward: +Momentum
            resource_updates["momentum"] = 2

        # 6. Construct the Result Object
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
            challenge1 = random.randint(1, 10)
            challenge2 = random.randint(1, 10)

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
        Estimates outcome probabilities via Monte Carlo simulation.
        Uses the same resolution logic as resolve_action (d6 + stat + adds vs 2d10).
        Returns a dict mapping outcome names to probabilities (e.g. {'Success': 0.42}).
        """
        counts: Dict[OutcomeType, int] = {
            OutcomeType.CRITICAL_SUCCESS: 0,
            OutcomeType.SUCCESS: 0,
            OutcomeType.PARTIAL: 0,
            OutcomeType.FAILURE: 0,
            OutcomeType.CRITICAL_FAILURE: 0,
        }
        for _ in range(ODDS_SIMULATION_TRIALS):
            action_die = random.randint(1, 6)
            challenge1 = random.randint(1, 10)
            challenge2 = random.randint(1, 10)
            action_score = min(10, action_die + stat_val + adds)
            successes = (1 if action_score > challenge1 else 0) + (
                1 if action_score > challenge2 else 0
            )
            match_trigger = challenge1 == challenge2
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
        n = ODDS_SIMULATION_TRIALS
        return {outcome.value: counts[outcome] / n for outcome in OutcomeType}
