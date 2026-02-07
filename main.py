import os
from dotenv import load_dotenv

# Import Phase 1 Modules
from ironsworn_models import IronswornCharacter, StatName
from phase1_models import IronswornGameState
from phase1_mechanics import IronswornMechanics
from phase1_rulebook import IronswornRulebook
from phase1_agent import IronswornGMAgent
from core_architecture import ActionProposal, ResolutionResult

# Load Env
load_dotenv()


# --- THE GAME LOOP ---
def run_game():
    print("\n⚔️  INITIALIZING IRONSWORN SYSTEM (PHASE 1) ⚔️")

    # 1. Setup Architecture
    hero = IronswornCharacter(
        name="Kara", stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1}
    )
    state = IronswornGameState(hero)

    rulebook = IronswornRulebook()
    mechanics = IronswornMechanics()
    gm = IronswornGMAgent(model_name="gpt-4o-mini")  # Use mini for speed/cost

    print(f"✅ Hero Loaded: {hero.name} (Edge: {hero.stats['edge']})")
    print("✅ System Ready. Type 'quit' to exit.\n")

    # Initial context for the user (opening scene; None if API fails)
    print("   🔍 GM is setting the scene...", end="\r")
    opening = gm.deliver_opening_scene(hero.name)
    if opening:
        print(f"\n📝 {opening}\n")
        state.chat_history.append({"role": "assistant", "content": opening})
    else:
        print("\n📝 (No opening scene—check API key or use a move to start.)\n")

    # 2. Main Loop
    while True:
        user_input = input(f"\n[{hero.name}] > ")
        if user_input.lower() in ["quit", "exit"]:
            break

        # A. Perceive (adds user_input explicitly in its own message list)
        print("   🔍 GM is thinking...", end="\r")
        move_id = gm.perceive_intent(user_input, rulebook, state.chat_history)

        # Record user message NOW so all subsequent calls see it
        state.chat_history.append({"role": "user", "content": user_input})

        if move_id == "narrative_only":
            reply = gm.respond_narrative(
                user_input, state.log_history, hero.name, state.chat_history
            )
            if reply:
                print(f"\n🗣️  GM: {reply}")
                state.chat_history.append({"role": "assistant", "content": reply})
            else:
                print("🗣️  GM: (No response—check API key.)")
            continue

        print(f"   💡 Identified Move: {move_id}")

        # B. Propose
        proposal = gm.propose_action(move_id, state)
        print(
            f"   🎲 Proposal: Roll +{proposal.stat_to_roll.upper()} ({proposal.base_value})"
        )

        confirm = input("      Proceed? [Y/n] > ")
        if confirm.lower() == "n":
            print("Action cancelled.")
            continue

        # C. Execute
        result = gm.execute_turn(proposal, mechanics)

        # D. Narrate (chat_history already has the current user input)
        story = gm.narrate_outcome(result, state.log_history, state.chat_history)

        # E. Output
        print(f"\n📝 {story}")
        print(
            f"   (Mech: {result.outcome.value} | Score {result.score} vs {result.rolls[1].value},{result.rolls[2].value})"
        )

        # Update log and record GM response
        state.log_history.append(f"Action: {user_input} -> {result.outcome.value}")
        state.chat_history.append({"role": "assistant", "content": story})


if __name__ == "__main__":
    run_game()
