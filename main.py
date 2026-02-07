import os
import json
from dotenv import load_dotenv
from pydantic import ValidationError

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
