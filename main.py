import uuid
from dotenv import load_dotenv
from langfuse import observe, propagate_attributes, get_client

# Import Phase 1 Modules
from ironsworn_models import IronswornCharacter
from phase1_models import IronswornGameState
from phase1_mechanics import IronswornMechanics
from phase1_rulebook import IronswornRulebook
from phase1_agent import IronswornGMAgent
from core_architecture import ActionProposal

# Load Env
load_dotenv()

# Unique session ID — groups all traces for one game session in Langfuse
SESSION_ID = str(uuid.uuid4())


# ──────────────────────────────────────────────
# Traced pipeline steps
# ──────────────────────────────────────────────


@observe(name="opening_scene")
def traced_opening_scene(gm, hero_name):
    """Top-level trace for the opening scene LLM call."""
    return gm.deliver_opening_scene(hero_name)


@observe(name="game_turn")
def process_turn(gm, user_input, state, rulebook, hero):
    """
    Top-level trace for intent classification + narrative/proposal.
    Returns a dict describing what happened so the main loop can handle I/O.
    """
    # Step 1: Classify
    move_id = gm.perceive_intent(user_input, rulebook, state.chat_history)

    # Record user message NOW so all subsequent calls see it
    # (matches original ordering — perceive_intent builds its own message list)
    state.chat_history.append({"role": "user", "content": user_input})

    if move_id == "narrative_only":
        reply = gm.respond_narrative(
            user_input, state.log_history, hero.name, state.chat_history
        )
        return {"type": "narrative", "move_id": move_id, "reply": reply}

    # Step 2: Propose (deterministic stat selection + rulebook lookup + odds calc)
    proposal = gm.propose_action(move_id, state)
    return {"type": "move", "move_id": move_id, "proposal": proposal}


@observe(name="resolve_move")
def resolve_move(gm, proposal, state, mechanics):
    """
    Top-level trace for dice execution + narration.
    Split from process_turn because the player confirms between them.
    """
    result = gm.execute_turn(proposal, mechanics)
    story = gm.narrate_outcome(result, state.log_history, state.chat_history)
    return result, story


def apply_resource_updates(state, result):
    """
    Applies resource_updates from the ResolutionResult to the game state.
    Returns a list of human-readable change descriptions.
    """
    changes = []
    for resource, delta in result.resource_updates.items():
        new_val = state.update_resource(resource, delta)
        direction = "+" if delta > 0 else ""
        changes.append(f"{resource.title()} {direction}{delta} → {new_val}")
    return changes


# ──────────────────────────────────────────────
# The Game Loop (I/O lives here, tracing lives above)
# ──────────────────────────────────────────────


def run_game():
    print("\n⚔️  INITIALIZING IRONSWORN SYSTEM (PHASE 1) ⚔️")

    # 1. Setup Architecture
    hero = IronswornCharacter(
        name="Kara", stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1}
    )
    state = IronswornGameState(hero)

    rulebook = IronswornRulebook()
    mechanics = IronswornMechanics()
    gm = IronswornGMAgent(
        model_name="gpt-4o-mini",
        rulebook=rulebook,
        mechanics=mechanics,
    )

    print(f"✅ Hero Loaded: {hero.name} (Edge: {hero.stats['edge']})")
    print(f"📊 Langfuse session: {SESSION_ID[:8]}...")
    print("✅ System Ready. Type 'quit' to exit.\n")

    # All traced calls within this block inherit session_id and user_id
    with propagate_attributes(
        session_id=SESSION_ID,
        user_id=hero.name,
    ):
        # Opening scene
        print("   🔍 GM is setting the scene...", end="\r")
        opening = traced_opening_scene(gm, hero.name)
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

            # A. Classify intent + handle narrative or build proposal
            print("   🔍 GM is thinking...", end="\r")
            turn = process_turn(gm, user_input, state, rulebook, hero)

            if turn["type"] == "narrative":
                reply = turn["reply"]
                if reply:
                    print(f"\n🗣️  GM: {reply}")
                    state.chat_history.append({"role": "assistant", "content": reply})
                else:
                    print("🗣️  GM: (No response—check API key.)")
                continue

            # B. Show proposal and get confirmation (now includes odds)
            move_id = turn["move_id"]
            proposal: ActionProposal = turn["proposal"]
            print(f"   💡 Identified Move: {move_id}")
            print(
                f"   🎲 Proposal: Roll +{proposal.stat_to_roll.upper()} ({proposal.base_value})"
            )
            print(f"   📊 Risk: {proposal.risk_level}")

            confirm = input("      Proceed? [Y/n] > ")
            if confirm.lower() == "n":
                print("Action cancelled.")
                continue

            # C. Execute + Narrate
            result, story = resolve_move(gm, proposal, state, mechanics)

            # D. Apply resource updates to character state
            changes = apply_resource_updates(state, result)

            # E. Output
            print(f"\n📝 {story}")
            print(
                f"   (Mech: {result.outcome.value} | Score {result.score} vs "
                f"{result.rolls[1].value},{result.rolls[2].value})"
            )
            if changes:
                print(f"   📈 {' | '.join(changes)}")

            # Update log and record GM response
            state.log_history.append(f"Action: {user_input} -> {result.outcome.value}")
            state.chat_history.append({"role": "assistant", "content": story})

    # Flush all pending Langfuse traces before exiting
    get_client().flush()
    print("📊 Traces flushed to Langfuse. Session complete.")


if __name__ == "__main__":
    run_game()
