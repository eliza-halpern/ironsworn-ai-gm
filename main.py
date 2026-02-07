import os
import json
from dotenv import load_dotenv
from pydantic import ValidationError
from core_architecture import ActionProposal, OutcomeType
from phase1_mechanics import IronswornMechanics
from phase1_rulebook import IronswornRulebook

# Import your new models
from ironsworn_models import IronswornCharacter, StatName, Rank, Condition

# 1. Environment Setup
load_dotenv()
if not os.getenv("OPENAI_API_KEY"):
    print("⚠️  WARNING: No API Key found. (This is okay for Phase 1 testing)")
else:
    print("✅ Secure environment loaded.")

print("\n--- TEST 1: Creating a Valid Character ---")
try:
    # Create "Kara", a typical Ironsworn protagonist
    hero = IronswornCharacter(
        name="Kara the Ironbound",
        stats={
            StatName.EDGE: 3,
            StatName.HEART: 2,
            StatName.IRON: 1,
            StatName.SHADOW: 2,
            StatName.WITS: 1,
        },
        bonds=5,  # 5 ticks of progress
        xp_earned=2,
    )

    # Simulate taking some damage
    hero.health.current = 3

    # Simulate gaining a debility
    hero.debilities.add(Condition.WOUNDED)

    print(f"✅ Success! Created {hero.name}")
    print(f"   Health: {hero.health.current}/{hero.health.max_value}")
    print(f"   Status: {hero.debilities}")
    print(f"   Data Dump:\n{hero.model_dump_json(indent=2)}")

except ValidationError as e:
    print(f"❌ Failed to create hero: {e}")

print("\n--- TEST 2: The 'Crash Proof' Check ---")
print("Attempting to give a character 10 Health (Max is 5)...")
try:
    cheater = IronswornCharacter(
        name="Cheater",
        health={"current": 10, "max_value": 5},  # This violates the 'le=5' rule
    )
    print("❌ ERROR: The system allowed invalid health! (Validation failed)")
except ValidationError as e:
    print("✅ PASSED: The system caught the error!")
    # Use standard library pprint or just print the error details
    print(f"   Error Message: {e.errors()[0]['msg']}")

print("\n--- TEST 3: Enum Strictness ---")
print("Attempting to add a fake stat 'Laziness'...")
try:
    broken = IronswornCharacter(
        name="Broken",
        stats={
            StatName.EDGE: 1,
            "laziness": 5,  # This is not in the Enum
            StatName.IRON: 1,
            StatName.SHADOW: 1,
            StatName.WITS: 1,
        },
    )
except ValidationError as e:
    print("✅ PASSED: System rejected the fake stat.")
print("\n--- TEST 4: Mechanics Engine ---")
mech = IronswornMechanics()

# Scenario: Trying to 'Face Danger' with +2 Edge
proposal = ActionProposal(
    move_id="face_danger",
    move_name="Face Danger",
    stat_to_roll="edge",
    base_value=2,
    adds=0,
    risk_level="Risky",
    reasoning="Testing mechanics",
)

# Test A: A clear Strong Hit (Manual Dice)
# Action: 4 (d6) + 2 (stat) = 6
# Challenge: 2, 4
# Result: 6 > 2 AND 6 > 4 -> Strong Hit
print("Test A (Strong Hit): ", end="")
result_a = mech.resolve_action(proposal, manual_dice=[4, 2, 4])
if result_a.outcome == OutcomeType.SUCCESS:
    print(f"✅ PASSED ({result_a.outcome.value})")
else:
    print(f"❌ FAILED (Got {result_a.outcome.value})")

# Test B: A Miss with a Match (Complication)
# Action: 1 (d6) + 2 (stat) = 3
# Challenge: 5, 5 (Match!)
# Result: 3 is NOT > 5 -> Miss + Match
print("Test B (Miss + Match): ", end="")
result_b = mech.resolve_action(proposal, manual_dice=[1, 5, 5])
if result_b.outcome == OutcomeType.FAILURE and result_b.match_trigger:
    print(f"✅ PASSED ({result_b.outcome.value} + MATCH)")
else:
    print(f"❌ FAILED (Got {result_b.outcome.value}, Match: {result_b.match_trigger})")

# Test C: Real Random Roll
print("Test C (Random Roll): ", end="")
result_c = mech.resolve_action(proposal)
print(f"Rolled: {result_c.raw_formula} -> {result_c.outcome.value}")

print("\n--- TEST 5: Calculating Odds ---")
# Same stat setup as Test 4: +2 Edge, +0 adds
odds = mech.calculate_odds(stat_val=2, adds=0)
total = sum(odds.values())
print(f"Odds for stat=2, adds=0 (Monte Carlo):")
for outcome_name, prob in odds.items():
    print(f"   {outcome_name}: {prob:.2%}")
print(f"   Total: {total:.4f} (should be ~1.0)")
if 0.99 <= total <= 1.01:
    print("✅ PASSED (probabilities sum to 1.0)")
else:
    print(f"❌ FAILED (probabilities sum to {total})")

print("\n--- TEST 6: Rulebook (moves + oracles) ---")
book = IronswornRulebook()

# Test A: Fetch a specific move (text comes from move trigger in ironsworn.json)
print("Fetching 'Face Danger'...", end=" ")
text = book.get_move_text("face_danger")
if "When you attempt something risky" in text:
    print("✅ PASSED (Found move trigger text)")
else:
    print(f"❌ FAILED (Got: {text[:80]})")

# Test B: Fetch an Oracle table (Action oracle from ironsworn.json)
print("Fetching 'Action' Oracle...", end=" ")
table = book.get_oracle_table("action")
if len(table) > 10:
    print(f"✅ PASSED (Found {len(table)} rows)")
    print(f"   Sample: {table[0]}, {table[1]}, {table[2]}")
else:
    print("❌ FAILED (Table empty or not found)")
