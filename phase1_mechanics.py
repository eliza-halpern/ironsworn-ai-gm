import random
from typing import List, Dict, Optional
from core_architecture import (
    IMechanics,
    ResolutionResult,
    OutcomeType,
    DieRoll,
    ActionProposal,
)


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
        resource_updates = {}
        if outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE):
            # Typical consequence: Pay the Price (often -Health, -Spirit, or -Momentum)
            # For this PoC, we just flag a momentum burn
            resource_updates["momentum"] = -1
        elif outcome in (OutcomeType.SUCCESS, OutcomeType.CRITICAL_SUCCESS):
            # Typical reward: +Momentum
            resource_updates["momentum"] = 2

        # 6. Build narrative cues for the storyteller LLM
        narrative_cues: List[str] = []
        if match_trigger:
            if outcome in (OutcomeType.CRITICAL_SUCCESS, OutcomeType.SUCCESS, OutcomeType.PARTIAL):
                narrative_cues.append(
                    "MATCH on a hit -- opportunity! Something unexpectedly favorable happens."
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

        # Promote to critical outcomes on matches
        if match_trigger:
            if outcome == OutcomeType.SUCCESS:
                outcome = OutcomeType.CRITICAL_SUCCESS
            elif outcome == OutcomeType.FAILURE:
                outcome = OutcomeType.CRITICAL_FAILURE

        # Build narrative cues
        narrative_cues: List[str] = []
        if match_trigger:
            if outcome in (OutcomeType.CRITICAL_SUCCESS, OutcomeType.SUCCESS, OutcomeType.PARTIAL):
                narrative_cues.append(
                    "MATCH on a hit -- opportunity! Something unexpectedly favorable happens."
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
