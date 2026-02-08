import uuid
import random
from dotenv import load_dotenv
from langfuse import observe, propagate_attributes, get_client

# Import Phase 1 Modules
from ironsworn_models import IronswornCharacter, ProgressTrack, Rank, Asset, Condition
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


# Default harm/stress caused by combat misses (Phase 1 simplification).
# In Ironsworn, the actual amount comes from "Pay the Price".
HARM_ON_MISS = {}  # Combat miss harm removed — Pay the Price handles it per RAW
STRESS_ON_MISS = {}  # Compel miss stress removed — Pay the Price handles it per RAW

# Stat options for reactive suffer moves (highest is auto-selected)
SUFFER_MOVE_STATS = {
    "endure_harm": ["health", "iron"],
    "endure_stress": ["spirit", "heart"],
    "face_death": ["heart"],
    "face_desolation": ["heart"],
}

# Spirit cost when forsaking a vow, by rank (Ironsworn rules)
FORSAKE_VOW_SPIRIT_COST = {
    Rank.TROUBLESOME: 1,
    Rank.DANGEROUS: 2,
    Rank.FORMIDABLE: 3,
    Rank.EXTREME: 4,
    Rank.EPIC: 5,
}


# ──────────────────────────────────────────────
# Suffer Move System (Reactive Triggers)
# ──────────────────────────────────────────────


def add_miss_consequences(move_id, result):
    """
    Add health/spirit damage to the result's resource_updates for moves
    that cause harm or stress on a miss.
    Critical Failure (match on miss) doubles the harm/stress.
    Must be called BEFORE apply_resource_updates.
    """
    is_miss = result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)
    if not is_miss:
        return

    is_critical = result.outcome == OutcomeType.CRITICAL_FAILURE

    if move_id in HARM_ON_MISS:
        harm = HARM_ON_MISS[move_id]
        if is_critical:
            harm *= 2  # Complication: doubled harm
        result.resource_updates["health"] = (
            result.resource_updates.get("health", 0) - harm
        )

    if move_id in STRESS_ON_MISS:
        stress = STRESS_ON_MISS[move_id]
        if is_critical:
            stress *= 2  # Complication: doubled stress
        result.resource_updates["spirit"] = (
            result.resource_updates.get("spirit", 0) - stress
        )


# Moves that already have hardcoded miss consequences — skip PtP to avoid double-dip
_MOVES_WITH_MISS_CONSEQUENCES = set(HARM_ON_MISS) | set(STRESS_ON_MISS)


def apply_pay_the_price(move_id, result, state, mechanics, max_depth=4):
    """
    On a miss for moves without hardcoded harm/stress, roll the Pay the Price
    table and apply mechanical consequences.  Returns a list of display messages.
    """
    is_miss = result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)
    if not is_miss:
        return []

    messages = []
    rolls_remaining = 1
    depth = 0

    while rolls_remaining > 0 and depth < max_depth:
        rolls_remaining -= 1
        depth += 1
        ptp = mechanics.resolve_pay_the_price()
        roll_val = ptp["roll"]
        ptp_text = ptp["result"]
        messages.append(f"Pay the Price (d100: {roll_val}): {ptp_text}")

        if 1 <= roll_val <= 2:
            # "Roll again and apply that result but make it worse."
            rolls_remaining += 1
        elif 51 <= roll_val <= 59:
            # "It causes a delay or puts you at a disadvantage."
            state.update_resource("momentum", -1)
            messages.append(f"  Momentum -1 -> {state.get_stat('momentum')}")
        elif 60 <= roll_val <= 68:
            # "It is harmful."
            state.update_resource("health", -1)
            messages.append(f"  Health -1 -> {state.get_stat('health')}")
            suffer = process_suffer_chain("endure_harm", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 69 <= roll_val <= 76:
            # "It is stressful."
            state.update_resource("spirit", -1)
            messages.append(f"  Spirit -1 -> {state.get_stat('spirit')}")
            suffer = process_suffer_chain("endure_stress", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 86 <= roll_val <= 90:
            # "It wastes resources."
            state.update_resource("supply", -1)
            messages.append(f"  Supply -1 -> {state.get_stat('supply')}")
            if state.get_stat("supply") == 0:
                suffer = process_suffer_chain("out_of_supply", state, mechanics)
                messages.extend(f"  {m}" for m in suffer)
        elif 95 <= roll_val <= 98:
            # "A friend, companion, or ally is put in harm's way"
            companion = state.get_companion()
            if companion:
                state.update_companion_health(companion.name, -1)
                messages.append(
                    f"  {companion.name} takes 1 harm! (Health: {companion.health}/5)"
                )
                suffer = process_suffer_chain("companion_endure_harm", state, mechanics)
                messages.extend(f"  {m}" for m in suffer)
            else:
                state.update_resource("health", -1)
                messages.append(
                    f"  Health -1 -> {state.get_stat('health')} "
                    "(no ally — you take the harm)"
                )
                suffer = process_suffer_chain("endure_harm", state, mechanics)
                messages.extend(f"  {m}" for m in suffer)
        elif 99 <= roll_val <= 100:
            # "Roll twice more on this table. Both results occur."
            rolls_remaining += 2
        # All other results (3-50, 77-85, 91-94) are narrative-only —
        # the narrator/GM weaves them into the fiction.

    return messages


def trigger_suffer_move(move_id, state, mechanics):
    """
    Fire a single reactive suffer move, bypassing LLM classification.
    Returns (messages: List[str], chain_move_id: Optional[str]).
    chain_move_id is set if this move's outcome triggers another suffer move.
    """
    messages = []
    chain_move_id = None

    # --- Non-roll suffer moves ---

    if move_id == "out_of_supply":
        if Condition.UNPREPARED not in state.character.debilities:
            state.character.debilities.add(Condition.UNPREPARED)
            messages.append("   📦 Out of Supply: marked Unprepared")
        else:
            messages.append(
                "   📦 Out of Supply: already Unprepared "
                "— overflow converted to -1 health"
            )
            state.update_resource("health", -1)
        return messages, None

    if move_id == "face_a_setback":
        messages.append(
            "   ⬇️  Face a Setback: momentum at minimum, overflow converted to -1 health"
        )
        state.update_resource("health", -1)
        return messages, None

    # --- Companion Endure Harm (special: rolls +companion health) ---

    if move_id == "companion_endure_harm":
        companion = state.get_companion()
        if companion is None:
            return messages, None  # No companion — no-op

        comp_health = companion.health
        comp_name = companion.name

        # Build proposal and roll +companion's current health
        proposal = ActionProposal(
            move_id=move_id,
            move_name="Companion Endure Harm",
            stat_to_roll="companion_health",
            base_value=comp_health,
            adds=0,
            risk_level="Reactive",
            reasoning=f"Companion suffer move: rolling +{comp_name}'s health ({comp_health})",
        )
        result = mechanics.resolve_action(proposal)
        result.resource_updates = {}

        outcome = result.outcome
        is_hit = outcome in (OutcomeType.SUCCESS, OutcomeType.CRITICAL_SUCCESS)
        is_miss = outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)

        messages.append(
            f"   🐴 Companion Endure Harm ({comp_name}): "
            f"+HEALTH ({comp_health}) → {outcome.value} "
            f"(Score {result.score} vs {result.rolls[1].value},{result.rolls[2].value})"
        )

        if is_hit:
            new_val = state.update_companion_health(comp_name, 1)
            messages.append(f"      ✓ {comp_name} rallies! Health: {new_val}/5")
        elif is_miss:
            if comp_health == 0:
                # Companion is killed or lost — remove the asset
                state.character.assets = [
                    a
                    for a in state.character.assets
                    if not (
                        a.health is not None and a.name.lower() == comp_name.lower()
                    )
                ]
                messages.append(f"      ☠️  {comp_name} is killed or permanently lost!")
            else:
                state.update_resource("momentum", -1)
                messages.append(f"      ✗ Miss: -1 momentum. {comp_name} is in danger.")
        else:  # partial
            messages.append(f"      — {comp_name} is battered but holds on.")

        return messages, chain_move_id

    # --- Roll-based suffer moves ---

    stat_options = SUFFER_MOVE_STATS.get(move_id)
    if not stat_options:
        return messages, None

    # Pick highest stat
    best_stat = max(stat_options, key=lambda s: state.get_stat(s))
    best_val = state.get_stat(best_stat)

    # Build proposal and roll
    proposal = ActionProposal(
        move_id=move_id,
        move_name=move_id.replace("_", " ").title(),
        stat_to_roll=best_stat,
        base_value=best_val,
        adds=0,
        risk_level="Reactive",
        reasoning=f"Suffer move: rolling +{best_stat}",
    )
    result = mechanics.resolve_action(proposal)
    # Clear default resource_updates — suffer moves have their own
    result.resource_updates = {}

    outcome = result.outcome
    is_hit = outcome in (OutcomeType.SUCCESS, OutcomeType.CRITICAL_SUCCESS)
    is_miss = outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)

    move_label = move_id.replace("_", " ").title()
    messages.append(
        f"   🩸 {move_label}: +{best_stat.upper()} ({best_val}) → "
        f"{outcome.value} "
        f"(Score {result.score} vs {result.rolls[1].value},{result.rolls[2].value})"
    )

    # --- Move-specific outcomes ---

    if move_id == "endure_harm":
        if is_hit:
            # Choose: shake it off (+1 health, -1 momentum) or embrace pain (+1 momentum)
            # Auto-pick: shake it off if health > 0, otherwise embrace pain
            if state.get_stat("health") > 0:
                state.update_resource("health", 1)
                state.update_resource("momentum", -1)
                messages.append("      ✓ Shake it off: +1 health, -1 momentum")
            else:
                state.update_resource("momentum", 1)
                messages.append("      ✓ Embrace the pain: +1 momentum")
        elif is_miss:
            state.update_resource("momentum", -1)
            messages.append("      ✗ Miss: -1 momentum")
            if state.get_stat("health") == 0:
                debils = state.character.debilities
                if Condition.WOUNDED not in debils and Condition.MAIMED not in debils:
                    debils.add(Condition.WOUNDED)
                    messages.append("      💀 Marked: Wounded")
                elif Condition.WOUNDED in debils and Condition.MAIMED not in debils:
                    debils.add(Condition.MAIMED)
                    messages.append("      💀 Marked: Maimed")
                else:
                    chain_move_id = "face_death"
                    messages.append("      💀 All wound marks used — Face Death!")
        else:  # partial
            messages.append("      — Press on.")

    elif move_id == "endure_stress":
        if is_hit:
            if state.get_stat("spirit") > 0:
                state.update_resource("spirit", 1)
                state.update_resource("momentum", -1)
                messages.append("      ✓ Shake it off: +1 spirit, -1 momentum")
            else:
                state.update_resource("momentum", 1)
                messages.append("      ✓ Embrace the darkness: +1 momentum")
        elif is_miss:
            state.update_resource("momentum", -1)
            messages.append("      ✗ Miss: -1 momentum")
            if state.get_stat("spirit") == 0:
                debils = state.character.debilities
                if Condition.SHAKEN not in debils and Condition.CORRUPTED not in debils:
                    debils.add(Condition.SHAKEN)
                    messages.append("      💀 Marked: Shaken")
                elif Condition.SHAKEN in debils and Condition.CORRUPTED not in debils:
                    debils.add(Condition.CORRUPTED)
                    messages.append("      💀 Marked: Corrupted")
                else:
                    chain_move_id = "face_desolation"
                    messages.append("      💀 All spirit marks used — Face Desolation!")
        else:  # partial
            messages.append("      — Press on.")

    elif move_id == "face_death":
        if is_hit:
            messages.append(
                "      ✓ Death rejects you. You are cast back into the mortal world."
            )
        elif is_miss:
            messages.append("      ☠️  You are dead.")
        else:  # partial
            messages.append(
                "      ⚠️  Death demands something of you in exchange for your life. "
                "Envision what it wants."
            )

    elif move_id == "face_desolation":
        if is_hit:
            messages.append("      ✓ You resist despair and press on.")
        elif is_miss:
            messages.append("      💔 You succumb to despair or horror. You are lost.")
        else:  # partial
            messages.append(
                "      ⚠️  Your spirit breaks, but not before a final act — "
                "or a dark vision haunts you."
            )

    return messages, chain_move_id


def process_suffer_chain(initial_move_id, state, mechanics, max_depth=5):
    """
    Run a suffer move and follow any chain reactions.
    max_depth prevents infinite loops.
    Returns a flat list of all messages from the chain.
    """
    all_messages = []
    current_move = initial_move_id
    depth = 0

    while current_move and depth < max_depth:
        messages, chain_move = trigger_suffer_move(current_move, state, mechanics)
        all_messages.extend(messages)
        current_move = chain_move
        depth += 1

    return all_messages


# Terminal game-over phrases from Face Death / Face Desolation misses
_GAME_OVER_PHRASES = ("You are dead.", "You succumb to despair. You are lost.")


def is_game_over(suffer_messages):
    """Check if any suffer chain message indicates a terminal game-over."""
    return any(
        phrase in msg for msg in suffer_messages for phrase in _GAME_OVER_PHRASES
    )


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
            "finish",
            "end the fight",
            "end this",
            "killing blow",
            "deliver the final",
            "final strike",
            "end him",
            "end her",
            "end them",
            "finish him",
            "finish her",
            "finish them",
            "put down",
            "put an end",
            "coup de grace",
            "decisive",
            "finish off",
            "finish this",
        ]
        if any(kw in lower_input for kw in finish_keywords):
            move_id = "end_the_fight"

        # Auto-promote to end_the_fight when progress is maxed
        # and any combat action is attempted (progress 10/10 = fight should end)
        elif progress >= 10 and move_id == "strike":
            move_id = "end_the_fight"

        # Guard: end_the_fight at very low progress is a near-guaranteed miss.
        # Redirect to strike and let the player build progress first.
        if move_id == "end_the_fight" and progress < 4:
            move_id = "strike"

        # Fallback: if LLM returned narrative_only during combat but
        # the input clearly describes an attack, override to strike.
        elif move_id == "narrative_only":
            combat_keywords = [
                "attack",
                "strike",
                "hit",
                "swing",
                "slash",
                "stab",
                "fight",
                "blade",
                "sword",
                "weapon",
                "kill",
                "slay",
                "cut",
                "charge",
                "lunge",
                "thrust",
                "punch",
                "shoot",
                "arrow",
                "blow",
            ]
            if any(kw in lower_input for kw in combat_keywords):
                move_id = "strike"

    # --- No combat track: enforce enter_the_fray ---
    # Ironsworn rule: you must Enter the Fray before you can Strike or Clash.
    # If the LLM classified as strike/clash but there's no combat track yet,
    # auto-promote to enter_the_fray so combat starts properly.
    if not combat_track and move_id in ("strike", "clash"):
        move_id = "enter_the_fray"

    # If the LLM returned narrative_only but the player clearly describes
    # attacking or harming a foe, promote to enter_the_fray.
    if not combat_track and move_id == "narrative_only":
        lower_input = user_input.lower()
        aggression_keywords = [
            "attack",
            "strike",
            "hit",
            "slash",
            "stab",
            "kill",
            "slay",
            "damage",
            "harm",
            "destroy",
            "smash",
            "crush",
            "blast",
            "burn",
            "shoot",
            "cut",
            "charge",
            "lunge",
            "thrust",
            "punch",
        ]
        if any(kw in lower_input for kw in aggression_keywords):
            move_id = "enter_the_fray"

    # Guard: forsake_your_vow requires an active vow to forsake.
    if move_id == "forsake_your_vow":
        vow_tracks = state.find_tracks_by_type("vow")
        if not vow_tracks:
            move_id = "narrative_pushback"

    # Guard: swear_an_iron_vow for absurd/impossible vows should be pushback.
    if move_id == "swear_an_iron_vow":
        absurd_vow_keywords = ["eat", "cannib", "consume the", "devour"]
        if any(kw in user_input.lower() for kw in absurd_vow_keywords):
            move_id = "narrative_pushback"

    # Record user message NOW so all subsequent calls see it
    state.chat_history.append({"role": "user", "content": user_input})

    if move_id == "narrative_pushback":
        reply = gm.respond_narrative(
            user_input, state.log_history, hero.name, state.chat_history
        )
        return {"type": "pushback", "move_id": move_id, "reply": reply}

    if move_id == "narrative_only":
        reply = gm.respond_narrative(
            user_input, state.log_history, hero.name, state.chat_history
        )
        return {"type": "narrative", "move_id": move_id, "reply": reply}

    # Step 2: Propose (agentic stat selection + rulebook lookup + odds calc)
    proposal = gm.propose_action(move_id, state, user_input)

    # Apply Turn the Tide +1 adds if the bonus is active
    if (
        move_id in ("strike", "clash")
        and hasattr(state, "_turn_the_tide_bonus")
        and state._turn_the_tide_bonus
    ):
        proposal.adds += 1
        proposal.reasoning += "\n+1 from Turn the Tide!"

    return {"type": "move", "move_id": move_id, "proposal": proposal}


@observe(name="resolve_move")
def resolve_move(gm, proposal, state, mechanics, rulebook=None):
    """
    Top-level trace for dice execution + narration.
    Handles both action rolls and progress rolls.
    """
    # Check if this move uses a progress roll instead of an action roll
    if proposal.move_id == "write_your_epilogue":
        # Special: rolls +bonds (stored on character, not in progress_tracks)
        bonds_score = state.character.bonds // 4
        result = mechanics.resolve_progress_roll(bonds_score)
    elif proposal.move_id in gm.PROGRESS_ROLL_MOVES:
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
    if rulebook and result.outcome in (
        OutcomeType.FAILURE,
        OutcomeType.CRITICAL_FAILURE,
    ):
        action_table = rulebook.get_oracle_table("action")
        theme_table = rulebook.get_oracle_table("theme")
        # Only generate hint if both tables are real (not the "Table not found." fallback)
        if action_table != ["Table not found."] and theme_table != ["Table not found."]:
            oracle_hint = (
                f"{random.choice(action_table)} + {random.choice(theme_table)}"
            )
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
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 2
            )
            messages.append("   ✓ Strong hit: +2 momentum, you have initiative")
        elif outcome == "Partial Success":
            # Weak hit: choose one — we auto-pick +2 momentum (more trackable than "initiative")
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 2
            )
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
        vow_label = (
            "Iron Vow" if not existing_vows else f"Iron Vow ({len(existing_vows) + 1})"
        )
        track = ProgressTrack(name=vow_label, rank=Rank.DANGEROUS, track_type="vow")
        state.set_track(vow_key, track)
        messages.append(f"🔥 Vow sworn: {track.name} ({track.rank.value})")
        messages.append(f"   {track.progress_display}")

    # --- Turn the Tide: consume the +1 bonus on strike/clash ---

    if (
        move_id in ("strike", "clash")
        and hasattr(state, "_turn_the_tide_bonus")
        and state._turn_the_tide_bonus
    ):
        # The +1 adds was already applied to the proposal before rolling.
        # Now grant +1 extra momentum on any hit.
        if is_hit:
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 1
            )
            messages.append("⚡ Turn the Tide: +1 bonus momentum on hit!")
        state._turn_the_tide_bonus = False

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

    # --- Draw the Circle (ritual combat) ---

    if move_id == "draw_the_circle":
        if not state.get_track("combat"):
            track = ProgressTrack(
                name="Ritual Duel", rank=DEFAULT_FOE_RANK, track_type="combat"
            )
            state.set_track("combat", track)
            messages.append(
                f"⚔️  Ritual combat started: {track.name} ({track.rank.value})"
            )
        if is_strong:
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 1
            )
            messages.append("   ✓ Strong hit: +1 momentum, choose up to two boasts")
        elif outcome == "Partial Success":
            messages.append(
                "   ✓ Weak hit: choose one boast in exchange for +1 momentum"
            )
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 1
            )

    # --- Bond progress ---

    if move_id == "forge_a_bond" and is_strong:
        old_bonds = state.character.bonds
        state.character.bonds = min(40, old_bonds + 4)  # 1 box = 4 ticks
        boxes = state.character.bonds // 4
        messages.append(f"🤝 Bond forged! Bonds: {boxes}/10")

    if move_id == "test_your_bond":
        if is_strong:
            messages.append("🤝 Bond strengthened! Choose: +1 spirit or +2 momentum")
            # Auto-pick: +2 momentum (more impactful)
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 2
            )
        elif outcome == "Partial Success":
            messages.append("🤝 Bond is fragile — you must prove your loyalty.")
        else:
            # Clear the bond on miss
            old_bonds = state.character.bonds
            if old_bonds >= 4:
                state.character.bonds = old_bonds - 4
                messages.append("💔 Bond broken. -1 bond box.")
            messages.append("💔 Pay the Price for the broken bond.")

    # --- Write Your Epilogue ---

    if move_id == "write_your_epilogue":
        bonds_score = state.character.bonds // 4
        messages.append(
            f"📖 Epilogue roll: bonds {bonds_score}/10 vs "
            f"{result.rolls[1].value},{result.rolls[2].value} → {outcome}"
        )
        if is_strong:
            messages.append("📖 Things come to pass as you had hoped. A fitting end.")
        elif outcome == "Partial Success":
            messages.append(
                "📖 Your life takes an unexpected turn, but not for the worse."
            )
        else:
            messages.append(
                "📖 Your fears are realized. The epilogue is bittersweet or tragic."
            )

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

            # --- Reach a Milestone: auto-trigger on successful resolution ---
            if is_hit and track_type in ("combat", "journey"):
                vow_tracks = state.find_tracks_by_type("vow")
                if vow_tracks:
                    # Pick the vow with the highest progress
                    best_vow_key = max(
                        vow_tracks, key=lambda k: vow_tracks[k].progress_score
                    )
                    vow = vow_tracks[best_vow_key]
                    ticks_added = vow.mark_progress()
                    boxes_added = ticks_added // 4
                    messages.append(
                        f"🏆 Reach a Milestone! Marked {boxes_added} progress on "
                        f"{vow.name}: {vow.progress_display}"
                    )
                    if vow.progress_score >= 8:
                        messages.append(
                            f"   💡 Vow progress is high ({vow.progress_score}/10) — "
                            f"you can try to Fulfill Your Vow!"
                        )

    return messages


def apply_critical_progress_effects(move_id, result, state, gm):
    """
    Apply additional progress-track effects for critical outcomes (matches).
    Called AFTER handle_progress_effects so that normal progress is already marked.

    Critical Success (Opportunity):
      - Extra progress mark on hit-triggered moves (strike, clash, undertake_a_journey).
      - If the move created a track (enter_the_fray, swear_an_iron_vow), mark bonus progress.

    Critical Failure (Complication):
      - Lose progress on the most relevant active track (combat > journey > vow).
    """
    messages = []

    if result.outcome == OutcomeType.CRITICAL_SUCCESS:
        # Extra progress for progress-on-hit moves (already marked once normally)
        if move_id in gm.PROGRESS_ON_HIT:
            track_type = gm.PROGRESS_ON_HIT[move_id]
            track = state.get_track(track_type)
            if track:
                track.mark_progress()
                messages.append(
                    f"⚡ MATCH — Opportunity! Extra progress on {track.name}: "
                    f"{track.progress_display}"
                )

        # Bonus progress on track-creating moves
        if move_id == "enter_the_fray":
            track = state.get_track("combat")
            if track:
                track.mark_progress()
                messages.append(
                    f"⚡ MATCH — Opportunity! Bonus progress on {track.name}: "
                    f"{track.progress_display}"
                )
        elif move_id == "swear_an_iron_vow":
            best_vow = state.find_best_track("vow")
            if best_vow:
                _, vow = best_vow
                vow.mark_progress()
                messages.append(
                    f"⚡ MATCH — Opportunity! Bonus progress on {vow.name}: "
                    f"{vow.progress_display}"
                )

    elif result.outcome == OutcomeType.CRITICAL_FAILURE:
        # Lose progress on the most relevant active track
        for tt in ("combat", "journey"):
            track = state.get_track(tt)
            if track and track.ticks > 0:
                ticks_per_rank = {
                    Rank.TROUBLESOME: 12,
                    Rank.DANGEROUS: 8,
                    Rank.FORMIDABLE: 4,
                    Rank.EXTREME: 2,
                    Rank.EPIC: 1,
                }
                ticks_to_lose = ticks_per_rank.get(track.rank, 4)
                old_score = track.progress_score
                track.ticks = max(0, track.ticks - ticks_to_lose)
                messages.append(
                    f"💥 MATCH — Complication! Lost progress on {track.name} "
                    f"({old_score} -> {track.progress_score}): {track.progress_display}"
                )
                break  # Only regress one track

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
                abilities=[
                    "When you Face Danger or Secure an Advantage by sneaking or hiding, add +1."
                ],
                move_bonuses={"face_danger": 1, "secure_an_advantage": 1},
            ),
        ],
    )
    state = IronswornGameState(hero)

    rulebook = IronswornRulebook()
    mechanics = IronswornMechanics(rulebook=rulebook)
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
        # ── Session Zero: Inciting Incident ──
        # Pass hero info to the agent so the opening scene can reference the character
        gm._opening_hero = {
            "name": hero.name,
            "stats": ", ".join(f"{k}: {v}" for k, v in hero.stats.items()),
        }
        print("   🔍 GM is setting the scene...", end="\r")
        opening = gm.generate_opening_scene(rulebook)
        if opening:
            print(f"\n📝 {opening}\n")
            state.log_history.append(f"Opening Scene: {opening}")
            state.chat_history.append({"role": "assistant", "content": opening})
            print("[SYSTEM] A Vow is required to begin your journey.\n")
        else:
            # Fallback to the simpler opening if the oracle-based one fails
            opening = traced_opening_scene(gm, hero.name)
            if opening:
                print(f"\n📝 {opening}\n")
                state.log_history.append(f"Opening Scene: {opening}")
                state.chat_history.append({"role": "assistant", "content": opening})
                print("[SYSTEM] A Vow is required to begin your journey.\n")
            else:
                print("\n📝 (No opening scene—check API key or use a move to start.)\n")

        # 2. Main Loop
        last_snapshot = None  # Single-depth undo: snapshot taken before each dice roll
        pushback_count = 0  # Escalating consequences for repeated absurd inputs

        while True:
            user_input = input(f"\n[{hero.name}] > ")
            if user_input.lower() in ["quit", "exit"]:
                break

            # Help command
            if user_input.lower() in ["help", "?"]:
                print("\n   Available commands:")
                print(
                    "   status / tracks   — Show character stats, conditions, and progress tracks"
                )
                print(
                    "   undo              — Revert the last dice roll and its effects"
                )
                print(
                    "   oracle            — List available oracle tables and commands"
                )
                print(
                    "   oracle <table>    — Roll on an oracle table (e.g. 'oracle action')"
                )
                print(
                    "   oracle ask [odds] — Ask a yes/no question (likely, 50/50, unlikely, etc.)"
                )
                print("   oracle ptp        — Roll on Pay the Price table")
                print(
                    "   rules <keyword>   — Search moves by keyword (e.g. 'rules danger')"
                )
                print("   advance           — Spend XP to gain or upgrade assets")
                print(
                    "   milestone         — Mark progress on a vow (Reach a Milestone)"
                )
                print("   forsake           — Abandon a sworn vow (Forsake Your Vow)")
                print("   help / ?          — Show this help message")
                print("   quit / exit       — End the session")
                print(
                    "\n   Anything else is sent to the GM as a player action or dialogue."
                )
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
                print(
                    f"   🌟 XP: {state.character.xp_earned} earned / {state.character.xp_spent} spent"
                )
                if state.character.debilities:
                    conditions = ", ".join(c.value for c in state.character.debilities)
                    print(f"   🩹 Conditions: {conditions} (momentum max: {mom_max})")
                if state.character.assets:
                    for a in state.character.assets:
                        health_str = (
                            f" (Health: {a.health}/5)" if a.health is not None else ""
                        )
                        print(f"   🛡️  {a.name} ({a.category}){health_str}")
                for ttype, track in state.progress_tracks.items():
                    print(f"   📌 {track.name}: {track.progress_display}")
                if not state.progress_tracks:
                    print("   (No active progress tracks)")
                continue

            # Oracle table roll / Ask the Oracle
            if user_input.lower().startswith("oracle"):
                parts = user_input.split(maxsplit=2)
                if len(parts) >= 2 and parts[1].lower() == "ask":
                    # Ask the Oracle: yes/no likelihood roll
                    likelihood = parts[2].strip() if len(parts) > 2 else "50/50"
                    oracle_result = mechanics.resolve_oracle_roll(likelihood)
                    answer = oracle_result["answer"].upper()
                    roll_val = oracle_result["roll"]
                    threshold = oracle_result["threshold"]
                    print(
                        f"   🔮 Ask the Oracle ({likelihood}): {answer} "
                        f"(d100: {roll_val}, threshold: {threshold})"
                    )
                elif len(parts) >= 2 and parts[1].lower() == "ptp":
                    # Pay the Price: roll on the consequence table
                    ptp_result = mechanics.resolve_pay_the_price()
                    print(
                        f"   ⚖️  Pay the Price (d100: {ptp_result['roll']}): "
                        f"{ptp_result['result']}"
                    )
                elif len(parts) < 2:
                    # List available tables + oracle commands
                    tables = (
                        sorted(rulebook.oracles_index.keys())
                        if rulebook.oracles_index
                        else []
                    )
                    if tables:
                        print(f"   🎲 Available oracle tables: {', '.join(tables)}")
                    print("   Usage:")
                    print("     oracle <table>             — Roll on an oracle table")
                    print(
                        "     oracle ask [likelihood]    — Yes/no question (almost_certain/likely/50/50/unlikely/small_chance)"
                    )
                    print(
                        "     oracle ptp                 — Roll on Pay the Price table"
                    )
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

            # Advance: spend XP to gain or upgrade assets
            if user_input.lower().startswith("advance"):
                xp_avail = state.character.xp_earned - state.character.xp_spent
                print(
                    f"   🌟 XP available: {xp_avail} ({state.character.xp_earned} earned, {state.character.xp_spent} spent)"
                )
                print("   • Spend 3 XP to add a new asset")
                print("   • Spend 2 XP to upgrade an existing asset")
                parts = user_input.split(maxsplit=2)
                if len(parts) >= 2 and parts[1].lower() == "new":
                    if xp_avail < 3:
                        print("   ⚠️  Not enough XP (need 3).")
                    else:
                        asset_name = parts[2].strip() if len(parts) > 2 else "New Asset"
                        new_asset = Asset(
                            name=asset_name,
                            category="Acquired",
                            abilities=["(Describe this asset's ability)"],
                        )
                        state.character.assets.append(new_asset)
                        state.character.xp_spent += 3
                        print(f"   ✅ Added asset: {asset_name} (spent 3 XP)")
                elif len(parts) >= 2 and parts[1].lower() == "upgrade":
                    if xp_avail < 2:
                        print("   ⚠️  Not enough XP (need 2).")
                    else:
                        # Show upgradeable assets
                        for i, a in enumerate(state.character.assets):
                            print(f"   [{i}] {a.name} ({a.category})")
                        print("   (Upgrade system: 2 XP spent, asset ability added.)")
                        state.character.xp_spent += 2
                        print("   ✅ Upgraded asset (spent 2 XP)")
                continue

            # Milestone: manually mark progress on a vow
            if user_input.lower().startswith("milestone"):
                vow_tracks = state.find_tracks_by_type("vow")
                if not vow_tracks:
                    print("   ⚠️  No active vows to mark progress on.")
                    continue
                # List vows
                vow_items = list(vow_tracks.items())
                for i, (key, track) in enumerate(vow_items):
                    print(f"   [{i}] {track.name}: {track.progress_display}")
                if len(vow_items) == 1:
                    pick = 0
                else:
                    pick_str = input("   Pick a vow number > ")
                    try:
                        pick = int(pick_str)
                    except ValueError:
                        print("   ⚠️  Invalid selection.")
                        continue
                if 0 <= pick < len(vow_items):
                    vow_key, vow = vow_items[pick]
                    ticks_added = vow.mark_progress()
                    boxes_added = ticks_added // 4
                    print(
                        f"   🏆 Reach a Milestone! Marked {boxes_added} progress on "
                        f"{vow.name}: {vow.progress_display}"
                    )
                    if vow.progress_score >= 8:
                        print(
                            f"   💡 Vow progress is high ({vow.progress_score}/10) — "
                            f"you can try to Fulfill Your Vow!"
                        )
                else:
                    print("   ⚠️  Invalid selection.")
                continue

            # Forsake: abandon a sworn vow
            if user_input.lower().startswith("forsake"):
                vow_tracks = state.find_tracks_by_type("vow")
                if not vow_tracks:
                    print("   ⚠️  No active vows to forsake.")
                    continue
                # List vows
                vow_items = list(vow_tracks.items())
                for i, (key, track) in enumerate(vow_items):
                    print(
                        f"   [{i}] {track.name} ({track.rank.value}): {track.progress_display}"
                    )
                if len(vow_items) == 1:
                    pick = 0
                else:
                    pick_str = input("   Pick a vow to forsake > ")
                    try:
                        pick = int(pick_str)
                    except ValueError:
                        print("   ⚠️  Invalid selection.")
                        continue
                if 0 <= pick < len(vow_items):
                    vow_key, vow = vow_items[pick]
                    spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
                    confirm = input(
                        f"   ⚠️  Forsaking {vow.name} will cost -{spirit_cost} spirit. "
                        f"Confirm? [y/N] > "
                    )
                    if confirm.lower() != "y":
                        print("   Cancelled.")
                        continue
                    # Remove the vow
                    state.remove_track(vow_key)
                    print(f"   💔 Vow forsaken: {vow.name}")
                    # Apply spirit damage
                    spirit_before = state.get_stat("spirit")
                    new_spirit = state.update_resource("spirit", -spirit_cost)
                    print(f"   🧠 Spirit -{spirit_cost} → {new_spirit}")
                    # Trigger endure_stress if spirit decreased
                    spirit_after = state.get_stat("spirit")
                    if spirit_after < spirit_before:
                        suffer_msgs = process_suffer_chain(
                            "endure_stress", state, mechanics
                        )
                        for msg in suffer_msgs:
                            print(f"   {msg}")
                    # Check conditions
                    condition_msgs = state.check_and_apply_conditions()
                    for msg in condition_msgs:
                        print(f"   {msg}")
                else:
                    print("   ⚠️  Invalid selection.")
                continue

            # A. Classify intent + handle narrative or build proposal
            print("   🔍 GM is thinking...", end="\r")
            turn = process_turn(gm, user_input, state, rulebook, hero)

            # ── Pushback: absurd/tonally-wrong input
            # META consequence — no Endure Stress save.  Direct damage.
            if turn["type"] == "pushback":
                pushback_count += 1
                reply = turn["reply"] or ""
                print(f"\n🗣️  GM: {reply}")
                if pushback_count >= 3:
                    state.update_resource("spirit", -2)
                    state.update_resource("momentum", -1)
                    print(
                        f"   💀 The weight of your foolishness bears down. "
                        f"Spirit -2 → {state.get_stat('spirit')}, "
                        f"Momentum -1 → {state.get_stat('momentum')}"
                    )
                elif pushback_count >= 2:
                    state.update_resource("spirit", -1)
                    print(
                        f"   ⚠️  A hollow feeling gnaws at your resolve. "
                        f"Spirit -1 → {state.get_stat('spirit')}"
                    )
                else:
                    state.update_resource("spirit", -1)
                    print(
                        f"   ⚠️  The fiction resists. "
                        f"Spirit -1 → {state.get_stat('spirit')}"
                    )
                # Direct condition marking at spirit 0 (no saving throw)
                if state.get_stat("spirit") == 0:
                    debils = state.character.debilities
                    if Condition.SHAKEN not in debils:
                        debils.add(Condition.SHAKEN)
                        print("   💔 Marked: Shaken")
                    elif Condition.CORRUPTED not in debils:
                        debils.add(Condition.CORRUPTED)
                        print("   🖤 Marked: Corrupted")
                    else:
                        print("   💀 Shaken & Corrupted at spirit 0 — Face Desolation!")
                        desolation_msgs = process_suffer_chain(
                            "face_desolation", state, mechanics
                        )
                        for msg in desolation_msgs:
                            print(f"   {msg}")
                        if is_game_over(desolation_msgs):
                            print(
                                "\n   ☠️  Your story ends here. The darkness claims you."
                            )
                            print("   ** GAME OVER **\n")
                            logger.log_narrative(user_input, reply)
                            get_client().flush()
                            return
                state.chat_history.append({"role": "assistant", "content": reply})
                state.log_history.append(f"Pushback: {user_input}")
                logger.log_narrative(user_input, reply)
                continue

            # ── Legitimate narrative
            if turn["type"] == "narrative":
                # Narrative alone doesn't prove engagement — only decay
                # the counter by 1. Real moves (below) fully reset it.
                pushback_count = max(0, pushback_count - 1)
                reply = turn["reply"]
                if reply:
                    print(f"\n🗣️  GM: {reply}")
                    state.chat_history.append({"role": "assistant", "content": reply})
                    state.log_history.append(f"Narrative: {user_input}")
                else:
                    print("🗣️  GM: (No response—check API key.)")
                logger.log_narrative(user_input, reply)
                continue

            # ── Move triggered — reset pushback counter
            pushback_count = 0

            # B. Handle special no-roll moves that can be LLM-classified
            move_id = turn["move_id"]

            # Turn the Tide: no roll, activates +1 bonus for next strike/clash
            if move_id == "turn_the_tide":
                combat_track = state.get_track("combat")
                if not combat_track:
                    print("   ⚠️  Turn the Tide requires an active combat.")
                elif not combat_track.turn_the_tide_available:
                    print("   ⚠️  Turn the Tide already used this fight.")
                else:
                    combat_track.turn_the_tide_available = False
                    state._turn_the_tide_bonus = True
                    print(
                        "   ⚡ Turn the Tide! You seize initiative in a desperate moment.\n"
                        "      Your next Strike or Clash gains +1. On a hit, +1 bonus momentum."
                    )
                continue

            # Forsake Your Vow via LLM classification: auto-select best vow
            if move_id == "forsake_your_vow":
                vow_tracks = state.find_tracks_by_type("vow")
                if not vow_tracks:
                    print("   ⚠️  No active vows to forsake.")
                    continue
                # Pick the vow with the highest progress (most invested)
                best_key = max(vow_tracks, key=lambda k: vow_tracks[k].progress_score)
                vow = vow_tracks[best_key]
                spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
                confirm = input(
                    f"   ⚠️  Forsaking {vow.name} will cost -{spirit_cost} spirit. "
                    f"Confirm? [y/N] > "
                )
                if confirm.lower() != "y":
                    print("   Cancelled.")
                    continue
                state.remove_track(best_key)
                print(f"   💔 Vow forsaken: {vow.name}")
                spirit_before = state.get_stat("spirit")
                new_spirit = state.update_resource("spirit", -spirit_cost)
                print(f"   🧠 Spirit -{spirit_cost} → {new_spirit}")
                spirit_after = state.get_stat("spirit")
                if spirit_after < spirit_before:
                    suffer_msgs = process_suffer_chain(
                        "endure_stress", state, mechanics
                    )
                    for msg in suffer_msgs:
                        print(f"   {msg}")
                condition_msgs = state.check_and_apply_conditions()
                for msg in condition_msgs:
                    print(f"   {msg}")
                continue

            # C. Show proposal and get confirmation (now includes odds)
            proposal: ActionProposal = turn["proposal"]
            print(f"   💡 Identified Move: {move_id}")

            # For progress rolls, show the progress score instead of stat
            if move_id == "write_your_epilogue":
                bonds_score = state.character.bonds // 4
                print(f"   🎯 Progress Roll: bonds {bonds_score}/10 vs 2d10")
            elif move_id in gm.PROGRESS_ROLL_MOVES:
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
                print(f"      Reasoning: {proposal.reasoning}")
                print(f"   📊 Risk: {proposal.risk_level}")

            confirm = input("      Proceed? [Y/n] > ")
            if confirm.lower() == "n":
                print("Action cancelled.")
                continue

            # C. Snapshot state before dice roll (for undo), then Execute + Narrate
            last_snapshot = state.create_snapshot()
            result, story = resolve_move(gm, proposal, state, mechanics, rulebook)

            # C2. Add miss consequences (health/spirit damage) for combat moves
            add_miss_consequences(move_id, result)

            # D. Record resources before, then apply resource updates
            health_before = state.get_stat("health")
            spirit_before = state.get_stat("spirit")
            supply_before = state.get_stat("supply")
            momentum_before = state.get_stat("momentum")

            changes = apply_resource_updates(state, result)

            # E. Handle progress effects (track creation, marking, resolution)
            progress_msgs = handle_progress_effects(move_id, result, state, gm)

            # E1b. Apply critical match effects (extra progress / regression)
            critical_msgs = apply_critical_progress_effects(move_id, result, state, gm)
            progress_msgs.extend(critical_msgs)

            # E2. Trigger suffer moves if resources decreased
            suffer_msgs = []
            health_after = state.get_stat("health")
            spirit_after = state.get_stat("spirit")
            supply_after = state.get_stat("supply")

            if health_after < health_before:
                suffer_msgs.extend(
                    process_suffer_chain("endure_harm", state, mechanics)
                )
            if spirit_after < spirit_before:
                suffer_msgs.extend(
                    process_suffer_chain("endure_stress", state, mechanics)
                )
            if supply_after == 0 and supply_before > 0:
                suffer_msgs.extend(
                    process_suffer_chain("out_of_supply", state, mechanics)
                )
            # Face a Setback: momentum overflow at -6
            momentum_delta = result.resource_updates.get("momentum", 0)
            if (
                momentum_before + momentum_delta < -6
                and state.get_stat("momentum") == -6
            ):
                suffer_msgs.extend(
                    process_suffer_chain("face_a_setback", state, mechanics)
                )

            # Companion Endure Harm: on a critical miss in combat,
            # the companion takes 1 harm, triggering the suffer move.
            if (
                move_id in ("strike", "clash", "battle", "enter_the_fray")
                and result.outcome == OutcomeType.CRITICAL_FAILURE
                and state.get_companion() is not None
            ):
                companion = state.get_companion()
                state.update_companion_health(companion.name, -1)
                suffer_msgs.append(
                    f"   🐴 {companion.name} takes 1 harm in the chaos! "
                    f"(Health: {companion.health}/5)"
                )
                suffer_msgs.extend(
                    process_suffer_chain("companion_endure_harm", state, mechanics)
                )

            # E2b. Pay the Price — automatic on misses for non-combat moves
            ptp_msgs = apply_pay_the_price(move_id, result, state, mechanics)
            if ptp_msgs:
                suffer_msgs.extend(ptp_msgs)

            # E3. Check for new conditions (debilities) — safety net after all changes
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
            for msg in suffer_msgs:
                print(f"   {msg}")
            for msg in condition_msgs:
                print(f"   {msg}")

            # Update log and record GM response
            state.log_history.append(f"Action: {user_input} -> {result.outcome.value}")
            state.chat_history.append({"role": "assistant", "content": story})
            logger.log_turn(user_input, proposal, result, story)

            # Check for game-over (Face Death / Face Desolation miss)
            if is_game_over(suffer_msgs):
                print("\n   ☠️  Your story ends here. The darkness claims you.")
                print("   ** GAME OVER **\n")
                get_client().flush()
                return

    # Flush all pending Langfuse traces before exiting
    get_client().flush()
    print("📊 Traces flushed to Langfuse. Session complete.")


if __name__ == "__main__":
    run_game()
