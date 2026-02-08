import uuid
import random
from dotenv import load_dotenv
from langfuse import observe, propagate_attributes, get_client

# Import Phase 1 Modules
from ironsworn_models import IronswornCharacter, ProgressTrack, Rank, Asset
from phase1_models import IronswornGameState
from phase1_mechanics import IronswornMechanics
from phase1_rulebook import IronswornRulebook
from phase1_agent import IronswornGMAgent
from phase1_logger import JSONLInteractionLogger
from core_architecture import ActionProposal, OutcomeType

# Load Env
load_dotenv()

# Unique session ID — groups all traces for one game session in Langfuse
SESSION_ID = str(uuid.uuid4())

# Default rank for auto-created tracks (Phase 1 simplification)
DEFAULT_FOE_RANK = Rank.DANGEROUS
DEFAULT_JOURNEY_RANK = Rank.DANGEROUS

# XP awarded per vow rank on completion (Ironsworn rules)
XP_PER_RANK = {
    Rank.TROUBLESOME: 1,
    Rank.DANGEROUS: 2,
    Rank.FORMIDABLE: 3,
    Rank.EXTREME: 4,
    Rank.EPIC: 5,
}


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
    # --- Combat-context guard ---
    # If there's an active combat track, inject context so the LLM knows.
    combat_track = state.get_track("combat")
    enriched_input = user_input
    if combat_track:
        progress = combat_track.progress_score
        if progress >= 8:
            combat_hint = (
                f"[CONTEXT: Active combat — progress {progress}/10 (HIGH). "
                f"The foe is badly wounded. If the player expresses ANY intent to "
                f"finish, end, or deliver a decisive blow, classify as 'end_the_fight'. "
                f"Otherwise use strike/clash.]"
            )
        else:
            combat_hint = (
                f"[CONTEXT: Active combat — progress {progress}/10. "
                f"Combat actions MUST trigger a move (strike, clash, end_the_fight). "
                f"Use end_the_fight ONLY if the player explicitly wants to finish the fight.]"
            )
        enriched_input = f"{combat_hint}\nPlayer: {user_input}"

    # Step 1: Classify
    move_id = gm.perceive_intent(enriched_input, rulebook, state.chat_history)

    # --- Post-classification combat overrides ---
    if combat_track:
        lower_input = user_input.lower()
        progress = combat_track.progress_score

        # "Finish" intent keywords → end_the_fight (deterministic override)
        finish_keywords = [
            "finish", "end the fight", "end this", "killing blow",
            "deliver the final", "final strike", "end him", "end her",
            "end them", "finish him", "finish her", "finish them",
            "put down", "put an end", "coup de grace", "decisive",
            "finish off", "finish this",
        ]
        if any(kw in lower_input for kw in finish_keywords):
            move_id = "end_the_fight"

        # Auto-promote to end_the_fight when progress is maxed
        # and any combat action is attempted (progress 10/10 = fight should end)
        elif progress >= 10 and move_id == "strike":
            move_id = "end_the_fight"

        # Fallback: if LLM returned narrative_only during combat but
        # the input clearly describes an attack, override to strike.
        elif move_id == "narrative_only":
            combat_keywords = [
                "attack", "strike", "hit", "swing", "slash", "stab", "fight",
                "blade", "sword", "weapon", "kill", "slay", "cut", "charge",
                "lunge", "thrust", "punch", "shoot", "arrow", "blow",
            ]
            if any(kw in lower_input for kw in combat_keywords):
                move_id = "strike"

    # Record user message NOW so all subsequent calls see it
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
def resolve_move(gm, proposal, state, mechanics, rulebook=None):
    """
    Top-level trace for dice execution + narration.
    Handles both action rolls and progress rolls.
    """
    # Check if this move uses a progress roll instead of an action roll
    if proposal.move_id in gm.PROGRESS_ROLL_MOVES:
        track_type = gm.PROGRESS_ROLL_MOVES[proposal.move_id]
        best = state.find_best_track(track_type)
        if best:
            _, track = best
            result = mechanics.resolve_progress_roll(track.progress_score)
        else:
            # No active track — fall back to progress roll with 0
            result = mechanics.resolve_progress_roll(0)
    else:
        result = gm.execute_turn(proposal, mechanics)

    # Append state-based narrative cues so the storyteller LLM has context
    if state.get_stat("health") <= 1:
        result.narrative_cues.append("Hero is badly wounded and vulnerable.")
    if state.get_stat("spirit") <= 1:
        result.narrative_cues.append("Hero is shaken and demoralized.")
    combat_track = state.get_track("combat")
    if combat_track and combat_track.progress_score >= 8:
        result.narrative_cues.append("The foe is badly wounded and near defeat.")
    if state.character.debilities:
        conditions = ", ".join(c.value for c in state.character.debilities)
        result.narrative_cues.append(f"Hero suffers from: {conditions}")

    # On a miss, roll Action + Theme oracles for a "Pay the Price" consequence hint
    if rulebook and result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE):
        action_table = rulebook.get_oracle_table("action")
        theme_table = rulebook.get_oracle_table("theme")
        # Only generate hint if both tables are real (not the "Table not found." fallback)
        if action_table != ["Table not found."] and theme_table != ["Table not found."]:
            oracle_hint = f"{random.choice(action_table)} + {random.choice(theme_table)}"
            result.narrative_cues.append(f"Pay the Price oracle hint: {oracle_hint}")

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


def handle_progress_effects(move_id, result, state, gm):
    """
    Post-resolution: create tracks, mark progress, clean up finished tracks.
    Returns a list of human-readable progress messages.
    """
    messages = []
    outcome = result.outcome.value

    is_hit = outcome in ("Success", "Critical Success", "Partial Success")
    is_strong = outcome in ("Success", "Critical Success")

    # --- Track creation moves ---

    if move_id == "enter_the_fray":
        # Create a combat track if one doesn't exist
        if not state.get_track("combat"):
            track = ProgressTrack(
                name="Foe", rank=DEFAULT_FOE_RANK, track_type="combat"
            )
            state.set_track("combat", track)
            messages.append(f"⚔️  Combat started: {track.name} ({track.rank.value})")
        if is_strong:
            # Strong hit: take +2 momentum AND initiative
            result.resource_updates["momentum"] = result.resource_updates.get("momentum", 0) + 2
            messages.append("   ✓ Strong hit: +2 momentum, you have initiative")
        elif outcome == "Partial Success":
            # Weak hit: choose one — we auto-pick +2 momentum (more trackable than "initiative")
            result.resource_updates["momentum"] = result.resource_updates.get("momentum", 0) + 2
            messages.append("   ✓ Weak hit: chose +2 momentum (Bolster your position)")
        messages.append(f"   {state.get_track('combat').progress_display}")

    elif move_id == "undertake_a_journey":
        # Create a journey track if one doesn't exist
        if not state.get_track("journey"):
            track = ProgressTrack(
                name="Journey", rank=DEFAULT_JOURNEY_RANK, track_type="journey"
            )
            state.set_track("journey", track)
            messages.append(f"🗺️  Journey started: {track.name} ({track.rank.value})")

    elif move_id == "swear_an_iron_vow":
        # Create a vow track with a unique key (supports multiple concurrent vows)
        vow_key = state.create_vow_key()
        existing_vows = state.find_tracks_by_type("vow")
        vow_label = "Iron Vow" if not existing_vows else f"Iron Vow ({len(existing_vows) + 1})"
        track = ProgressTrack(
            name=vow_label, rank=Rank.DANGEROUS, track_type="vow"
        )
        state.set_track(vow_key, track)
        messages.append(f"🔥 Vow sworn: {track.name} ({track.rank.value})")
        messages.append(f"   {track.progress_display}")

    # --- Progress marking moves ---

    if move_id in gm.PROGRESS_ON_HIT and is_hit:
        track_type = gm.PROGRESS_ON_HIT[move_id]
        track = state.get_track(track_type)
        if track:
            ticks_added = track.mark_progress()
            boxes_added = ticks_added // 4
            messages.append(
                f"📌 Marked {boxes_added} progress on {track.name}: "
                f"{track.progress_display}"
            )
            # Hint to the player when progress is high enough to attempt resolution
            if track.progress_score >= 8:
                resolve_move_name = {
                    "combat": "End the Fight",
                    "journey": "Reach Your Destination",
                    "vow": "Fulfill Your Vow",
                }.get(track_type, "resolve")
                messages.append(
                    f"   💡 Progress is high ({track.progress_score}/10) — "
                    f"you can try to {resolve_move_name}!"
                )
        else:
            # Auto-create combat track on first Strike/Clash if none exists
            if track_type == "combat":
                track = ProgressTrack(
                    name="Foe", rank=DEFAULT_FOE_RANK, track_type="combat"
                )
                state.set_track("combat", track)
                messages.append(f"⚔️  Combat started: {track.name} ({track.rank.value})")
                ticks_added = track.mark_progress()
                boxes_added = ticks_added // 4
                messages.append(
                    f"📌 Marked {boxes_added} progress: {track.progress_display}"
                )

    # --- Bond progress ---

    if move_id == "forge_a_bond" and is_strong:
        old_bonds = state.character.bonds
        state.character.bonds = min(40, old_bonds + 4)  # 1 box = 4 ticks
        boxes = state.character.bonds // 4
        messages.append(f"🤝 Bond forged! Bonds: {boxes}/10")

    # --- Progress roll resolution (end combat/journey/vow) ---

    if move_id in gm.PROGRESS_ROLL_MOVES:
        track_type = gm.PROGRESS_ROLL_MOVES[move_id]
        best = state.find_best_track(track_type)
        if best:
            track_key, track = best
            messages.append(
                f"🎯 Progress roll: {track.progress_score} vs "
                f"{result.rolls[1].value},{result.rolls[2].value} → {outcome}"
            )
            if is_strong:
                state.remove_track(track_key)
                messages.append(f"✅ {track.name} resolved! Track cleared.")
                # Award XP for completed vows
                if track_type == "vow":
                    xp = XP_PER_RANK.get(track.rank, 0)
                    state.character.xp_earned += xp
                    messages.append(
                        f"🌟 Earned {xp} XP for completing a {track.rank.value} vow "
                        f"(total: {state.character.xp_earned} XP)"
                    )
            elif outcome == "Partial Success":
                messages.append(f"⚠️  {track.name}: resolved with a cost.")
                state.remove_track(track_key)
                # Award XP for completed vows (weak hit still completes)
                if track_type == "vow":
                    xp = XP_PER_RANK.get(track.rank, 0)
                    state.character.xp_earned += xp
                    messages.append(
                        f"🌟 Earned {xp} XP for completing a {track.rank.value} vow "
                        f"(total: {state.character.xp_earned} XP)"
                    )
            else:
                messages.append(
                    f"❌ {track.name}: not yet resolved. {track.progress_display}"
                )

    return messages


# ──────────────────────────────────────────────
# The Game Loop (I/O lives here, tracing lives above)
# ──────────────────────────────────────────────


def run_game():
    print("\n⚔️  INITIALIZING IRONSWORN SYSTEM (PHASE 1) ⚔️")

    # 1. Setup Architecture
    hero = IronswornCharacter(
        name="Kara",
        stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1},
        assets=[
            Asset(
                name="Slayer",
                category="Combat Talent",
                abilities=["When you Strike or Clash, you may add +1."],
                move_bonuses={"strike": 1, "clash": 1},
            ),
            Asset(
                name="Shadow-Walk",
                category="Path",
                abilities=["When you Face Danger or Secure an Advantage by sneaking or hiding, add +1."],
                move_bonuses={"face_danger": 1, "secure_an_advantage": 1},
            ),
        ],
    )
    state = IronswornGameState(hero)

    rulebook = IronswornRulebook()
    mechanics = IronswornMechanics()
    gm = IronswornGMAgent(
        model_name="gpt-4o-mini",
        rulebook=rulebook,
        mechanics=mechanics,
    )
    logger = JSONLInteractionLogger(
        filepath="game_log.jsonl",
        session_id=SESSION_ID,
    )

    print(f"✅ Hero Loaded: {hero.name} (Edge: {hero.stats['edge']})")
    print(f"📊 Langfuse session: {SESSION_ID[:8]}...")
    print(f"📝 Logging turns to: {logger.filepath}")
    print("✅ System Ready. Type 'help' for commands, 'quit' to exit.\n")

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
        last_snapshot = None  # Single-depth undo: snapshot taken before each dice roll

        while True:
            user_input = input(f"\n[{hero.name}] > ")
            if user_input.lower() in ["quit", "exit"]:
                break

            # Help command
            if user_input.lower() in ["help", "?"]:
                print("\n   Available commands:")
                print("   status / tracks   — Show character stats, conditions, and progress tracks")
                print("   undo              — Revert the last dice roll and its effects")
                print("   oracle            — List available oracle tables")
                print("   oracle <table>    — Roll on an oracle table (e.g. 'oracle action')")
                print("   rules <keyword>   — Search moves by keyword (e.g. 'rules danger')")
                print("   help / ?          — Show this help message")
                print("   quit / exit       — End the session")
                print("\n   Anything else is sent to the GM as a player action or dialogue.")
                continue

            # Undo last move
            if user_input.lower() == "undo":
                if last_snapshot:
                    state.load_snapshot(last_snapshot)
                    last_snapshot = None
                    print("   ⏪ Undid last move. State restored.")
                else:
                    print("   ⚠️  Nothing to undo.")
                continue

            # Show active tracks on request
            if user_input.lower() in ["status", "tracks"]:
                print(f"\n   ❤️  Health: {state.get_stat('health')}/5")
                print(f"   🧠 Spirit: {state.get_stat('spirit')}/5")
                print(f"   🎒 Supply: {state.get_stat('supply')}/5")
                mom_max = state.effective_momentum_max
                print(f"   ⚡ Momentum: {state.get_stat('momentum')} (max: {mom_max})")
                print(f"   🤝 Bonds: {state.character.bonds // 4}/10")
                print(f"   🌟 XP: {state.character.xp_earned} earned / {state.character.xp_spent} spent")
                if state.character.debilities:
                    conditions = ", ".join(c.value for c in state.character.debilities)
                    print(f"   🩹 Conditions: {conditions} (momentum max: {mom_max})")
                if state.character.assets:
                    asset_names = ", ".join(a.name for a in state.character.assets)
                    print(f"   🛡️  Assets: {asset_names}")
                for ttype, track in state.progress_tracks.items():
                    print(f"   📌 {track.name}: {track.progress_display}")
                if not state.progress_tracks:
                    print("   (No active progress tracks)")
                continue

            # Oracle table roll
            if user_input.lower().startswith("oracle"):
                parts = user_input.split(maxsplit=1)
                if len(parts) < 2:
                    # List available tables
                    tables = sorted(rulebook.oracles_index.keys()) if rulebook.oracles_index else []
                    if tables:
                        print(f"   🎲 Available oracle tables: {', '.join(tables)}")
                        print("   Usage: oracle <table_name>")
                    else:
                        print("   ⚠️  No oracle tables loaded (check ironsworn.json).")
                else:
                    table_name = parts[1].strip()
                    table = rulebook.get_oracle_table(table_name)
                    roll = random.choice(table)
                    print(f"   🎲 Oracle ({table_name}): {roll}")
                continue

            # Rules search
            if user_input.lower().startswith("rules"):
                parts = user_input.split(maxsplit=1)
                if len(parts) < 2 or not parts[1].strip():
                    print("   Usage: rules <keyword>  (e.g. 'rules danger')")
                else:
                    query = parts[1].strip()
                    matches = rulebook.search_rules(query)
                    if not matches:
                        print(f"   No moves matching '{query}'.")
                    else:
                        for m in matches:
                            text = rulebook.get_move_text(m)
                            print(f"   📖 {m}: {text[:120]}...")
                continue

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
                logger.log_narrative(user_input, reply)
                continue

            # B. Show proposal and get confirmation (now includes odds)
            move_id = turn["move_id"]
            proposal: ActionProposal = turn["proposal"]
            print(f"   💡 Identified Move: {move_id}")

            # For progress rolls, show the progress score instead of stat
            if move_id in gm.PROGRESS_ROLL_MOVES:
                track_type = gm.PROGRESS_ROLL_MOVES[move_id]
                best = state.find_best_track(track_type)
                if best:
                    _, track = best
                    print(
                        f"   🎯 Progress Roll: {track.progress_score} vs 2d10 "
                        f"({track.name}: {track.progress_display})"
                    )
                else:
                    print("   ⚠️  No active track for this move!")
            else:
                print(
                    f"   🎲 Proposal: Roll +{proposal.stat_to_roll.upper()} ({proposal.base_value})"
                )
                print(f"   📊 Risk: {proposal.risk_level}")
                print(f"   💬 {proposal.reasoning}")

            confirm = input("      Proceed? [Y/n] > ")
            if confirm.lower() == "n":
                print("Action cancelled.")
                continue

            # C. Snapshot state before dice roll (for undo), then Execute + Narrate
            last_snapshot = state.create_snapshot()
            result, story = resolve_move(gm, proposal, state, mechanics, rulebook)

            # D. Apply resource updates to character state
            changes = apply_resource_updates(state, result)

            # E. Handle progress effects (track creation, marking, resolution)
            progress_msgs = handle_progress_effects(move_id, result, state, gm)

            # E2. Check for new conditions (debilities) after resource changes
            condition_msgs = state.check_and_apply_conditions()

            # F. Output
            print(f"\n📝 {story}")
            print(
                f"   (Mech: {result.outcome.value} | Score {result.score} vs "
                f"{result.rolls[1].value},{result.rolls[2].value})"
            )
            if changes:
                print(f"   📈 {' | '.join(changes)}")
            for msg in progress_msgs:
                print(f"   {msg}")
            for msg in condition_msgs:
                print(f"   {msg}")

            # Update log and record GM response
            state.log_history.append(f"Action: {user_input} -> {result.outcome.value}")
            state.chat_history.append({"role": "assistant", "content": story})
            logger.log_turn(user_input, proposal, result, story)

    # Flush all pending Langfuse traces before exiting
    get_client().flush()
    print("📊 Traces flushed to Langfuse. Session complete.")


if __name__ == "__main__":
    run_game()
