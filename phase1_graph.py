"""
phase1_graph.py — LangGraph State Machine for the Ironsworn RPG Engine.

Defines:
  - GraphState: TypedDict tracking the full lifecycle of a turn
  - Node functions: parse, clarify, propose, execute, narrate
  - Conditional edges: ambiguity check, pending_moves loop
  - build_turn_graph(): factory that compiles the StateGraph
"""

import random
from typing import TypedDict, Optional, List

from langgraph.graph import StateGraph, END, START
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import interrupt

from core_architecture import ActionProposal, ResolutionResult, OutcomeType
from ironsworn_models import ProgressTrack, Rank, Condition


# ══════════════════════════════════════════════════════════════════
#  CONSTANTS (moved from main_rich.py)
# ══════════════════════════════════════════════════════════════════

DEFAULT_FOE_RANK = Rank.DANGEROUS
DEFAULT_JOURNEY_RANK = Rank.DANGEROUS

XP_PER_RANK = {
    Rank.TROUBLESOME: 1,
    Rank.DANGEROUS: 2,
    Rank.FORMIDABLE: 3,
    Rank.EXTREME: 4,
    Rank.EPIC: 5,
}

HARM_ON_MISS = {}
STRESS_ON_MISS = {}

SUFFER_MOVE_STATS = {
    "endure_harm": ["health", "iron"],
    "endure_stress": ["spirit", "heart"],
    "face_death": ["heart"],
    "face_desolation": ["heart"],
}

FORSAKE_VOW_SPIRIT_COST = {
    Rank.TROUBLESOME: 1,
    Rank.DANGEROUS: 2,
    Rank.FORMIDABLE: 3,
    Rank.EXTREME: 4,
    Rank.EPIC: 5,
}

_MOVES_WITH_MISS_CONSEQUENCES = set(HARM_ON_MISS) | set(STRESS_ON_MISS)

_GAME_OVER_PHRASES = ("You are dead.", "You succumb to despair. You are lost.")


# ══════════════════════════════════════════════════════════════════
#  GRAPH STATE
# ══════════════════════════════════════════════════════════════════

class GraphState(TypedDict):
    """Tracks the entire lifecycle of a single turn."""
    # Input
    user_input: str

    # Classification
    move_id: str
    confidence: float
    turn_type: str              # "move", "narrative", "pushback"

    # Proposal
    proposal: Optional[ActionProposal]
    proposal_text: str          # Formatted reasoning for PSYCHE panel

    # Resolution
    resolution: Optional[ResolutionResult]
    story: str                  # Narrated outcome for WORLD panel
    narrative_reply: str        # For narrative/pushback responses

    # Reaction chain
    pending_moves: List[str]    # Queue: ["pay_the_price", "endure_harm", ...]
    primary_resolved: bool      # True once the main move has been resolved

    # Display
    logs: List[str]             # Accumulated messages for this turn

    # Control flow
    should_interrupt: bool      # True when confidence < 0.8
    clarify_question: str       # Disambiguation question for the user
    game_over: bool


# ══════════════════════════════════════════════════════════════════
#  GAME MECHANICS (moved from main_rich.py)
# ══════════════════════════════════════════════════════════════════


def add_miss_consequences(move_id, result):
    """Add hardcoded harm/stress to resource_updates for known moves on a miss."""
    is_miss = result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)
    if not is_miss:
        return
    is_critical = result.outcome == OutcomeType.CRITICAL_FAILURE
    if move_id in HARM_ON_MISS:
        harm = HARM_ON_MISS[move_id]
        if is_critical:
            harm *= 2
        result.resource_updates["health"] = (
            result.resource_updates.get("health", 0) - harm
        )
    if move_id in STRESS_ON_MISS:
        stress = STRESS_ON_MISS[move_id]
        if is_critical:
            stress *= 2
        result.resource_updates["spirit"] = (
            result.resource_updates.get("spirit", 0) - stress
        )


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
            rolls_remaining += 1
        elif 51 <= roll_val <= 59:
            state.update_resource("momentum", -1)
            messages.append(f"  Momentum -1 -> {state.get_stat('momentum')}")
        elif 60 <= roll_val <= 68:
            state.update_resource("health", -1)
            messages.append(f"  Health -1 -> {state.get_stat('health')}")
            suffer = process_suffer_chain("endure_harm", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 69 <= roll_val <= 76:
            state.update_resource("spirit", -1)
            messages.append(f"  Spirit -1 -> {state.get_stat('spirit')}")
            suffer = process_suffer_chain("endure_stress", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 86 <= roll_val <= 90:
            state.update_resource("supply", -1)
            messages.append(f"  Supply -1 -> {state.get_stat('supply')}")
            if state.get_stat("supply") == 0:
                suffer = process_suffer_chain("out_of_supply", state, mechanics)
                messages.extend(f"  {m}" for m in suffer)
        elif 95 <= roll_val <= 98:
            companion = state.get_companion()
            if companion:
                state.update_companion_health(companion.name, -1)
                messages.append(
                    f"  {companion.name} takes 1 harm! "
                    f"(Health: {companion.health}/5)"
                )
                suffer = process_suffer_chain(
                    "companion_endure_harm", state, mechanics
                )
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
            rolls_remaining += 2

    return messages


def trigger_suffer_move(move_id, state, mechanics):
    """Resolve a single suffer move. Returns (messages, chain_move_id)."""
    messages = []
    chain_move_id = None

    if move_id == "out_of_supply":
        if Condition.UNPREPARED not in state.character.debilities:
            state.character.debilities.add(Condition.UNPREPARED)
            messages.append("Out of Supply: marked Unprepared")
        else:
            messages.append("Out of Supply: already Unprepared — overflow -1 health")
            state.update_resource("health", -1)
        return messages, None

    if move_id == "face_a_setback":
        messages.append("Face a Setback: momentum at minimum, overflow -1 health")
        state.update_resource("health", -1)
        return messages, None

    if move_id == "companion_endure_harm":
        companion = state.get_companion()
        if companion is None:
            return messages, None
        comp_health = companion.health
        comp_name = companion.name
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
            f"Companion Endure Harm ({comp_name}): "
            f"+HEALTH ({comp_health}) -> {outcome.value}"
        )
        if is_hit:
            new_val = state.update_companion_health(comp_name, 1)
            messages.append(f"{comp_name} rallies! Health: {new_val}/5")
        elif is_miss:
            if comp_health == 0:
                state.character.assets = [
                    a
                    for a in state.character.assets
                    if not (
                        a.health is not None and a.name.lower() == comp_name.lower()
                    )
                ]
                messages.append(f"{comp_name} is killed or permanently lost!")
            else:
                state.update_resource("momentum", -1)
                messages.append(f"Miss: -1 momentum. {comp_name} is in danger.")
        else:
            messages.append(f"{comp_name} is battered but holds on.")
        return messages, chain_move_id

    stat_options = SUFFER_MOVE_STATS.get(move_id)
    if not stat_options:
        return messages, None

    best_stat = max(stat_options, key=lambda s: state.get_stat(s))
    best_val = state.get_stat(best_stat)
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
    result.resource_updates = {}
    outcome = result.outcome
    is_hit = outcome in (OutcomeType.SUCCESS, OutcomeType.CRITICAL_SUCCESS)
    is_miss = outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)
    move_label = move_id.replace("_", " ").title()
    messages.append(
        f"{move_label}: +{best_stat.upper()} ({best_val}) -> {outcome.value}"
    )

    if move_id == "endure_harm":
        if is_hit:
            if state.get_stat("health") > 0:
                state.update_resource("health", 1)
                state.update_resource("momentum", -1)
                messages.append("Shake it off: +1 health, -1 momentum")
            else:
                state.update_resource("momentum", 1)
                messages.append("Embrace the pain: +1 momentum")
        elif is_miss:
            state.update_resource("momentum", -1)
            messages.append("Miss: -1 momentum")
            if state.get_stat("health") == 0:
                debils = state.character.debilities
                if Condition.WOUNDED not in debils and Condition.MAIMED not in debils:
                    debils.add(Condition.WOUNDED)
                    messages.append("Marked: Wounded")
                elif Condition.WOUNDED in debils and Condition.MAIMED not in debils:
                    debils.add(Condition.MAIMED)
                    messages.append("Marked: Maimed")
                else:
                    chain_move_id = "face_death"
                    messages.append("All wound marks used — Face Death!")
        else:
            messages.append("Press on.")
    elif move_id == "endure_stress":
        if is_hit:
            if state.get_stat("spirit") > 0:
                state.update_resource("spirit", 1)
                state.update_resource("momentum", -1)
                messages.append("Shake it off: +1 spirit, -1 momentum")
            else:
                state.update_resource("momentum", 1)
                messages.append("Embrace the darkness: +1 momentum")
        elif is_miss:
            state.update_resource("momentum", -1)
            messages.append("Miss: -1 momentum")
            if state.get_stat("spirit") == 0:
                debils = state.character.debilities
                if Condition.SHAKEN not in debils and Condition.CORRUPTED not in debils:
                    debils.add(Condition.SHAKEN)
                    messages.append("Marked: Shaken")
                elif Condition.SHAKEN in debils and Condition.CORRUPTED not in debils:
                    debils.add(Condition.CORRUPTED)
                    messages.append("Marked: Corrupted")
                else:
                    chain_move_id = "face_desolation"
                    messages.append("All spirit marks used — Face Desolation!")
        else:
            messages.append("Press on.")
    elif move_id == "face_death":
        if is_hit:
            messages.append("Death rejects you. Cast back into the mortal world.")
        elif is_miss:
            messages.append("You are dead.")
        else:
            messages.append("Death demands something in exchange for your life.")
    elif move_id == "face_desolation":
        if is_hit:
            messages.append("You resist despair and press on.")
        elif is_miss:
            messages.append("You succumb to despair. You are lost.")
        else:
            messages.append("Your spirit breaks — a dark vision haunts you.")

    return messages, chain_move_id


def process_suffer_chain(initial_move_id, state, mechanics, max_depth=5):
    """Process a chain of suffer moves until no more chain moves trigger."""
    all_messages = []
    current_move = initial_move_id
    depth = 0
    while current_move and depth < max_depth:
        messages, chain_move = trigger_suffer_move(current_move, state, mechanics)
        all_messages.extend(messages)
        current_move = chain_move
        depth += 1
    return all_messages


def is_game_over(suffer_messages):
    """Check if any suffer chain message indicates a terminal game-over."""
    return any(phrase in msg for msg in suffer_messages for phrase in _GAME_OVER_PHRASES)


def apply_resource_updates(state, result):
    """Apply resource deltas from a ResolutionResult. Returns display strings."""
    changes = []
    for resource, delta in result.resource_updates.items():
        new_val = state.update_resource(resource, delta)
        direction = "+" if delta > 0 else ""
        changes.append(f"{resource.title()} {direction}{delta} -> {new_val}")
    return changes


def handle_progress_effects(move_id, result, state, gm):
    """Apply progress-track side effects for a resolved move."""
    messages = []
    outcome = result.outcome.value
    is_hit = outcome in ("Success", "Critical Success", "Partial Success")
    is_strong = outcome in ("Success", "Critical Success")

    if move_id == "enter_the_fray":
        if not state.get_track("combat"):
            track = ProgressTrack(
                name="Foe", rank=DEFAULT_FOE_RANK, track_type="combat"
            )
            state.set_track("combat", track)
            messages.append(f"Combat started: {track.name} ({track.rank.value})")
        if is_strong:
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 2
            )
            messages.append("Strong hit: +2 momentum, you have initiative")
        elif outcome == "Partial Success":
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 2
            )
            messages.append("Weak hit: chose +2 momentum")
        messages.append(f"{state.get_track('combat').progress_display}")

    elif move_id == "undertake_a_journey":
        if not state.get_track("journey"):
            track = ProgressTrack(
                name="Journey", rank=DEFAULT_JOURNEY_RANK, track_type="journey"
            )
            state.set_track("journey", track)
            messages.append(f"Journey started: {track.name} ({track.rank.value})")

    elif move_id == "swear_an_iron_vow":
        vow_key = state.create_vow_key()
        existing_vows = state.find_tracks_by_type("vow")
        vow_label = (
            "Iron Vow" if not existing_vows else f"Iron Vow ({len(existing_vows) + 1})"
        )
        track = ProgressTrack(name=vow_label, rank=Rank.DANGEROUS, track_type="vow")
        state.set_track(vow_key, track)
        messages.append(f"Vow sworn: {track.name} ({track.rank.value})")
        messages.append(f"{track.progress_display}")

    if (
        move_id in ("strike", "clash")
        and hasattr(state, "_turn_the_tide_bonus")
        and state._turn_the_tide_bonus
    ):
        if is_hit:
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 1
            )
            messages.append("Turn the Tide: +1 bonus momentum on hit!")
        state._turn_the_tide_bonus = False

    if move_id in gm.PROGRESS_ON_HIT and is_hit:
        track_type = gm.PROGRESS_ON_HIT[move_id]
        track = state.get_track(track_type)
        if track:
            ticks_added = track.mark_progress()
            boxes_added = ticks_added // 4
            messages.append(
                f"Marked {boxes_added} progress on {track.name}: {track.progress_display}"
            )
            if track.progress_score >= 8:
                resolve_move_name = {
                    "combat": "End the Fight",
                    "journey": "Reach Your Destination",
                    "vow": "Fulfill Your Vow",
                }.get(track_type, "resolve")
                messages.append(
                    f"Progress high ({track.progress_score}/10) — try to {resolve_move_name}!"
                )
        else:
            if track_type == "combat":
                track = ProgressTrack(
                    name="Foe", rank=DEFAULT_FOE_RANK, track_type="combat"
                )
                state.set_track("combat", track)
                messages.append(f"Combat started: {track.name} ({track.rank.value})")
                ticks_added = track.mark_progress()
                boxes_added = ticks_added // 4
                messages.append(
                    f"Marked {boxes_added} progress: {track.progress_display}"
                )

    if move_id == "draw_the_circle":
        if not state.get_track("combat"):
            track = ProgressTrack(
                name="Ritual Duel", rank=DEFAULT_FOE_RANK, track_type="combat"
            )
            state.set_track("combat", track)
            messages.append(f"Ritual combat started: {track.name} ({track.rank.value})")
        if is_strong:
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 1
            )
            messages.append("Strong hit: +1 momentum, choose up to two boasts")
        elif outcome == "Partial Success":
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 1
            )
            messages.append("Weak hit: choose one boast in exchange for +1 momentum")

    if move_id == "forge_a_bond" and is_strong:
        old_bonds = state.character.bonds
        state.character.bonds = min(40, old_bonds + 4)
        boxes = state.character.bonds // 4
        messages.append(f"Bond forged! Bonds: {boxes}/10")

    if move_id == "test_your_bond":
        if is_strong:
            messages.append("Bond strengthened!")
            result.resource_updates["momentum"] = (
                result.resource_updates.get("momentum", 0) + 2
            )
        elif outcome == "Partial Success":
            messages.append("Bond is fragile — prove your loyalty.")
        else:
            old_bonds = state.character.bonds
            if old_bonds >= 4:
                state.character.bonds = old_bonds - 4
                messages.append("Bond broken. -1 bond box.")
            messages.append("Pay the Price for the broken bond.")

    if move_id == "write_your_epilogue":
        bonds_score = state.character.bonds // 4
        messages.append(
            f"Epilogue roll: bonds {bonds_score}/10 vs "
            f"{result.rolls[1].value},{result.rolls[2].value} -> {outcome}"
        )
        if is_strong:
            messages.append("Things come to pass as you had hoped. A fitting end.")
        elif outcome == "Partial Success":
            messages.append(
                "Your life takes an unexpected turn, but not for the worse."
            )
        else:
            messages.append(
                "Your fears are realized. The epilogue is bittersweet or tragic."
            )

    if move_id in gm.PROGRESS_ROLL_MOVES:
        track_type = gm.PROGRESS_ROLL_MOVES[move_id]
        best = state.find_best_track(track_type)
        if best:
            track_key, track = best
            messages.append(
                f"Progress roll: {track.progress_score} vs "
                f"{result.rolls[1].value},{result.rolls[2].value} -> {outcome}"
            )
            if is_strong:
                state.remove_track(track_key)
                messages.append(f"{track.name} resolved! Track cleared.")
                if track_type == "vow":
                    xp = XP_PER_RANK.get(track.rank, 0)
                    state.character.xp_earned += xp
                    messages.append(
                        f"Earned {xp} XP (total: {state.character.xp_earned})"
                    )
            elif outcome == "Partial Success":
                messages.append(f"{track.name}: resolved with a cost.")
                state.remove_track(track_key)
                if track_type == "vow":
                    xp = XP_PER_RANK.get(track.rank, 0)
                    state.character.xp_earned += xp
                    messages.append(
                        f"Earned {xp} XP (total: {state.character.xp_earned})"
                    )
            else:
                messages.append(
                    f"{track.name}: not yet resolved. {track.progress_display}"
                )

            if is_hit and track_type in ("combat", "journey"):
                vow_tracks = state.find_tracks_by_type("vow")
                if vow_tracks:
                    best_vow_key = max(
                        vow_tracks, key=lambda k: vow_tracks[k].progress_score
                    )
                    vow = vow_tracks[best_vow_key]
                    ticks_added = vow.mark_progress()
                    boxes_added = ticks_added // 4
                    messages.append(
                        f"Reach a Milestone! Marked {boxes_added} progress on "
                        f"{vow.name}: {vow.progress_display}"
                    )
                    if vow.progress_score >= 8:
                        messages.append(
                            f"Vow progress high ({vow.progress_score}/10) — Fulfill Your Vow!"
                        )

    return messages


def apply_critical_progress_effects(move_id, result, state, gm):
    """Handle match (critical hit/miss) bonus/penalty effects."""
    messages = []
    if result.outcome == OutcomeType.CRITICAL_SUCCESS:
        if move_id in gm.PROGRESS_ON_HIT:
            track_type = gm.PROGRESS_ON_HIT[move_id]
            track = state.get_track(track_type)
            if track:
                track.mark_progress()
                messages.append(
                    f"MATCH — Opportunity! Extra progress on {track.name}: {track.progress_display}"
                )
        if move_id == "enter_the_fray":
            track = state.get_track("combat")
            if track:
                track.mark_progress()
                messages.append(
                    f"MATCH — Opportunity! Bonus progress on {track.name}: {track.progress_display}"
                )
        elif move_id == "swear_an_iron_vow":
            best_vow = state.find_best_track("vow")
            if best_vow:
                _, vow = best_vow
                vow.mark_progress()
                messages.append(
                    f"MATCH — Opportunity! Bonus progress on {vow.name}: {vow.progress_display}"
                )
    elif result.outcome == OutcomeType.CRITICAL_FAILURE:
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
                    f"MATCH — Complication! Lost progress on {track.name} "
                    f"({old_score} -> {track.progress_score}): {track.progress_display}"
                )
                break
    return messages


def resolve_move(gm, proposal, state, mechanics, rulebook=None):
    """Roll dice and narrate the outcome for a proposed action."""
    if proposal.move_id == "write_your_epilogue":
        bonds_score = state.character.bonds // 4
        result = mechanics.resolve_progress_roll(bonds_score)
    elif proposal.move_id in gm.PROGRESS_ROLL_MOVES:
        track_type = gm.PROGRESS_ROLL_MOVES[proposal.move_id]
        best = state.find_best_track(track_type)
        if best:
            _, track = best
            result = mechanics.resolve_progress_roll(track.progress_score)
        else:
            result = mechanics.resolve_progress_roll(0)
    else:
        result = gm.execute_turn(proposal, mechanics)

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

    if rulebook and result.outcome in (
        OutcomeType.FAILURE,
        OutcomeType.CRITICAL_FAILURE,
    ):
        action_table = rulebook.get_oracle_table("action")
        theme_table = rulebook.get_oracle_table("theme")
        if action_table != ["Table not found."] and theme_table != ["Table not found."]:
            oracle_hint = (
                f"{random.choice(action_table)} + {random.choice(theme_table)}"
            )
            result.narrative_cues.append(f"Pay the Price oracle hint: {oracle_hint}")

    story = gm.narrate_outcome(result, state.log_history, state.chat_history)
    return result, story


# ══════════════════════════════════════════════════════════════════
#  GRAPH BUILDER
# ══════════════════════════════════════════════════════════════════


def build_turn_graph(gm, state, mechanics, rulebook, hero, logger=None):
    """
    Factory function: builds and compiles the LangGraph StateGraph.

    Game objects (gm, state, mechanics, rulebook, hero) are captured by closure
    so they are NOT part of the serializable GraphState.

    Returns a compiled graph ready for .stream() / .invoke().
    """

    # ── Node: parse ────────────────────────────────────────────
    def node_parse(graph_state: GraphState) -> dict:
        """Classify user intent. Contains all guard logic from process_turn."""
        user_input = graph_state["user_input"]

        # Combat context enrichment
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

        # Call perceive_intent (now returns {move_id, confidence})
        intent = gm.perceive_intent(enriched_input, rulebook, state.chat_history)
        move_id = intent["move_id"]
        confidence = intent["confidence"]

        # ── Combat keyword overrides ──
        if combat_track:
            lower_input = user_input.lower()
            progress = combat_track.progress_score
            finish_keywords = [
                "finish", "end the fight", "end this", "killing blow",
                "deliver the final", "final strike", "end him", "end her",
                "end them", "finish him", "finish her", "finish them",
                "put down", "put an end", "coup de grace", "decisive",
                "finish off", "finish this",
            ]
            if any(kw in lower_input for kw in finish_keywords):
                move_id = "end_the_fight"
            elif progress >= 10 and move_id == "strike":
                move_id = "end_the_fight"

            if move_id == "end_the_fight" and progress < 4:
                move_id = "strike"
            elif move_id == "narrative_only":
                combat_keywords = [
                    "attack", "strike", "hit", "swing", "slash", "stab",
                    "fight", "blade", "sword", "weapon", "kill", "slay",
                    "cut", "charge", "lunge", "thrust", "punch", "shoot",
                    "arrow", "blow",
                ]
                if any(kw in lower_input for kw in combat_keywords):
                    move_id = "strike"

        # ── No combat track: enforce enter_the_fray ──
        if not combat_track and move_id in ("strike", "clash"):
            move_id = "enter_the_fray"

        if not combat_track and move_id == "narrative_only":
            lower_input = user_input.lower()
            aggression_keywords = [
                "attack", "strike", "hit", "slash", "stab", "kill", "slay",
                "damage", "harm", "destroy", "smash", "crush", "blast",
                "burn", "shoot", "cut", "charge", "lunge", "thrust", "punch",
            ]
            if any(kw in lower_input for kw in aggression_keywords):
                move_id = "enter_the_fray"

        # ── Vow guards ──
        if move_id == "forsake_your_vow":
            vow_tracks = state.find_tracks_by_type("vow")
            if not vow_tracks:
                move_id = "narrative_pushback"

        if move_id == "swear_an_iron_vow":
            absurd_vow_keywords = ["eat", "cannib", "consume the", "devour"]
            if any(kw in user_input.lower() for kw in absurd_vow_keywords):
                move_id = "narrative_pushback"

        # ── Add to chat history ──
        state.chat_history.append({"role": "user", "content": user_input})

        # ── Handle narrative/pushback ──
        if move_id == "narrative_pushback":
            reply = gm.respond_narrative(
                user_input, state.log_history, hero.name, state.chat_history
            )
            return {
                "turn_type": "pushback",
                "move_id": move_id,
                "confidence": confidence,
                "narrative_reply": reply or "",
                "logs": [f"Pushback: {move_id}"],
            }

        if move_id == "narrative_only":
            reply = gm.respond_narrative(
                user_input, state.log_history, hero.name, state.chat_history
            )
            return {
                "turn_type": "narrative",
                "move_id": move_id,
                "confidence": confidence,
                "narrative_reply": reply or "",
                "logs": [f"Narrative: {move_id}"],
            }

        # ── Move triggered ──
        return {
            "turn_type": "move",
            "move_id": move_id,
            "confidence": confidence,
            "logs": [f"Classified: {move_id} (confidence: {confidence:.0%})"],
        }

    # ── Node: clarify ──────────────────────────────────────────
    def node_clarify(graph_state: GraphState) -> dict:
        """Format a disambiguation question when confidence is low."""
        move_id = graph_state["move_id"]
        confidence = graph_state["confidence"]

        question = (
            f"I'm not fully sure what you intend. My best guess is "
            f"**{move_id.replace('_', ' ').title()}** "
            f"(confidence: {confidence:.0%}).\n\n"
            f"Could you clarify? For example:\n"
            f"- Rephrase your action more specifically\n"
            f"- Tell me which move you intended\n"
            f"- Say 'yes' to proceed with {move_id.replace('_', ' ')}"
        )
        return {
            "should_interrupt": True,
            "clarify_question": question,
            "logs": graph_state.get("logs", []) + ["Ambiguity detected — asking for clarification"],
        }

    # ── Node: propose ──────────────────────────────────────────
    def node_propose(graph_state: GraphState) -> dict:
        """Build action proposal and pause for user confirmation."""
        move_id = graph_state["move_id"]
        user_input = graph_state["user_input"]

        # Handle special no-roll moves that skip proposal
        if move_id == "turn_the_tide":
            combat_track = state.get_track("combat")
            if not combat_track:
                return {
                    "turn_type": "cancelled",
                    "proposal_text": "Turn the Tide requires an active combat.",
                    "logs": graph_state.get("logs", []) + ["Turn the Tide: no combat active"],
                }
            if not combat_track.turn_the_tide_available:
                return {
                    "turn_type": "cancelled",
                    "proposal_text": "Turn the Tide already used this fight.",
                    "logs": graph_state.get("logs", []) + ["Turn the Tide: already used"],
                }
            combat_track.turn_the_tide_available = False
            state._turn_the_tide_bonus = True
            return {
                "turn_type": "cancelled",
                "proposal_text": (
                    "Turn the Tide! You seize initiative.\n"
                    "Next Strike/Clash gains +1. On hit, +1 bonus momentum."
                ),
                "logs": graph_state.get("logs", []) + ["Turn the Tide activated"],
            }

        if move_id == "forsake_your_vow":
            vow_tracks = state.find_tracks_by_type("vow")
            if not vow_tracks:
                return {
                    "turn_type": "cancelled",
                    "proposal_text": "No active vows to forsake.",
                    "logs": graph_state.get("logs", []) + ["Forsake: no vows"],
                }
            best_key = max(vow_tracks, key=lambda k: vow_tracks[k].progress_score)
            vow = vow_tracks[best_key]
            spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
            # Use interrupt to ask for confirmation
            answer = interrupt({
                "type": "forsake_confirm",
                "question": f"Forsaking {vow.name} costs -{spirit_cost} spirit. Confirm? [y/N]",
                "vow_name": vow.name,
                "spirit_cost": spirit_cost,
            })
            if answer and str(answer).lower() == "y":
                state.remove_track(best_key)
                spirit_before = state.get_stat("spirit")
                new_spirit = state.update_resource("spirit", -spirit_cost)
                suffer_lines = []
                spirit_after = state.get_stat("spirit")
                if spirit_after < spirit_before:
                    suffer_lines = process_suffer_chain(
                        "endure_stress", state, mechanics
                    )
                condition_msgs = state.check_and_apply_conditions()
                forsake_text = (
                    f"Vow forsaken: {vow.name}\n"
                    f"Spirit -{spirit_cost} -> {new_spirit}\n"
                    + "\n".join(suffer_lines + condition_msgs)
                )
                return {
                    "turn_type": "cancelled",
                    "proposal_text": forsake_text,
                    "narrative_reply": f"*You forsake your vow: {vow.name}. The weight of broken oaths settles on your shoulders.*",
                    "logs": graph_state.get("logs", []) + [forsake_text],
                }
            else:
                return {
                    "turn_type": "cancelled",
                    "proposal_text": "Cancelled.",
                    "logs": graph_state.get("logs", []) + ["Forsake cancelled"],
                }

        # Standard move proposal
        proposal = gm.propose_action(move_id, state, user_input)

        # Apply Turn the Tide bonus
        if (
            move_id in ("strike", "clash")
            and hasattr(state, "_turn_the_tide_bonus")
            and state._turn_the_tide_bonus
        ):
            proposal.adds += 1
            proposal.reasoning += "\n+1 from Turn the Tide!"

        # Build proposal display text
        proposal_text = f"**Move:** {move_id}\n"
        if move_id == "write_your_epilogue":
            bonds_score = state.character.bonds // 4
            proposal_text += f"Progress Roll: bonds {bonds_score}/10 vs 2d10\n"
        elif move_id in gm.PROGRESS_ROLL_MOVES:
            track_type = gm.PROGRESS_ROLL_MOVES[move_id]
            best = state.find_best_track(track_type)
            if best:
                _, track = best
                proposal_text += (
                    f"Progress Roll: {track.progress_score} vs 2d10\n"
                    f"{track.name}: {track.progress_display}\n"
                )
            else:
                proposal_text += "No active track for this move!\n"
        else:
            proposal_text += (
                f"Roll +{proposal.stat_to_roll.upper()} ({proposal.base_value})\n"
                f"Risk: {proposal.risk_level}\n"
            )
        proposal_text += f"\n{proposal.reasoning}"

        # Interrupt for user confirmation
        answer = interrupt({
            "type": "confirm_proposal",
            "question": "Proceed? [Y/n]",
            "proposal_text": proposal_text,
            "move_id": move_id,
        })

        if answer and str(answer).lower() == "n":
            return {
                "turn_type": "cancelled",
                "proposal_text": "Action cancelled.",
                "logs": graph_state.get("logs", []) + ["Player cancelled action"],
            }

        return {
            "proposal": proposal,
            "proposal_text": proposal_text,
            "logs": graph_state.get("logs", []) + [f"Proposal confirmed: {move_id}"],
        }

    # ── Node: execute ──────────────────────────────────────────
    def node_execute(graph_state: GraphState) -> dict:
        """
        Execute the primary move or process the next pending move.

        Two modes:
        - primary_resolved == False: resolve the main action
        - primary_resolved == True: pop from pending_moves and process
        """
        move_id = graph_state["move_id"]
        proposal = graph_state.get("proposal")
        pending = list(graph_state.get("pending_moves", []))
        primary_resolved = graph_state.get("primary_resolved", False)
        logs = list(graph_state.get("logs", []))
        game_over_flag = False

        if not primary_resolved and proposal is not None:
            # ── Primary move resolution ──
            result, story = resolve_move(gm, proposal, state, mechanics, rulebook)

            # Miss consequences
            add_miss_consequences(move_id, result)

            # Track resource deltas before applying
            health_before = state.get_stat("health")
            spirit_before = state.get_stat("spirit")
            supply_before = state.get_stat("supply")
            momentum_before = state.get_stat("momentum")

            changes = apply_resource_updates(state, result)
            progress_msgs = handle_progress_effects(move_id, result, state, gm)
            critical_msgs = apply_critical_progress_effects(move_id, result, state, gm)
            progress_msgs.extend(critical_msgs)

            # Check for suffer conditions and enqueue them
            health_after = state.get_stat("health")
            spirit_after = state.get_stat("spirit")
            supply_after = state.get_stat("supply")

            suffer_msgs = []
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
            momentum_delta = result.resource_updates.get("momentum", 0)
            if (
                momentum_before + momentum_delta < -6
                and state.get_stat("momentum") == -6
            ):
                suffer_msgs.extend(
                    process_suffer_chain("face_a_setback", state, mechanics)
                )

            # Combat critical miss — companion takes harm
            if (
                move_id in ("strike", "clash", "battle", "enter_the_fray")
                and result.outcome == OutcomeType.CRITICAL_FAILURE
                and state.get_companion() is not None
            ):
                companion = state.get_companion()
                state.update_companion_health(companion.name, -1)
                suffer_msgs.append(
                    f"{companion.name} takes 1 harm! (Health: {companion.health}/5)"
                )
                suffer_msgs.extend(
                    process_suffer_chain("companion_endure_harm", state, mechanics)
                )

            # Pay the Price for non-hardcoded moves
            ptp_msgs = apply_pay_the_price(move_id, result, state, mechanics)
            if ptp_msgs:
                suffer_msgs.extend(ptp_msgs)

            # Check game over
            if is_game_over(suffer_msgs):
                game_over_flag = True

            # Build outcome display
            outcome_line = (
                f"**{result.outcome.value}** | "
                f"Score {result.score} vs "
                f"{result.rolls[1].value}, {result.rolls[2].value}"
            )
            mech_lines = [outcome_line]
            if changes:
                mech_lines.append(" | ".join(changes))
            mech_lines.extend(progress_msgs)
            mech_lines.extend(suffer_msgs)

            condition_msgs = state.check_and_apply_conditions()
            mech_lines.extend(condition_msgs)

            logs.extend(mech_lines)

            # Log the turn
            state.log_history.append(f"Action: {graph_state['user_input']} -> {result.outcome.value}")
            state.chat_history.append({"role": "assistant", "content": story})
            if logger:
                logger.log_turn(graph_state["user_input"], proposal, result, story)

            return {
                "resolution": result,
                "story": story,
                "primary_resolved": True,
                "pending_moves": pending,
                "logs": logs,
                "game_over": game_over_flag,
                "proposal_text": graph_state.get("proposal_text", "") + "\n\n" + "\n".join(mech_lines),
            }

        elif pending:
            # ── Pending move (suffer chain continuation) ──
            next_move = pending.pop(0)
            suffer_msgs, chain_move = trigger_suffer_move(next_move, state, mechanics)
            if chain_move:
                pending.append(chain_move)

            logs.extend(suffer_msgs)

            if is_game_over(suffer_msgs):
                game_over_flag = True

            return {
                "pending_moves": pending,
                "logs": logs,
                "game_over": game_over_flag,
            }

        # Nothing to do (shouldn't happen normally)
        return {"pending_moves": [], "logs": logs}

    # ── Node: narrate ──────────────────────────────────────────
    def node_narrate(graph_state: GraphState) -> dict:
        """
        Finalize the narrative.
        Note: resolve_move already calls gm.narrate_outcome, so the story
        is already in graph_state. This node just confirms the story is set.
        """
        story = graph_state.get("story", "")
        logs = list(graph_state.get("logs", []))
        if story:
            logs.append("Narrative delivered.")
        return {
            "story": story,
            "logs": logs,
        }

    # ── Routing functions ──────────────────────────────────────

    def after_parse(graph_state: GraphState) -> str:
        """Route after node_parse based on turn type and confidence."""
        turn_type = graph_state.get("turn_type", "")
        if turn_type in ("narrative", "pushback"):
            return END
        confidence = graph_state.get("confidence", 1.0)
        if confidence <= 0.8:
            return "clarify"
        return "propose"

    def after_propose(graph_state: GraphState) -> str:
        """Route after node_propose: cancelled moves skip execution."""
        turn_type = graph_state.get("turn_type", "")
        if turn_type == "cancelled":
            return END
        return "execute"

    def after_execute(graph_state: GraphState) -> str:
        """Route after node_execute: loop on pending, end on game_over, else narrate."""
        if graph_state.get("game_over"):
            return END
        pending = graph_state.get("pending_moves", [])
        if pending:
            return "execute"
        return "narrate"

    # ── Build the StateGraph ───────────────────────────────────

    graph = StateGraph(GraphState)

    # Add nodes
    graph.add_node("parse", node_parse)
    graph.add_node("clarify", node_clarify)
    graph.add_node("propose", node_propose)
    graph.add_node("execute", node_execute)
    graph.add_node("narrate", node_narrate)

    # Add edges
    graph.add_edge(START, "parse")

    graph.add_conditional_edges("parse", after_parse, {
        "propose": "propose",
        "clarify": "clarify",
        END: END,
    })

    graph.add_edge("clarify", END)

    graph.add_conditional_edges("propose", after_propose, {
        "execute": "execute",
        END: END,
    })

    graph.add_conditional_edges("execute", after_execute, {
        "execute": "execute",
        "narrate": "narrate",
        END: END,
    })

    graph.add_edge("narrate", END)

    # Compile with checkpointer for interrupt support
    checkpointer = MemorySaver()
    return graph.compile(checkpointer=checkpointer)
