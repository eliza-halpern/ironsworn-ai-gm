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
from ironsworn_models import ProgressTrack, Rank, Condition  # Condition needed for State Guard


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
    turn_type: str              # "move", "narrative", "pushback", "blocked"
    target_name: str            # Named entity: foe name or vow subject

    # Proposal
    proposal: Optional[ActionProposal]
    proposal_text: str          # Formatted reasoning for PSYCHE panel

    # Resolution
    resolution: Optional[ResolutionResult]
    story: str                  # Narrated outcome for WORLD panel
    narrative_reply: str        # For narrative/pushback responses
    pushback_reason: str        # Why the action was blocked/pushed back

    # Reaction chain
    pending_moves: List[str]    # Queue: ["pay_the_price", "endure_harm", ...]
    primary_resolved: bool      # True once the main move has been resolved

    # Tactical cooldown (System 2): moves that failed this turn
    forbidden_moves: List[str]

    # Display
    logs: List[str]             # Accumulated messages for this turn

    # Control flow
    should_interrupt: bool      # True when confidence < 0.8
    clarify_question: str       # Disambiguation question for the user
    game_over: bool
    # Flag: the last resolved move was a miss (drives gm_move routing)
    last_action_was_miss: bool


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


# Combat moves that force Harm on a miss via Pay the Price (lose initiative / get hit)
_COMBAT_MOVES = {"strike", "clash", "enter_the_fray", "battle", "end_the_fight"}


_JOURNEY_MOVES = {"undertake_a_journey", "reach_your_destination"}


def apply_pay_the_price(move_id, result, state, mechanics, gm=None, max_depth=4):
    """
    On a miss, apply Pay the Price consequences.
    v2: Reweighted for TEETH — 40% Harm, 20% Stress, 40% Other.
    Combat context: misses on strike/clash ALWAYS deal harm (no soft exits).

    STRICT TRACK ISOLATION: This function only modifies RESOURCES
    (health, spirit, supply, momentum) and companion health.
    It NEVER touches progress tracks directly. Journey misses
    can only cost supply, spirit, or momentum — never foe progress.

    Probability ranges (d100):
      01-02: Roll again (worse) .................. 2%
      03-22: Health -1 (physical harm) ........... 20%
      23-42: Health -1 + Momentum -1 (hard harm) . 20%  → total Harm = 40%
      43-52: Spirit -1 (stress/fear) ............. 10%
      53-62: Spirit -1 + Momentum -1 (dread) ..... 10%  → total Stress = 20%
      63-72: Supply -1 (resources wasted) ........ 10%
      73-82: Momentum -2 (setback) ............... 10%
      83-92: Health -1 AND Spirit -1 (brutal) .... 10%
      93-98: Companion harm or self Health -1 .....  6%
      99-00: Roll twice (both apply) ..............  2%
    """
    is_miss = result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)
    if not is_miss:
        return []

    # Combat context severity: combat misses ALWAYS deal harm first
    is_combat_miss = move_id in _COMBAT_MOVES
    is_critical = result.outcome == OutcomeType.CRITICAL_FAILURE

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

        # Generate a concrete 1-sentence interpretation of the abstract PtP result
        ptp_context_effect = ""
        if gm is not None:
            try:
                recent_context = state.chat_history[-3:] if state.chat_history else []
                context_summary = " ".join(m.get("content", "")[:100] for m in recent_context)
                effect_resp = gm.client.chat.completions.create(
                    model=gm.model_name,
                    messages=[{
                        "role": "user",
                        "content": (
                            f"The Ironsworn Pay the Price table says: \"{ptp_text}\"\n"
                            f"Scene context: {context_summary[:300]}\n\n"
                            "Write ONE short concrete sentence (under 15 words) describing "
                            "what specifically happens. Be visceral and specific. "
                            "Example: 'A blade catches your arm — blood runs.' "
                            "Example: 'Your torch sputters and dies, leaving you in darkness.'"
                        ),
                    }],
                    max_tokens=50,
                    temperature=0.8,
                )
                ptp_context_effect = effect_resp.choices[0].message.content.strip()
            except Exception:
                ptp_context_effect = ""

        # Stash for TUI rendering (cleared after pickup)
        if not hasattr(state, "_pending_oracle_events"):
            state._pending_oracle_events = []
        state._pending_oracle_events.append({
            "type": "pay_the_price",
            "roll": roll_val,
            "result": ptp_text,
            "effect": ptp_context_effect,
        })

        # Combat override: if this is a combat miss and the roll would
        # only deal momentum/narrative, force it into the Harm range.
        if is_combat_miss and 63 <= roll_val <= 82:
            roll_val = random.randint(3, 42)  # Remap to Harm range
            messages.append(f"  (Combat severity: remapped to harm range {roll_val})")

        harm_amount = 2 if is_critical else 1  # Crits deal double

        if 1 <= roll_val <= 2:
            rolls_remaining += 1
        elif 3 <= roll_val <= 22:
            # Physical harm
            state.update_resource("health", -harm_amount)
            messages.append(f"  Health -{harm_amount} -> {state.get_stat('health')}")
            suffer = process_suffer_chain("endure_harm", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 23 <= roll_val <= 42:
            # Hard harm: health + momentum
            state.update_resource("health", -harm_amount)
            state.update_resource("momentum", -1)
            messages.append(
                f"  Health -{harm_amount} -> {state.get_stat('health')} | "
                f"Momentum -1 -> {state.get_stat('momentum')}"
            )
            suffer = process_suffer_chain("endure_harm", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 43 <= roll_val <= 52:
            # Stress
            state.update_resource("spirit", -harm_amount)
            messages.append(f"  Spirit -{harm_amount} -> {state.get_stat('spirit')}")
            suffer = process_suffer_chain("endure_stress", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 53 <= roll_val <= 62:
            # Dread: spirit + momentum
            state.update_resource("spirit", -harm_amount)
            state.update_resource("momentum", -1)
            messages.append(
                f"  Spirit -{harm_amount} -> {state.get_stat('spirit')} | "
                f"Momentum -1 -> {state.get_stat('momentum')}"
            )
            suffer = process_suffer_chain("endure_stress", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 63 <= roll_val <= 72:
            # Supply waste
            state.update_resource("supply", -harm_amount)
            messages.append(f"  Supply -{harm_amount} -> {state.get_stat('supply')}")
            if state.get_stat("supply") == 0:
                suffer = process_suffer_chain("out_of_supply", state, mechanics)
                messages.extend(f"  {m}" for m in suffer)
        elif 73 <= roll_val <= 82:
            # Setback: momentum -2
            state.update_resource("momentum", -2)
            messages.append(f"  Momentum -2 -> {state.get_stat('momentum')}")
        elif 83 <= roll_val <= 92:
            # Brutal: health AND spirit
            state.update_resource("health", -1)
            state.update_resource("spirit", -1)
            messages.append(
                f"  Health -1 -> {state.get_stat('health')} | "
                f"Spirit -1 -> {state.get_stat('spirit')}"
            )
            suffer = process_suffer_chain("endure_harm", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
            suffer = process_suffer_chain("endure_stress", state, mechanics)
            messages.extend(f"  {m}" for m in suffer)
        elif 93 <= roll_val <= 98:
            companion = state.get_companion()
            if companion:
                state.update_companion_health(companion.name, -harm_amount)
                messages.append(
                    f"  {companion.name} takes {harm_amount} harm! "
                    f"(Health: {companion.health}/5)"
                )
                suffer = process_suffer_chain(
                    "companion_endure_harm", state, mechanics
                )
                messages.extend(f"  {m}" for m in suffer)
            else:
                state.update_resource("health", -harm_amount)
                messages.append(
                    f"  Health -{harm_amount} -> {state.get_stat('health')} "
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
    """Apply resource deltas from a ResolutionResult. Returns display strings.

    Uses explicit [Resource X -> Y] format so the LLM narrator and simulated
    player can see the exact before/after state of every resource change.
    """
    changes = []
    for resource, delta in result.resource_updates.items():
        old_val = state.get_stat(resource)
        new_val = state.update_resource(resource, delta)
        direction = "+" if delta > 0 else ""
        changes.append(
            f"[{resource.title()} {old_val} -> {new_val}] ({direction}{delta})"
        )
    return changes


def handle_progress_effects(move_id, result, state, gm, user_input="", target_name=""):
    """Apply progress-track side effects for a resolved move.

    target_name: LLM-extracted entity name (foe name or vow subject).
    Falls back to generic labels if empty — regex extraction has been
    removed to prevent the "Flint And" class of bugs.
    """
    messages = []
    outcome = result.outcome.value
    is_hit = outcome in ("Success", "Critical Success", "Partial Success")
    is_strong = outcome in ("Success", "Critical Success")

    if move_id == "enter_the_fray":
        foe_name = target_name or "Foe"
        # Allow multiple concurrent combat tracks (e.g. Goblin + Wolf)
        existing = state.get_track("combat", foe_name)
        if not existing:
            track = ProgressTrack(
                name=foe_name, rank=DEFAULT_FOE_RANK, track_type="combat"
            )
            state.set_track("combat", foe_name, track)
            messages.append(f"Combat started: Foe: {track.name} ({track.rank.value})")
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
        active_combat = state.get_track("combat", foe_name) or state.get_track("combat")
        if active_combat:
            messages.append(f"{active_combat.progress_display}")

    elif move_id == "undertake_a_journey":
        if not state.get_track("journey"):
            journey_name = f"Journey to {target_name}" if target_name else "Journey"
            track = ProgressTrack(
                name=journey_name, rank=DEFAULT_JOURNEY_RANK, track_type="journey"
            )
            state.set_track("journey", journey_name, track)
            messages.append(f"Journey started: {track.name} ({track.rank.value})")

    elif move_id == "swear_an_iron_vow":
        vow_label = target_name if target_name else "Iron Vow"
        track = ProgressTrack(name=vow_label, rank=Rank.DANGEROUS, track_type="vow")
        state.set_track("vow", vow_label, track)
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
        # Smart track resolution: prefer target_name, fall back to singleton/best
        track = None
        if target_name:
            track = state.get_track(track_type, target_name)
        if track is None:
            track = state.get_track(track_type)  # smart default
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
            # ─── STRICT: Do NOT auto-create combat tracks for strike/clash.
            # The player must enter_the_fray first.  Only report a warning. ───
            if track_type == "combat":
                messages.append(
                    f"⚠ No active combat track — use Enter the Fray to initiate combat."
                )

    if move_id == "draw_the_circle":
        duel_name = target_name or "Ritual Duel"
        if not state.get_track("combat", duel_name):
            track = ProgressTrack(
                name=duel_name, rank=DEFAULT_FOE_RANK, track_type="combat"
            )
            state.set_track("combat", duel_name, track)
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

    if move_id == "forge_a_bond":
        if is_strong:
            old_bonds = state.character.bonds
            state.character.bonds = min(40, old_bonds + 4)
            boxes = state.character.bonds // 4
            messages.append(f"Bond forged! Bonds: {boxes}/10")
        elif outcome == "Partial Success":
            old_bonds = state.character.bonds
            state.character.bonds = min(40, old_bonds + 2)
            boxes = state.character.bonds // 4
            messages.append(
                f"A tenuous bond forms — not yet trust, but a beginning. Bonds: {boxes}/10"
            )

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
        # Smart resolution: try target_name first, then best track
        best = None
        if target_name:
            named = state.get_track(track_type, target_name)
            if named:
                best = (target_name, named)
        if best is None:
            best = state.find_best_track(track_type)
        if best:
            track_name, track = best
            messages.append(
                f"Progress roll: {track.progress_score} vs "
                f"{result.rolls[1].value},{result.rolls[2].value} -> {outcome}"
            )
            if is_strong:
                state.remove_track(track_type, track_name)
                messages.append(f"{track.name} resolved! Track cleared.")
                if track_type == "vow":
                    xp = XP_PER_RANK.get(track.rank, 0)
                    state.character.xp_earned += xp
                    messages.append(
                        f"Earned {xp} XP (total: {state.character.xp_earned})"
                    )
            elif outcome == "Partial Success":
                messages.append(f"{track.name}: resolved with a cost.")
                state.remove_track(track_type, track_name)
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
                    best_vow_name = max(
                        vow_tracks, key=lambda k: vow_tracks[k].progress_score
                    )
                    vow = vow_tracks[best_vow_name]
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
    """Handle match (critical hit/miss) bonus/penalty effects.

    STRICT TRACK ISOLATION: Combat moves only touch combat tracks.
    Journey moves only touch journey tracks. NEVER cross-contaminate.
    """
    messages = []
    if result.outcome == OutcomeType.CRITICAL_SUCCESS:
        if move_id in gm.PROGRESS_ON_HIT:
            track_type = gm.PROGRESS_ON_HIT[move_id]
            track = state.get_track(track_type)  # smart default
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
        # ── STRICT Track-segregated critical failure penalty ──────
        # Only penalize the track RELEVANT to the move's domain.
        # Combat moves → combat tracks only.
        # Journey moves → journey tracks only.
        # NEVER bleed across domains.
        _move_to_track_type = {
            "strike": "combat", "clash": "combat", "enter_the_fray": "combat",
            "end_the_fight": "combat", "battle": "combat", "draw_the_circle": "combat",
            "undertake_a_journey": "journey", "reach_your_destination": "journey",
        }
        target_track_type = _move_to_track_type.get(move_id)

        if target_track_type:
            # Smart resolution: use the same track the move was targeting
            track = state.get_track(target_track_type)  # smart default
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
        else:
            # Non-combat, non-journey move: penalize momentum instead
            # of randomly hitting an unrelated track.
            state.update_resource("momentum", -2)
            messages.append(
                f"MATCH — Complication! Momentum -2 -> {state.get_stat('momentum')}"
            )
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
    combat_track = state.get_track("combat")  # smart default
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

    # Mark finishing moves and vow completions as dramatic (allows longer narration)
    is_dramatic = proposal.move_id in (
        "end_the_fight", "reach_your_destination", "fulfill_your_vow",
        "write_your_epilogue", "face_death", "face_desolation",
        "swear_an_iron_vow",
    )
    story = gm.narrate_outcome(
        result, state.log_history, state.chat_history,
        state=state, dramatic=is_dramatic,
    )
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

    # ── Anti-Zombie: consecutive clarification counter ───────
    #    Persists across graph invocations via closure.
    #    After 2 consecutive low-confidence turns, force the
    #    best-guess move instead of looping on clarification.
    _clarify_streak = [0]
    MAX_CLARIFY_STREAK = 2

    # ── Anti-Zombie: consecutive Pay the Price counter ─────
    #    If the player hits Miss + PtP for MAX_PTP_STREAK turns
    #    in a row, grant +2 momentum as a "mercy bounce" so the
    #    game doesn't spiral into a monotonous negative loop.
    _ptp_streak = [0]
    MAX_PTP_STREAK = 3

    # ── System 2: Tactical Cooldown — forbidden moves ─────
    #    Moves that failed (miss) are locked out until one
    #    successful turn elapses.  Replaces the old "same-move
    #    streak" guard with a stricter, stateful mechanism.
    _forbidden_moves = []  # type: List[str]

    # ── Anti-Cheese: consecutive prep tracker ──────────────
    #    If the player uses secure_an_advantage 2+ times in a row,
    #    force a decisive action next turn.
    _consecutive_prep = [0]
    MAX_CONSECUTIVE_PREP = 2

    # ── Miss State Injection: track last outcome ──────────
    #    On a miss, inject a narrative context shift so the next
    #    turn can't just blindly retry the same action.
    _last_outcome_was_miss = [False]
    _last_miss_context = [""]

    # ══════════════════════════════════════════════════════════
    #  System 1 — DEATH & MADNESS INTERCEPTORS
    #  node_check_vitality runs BEFORE node_parse.
    #  If the character is in a terminal state, it forces
    #  face_death / face_desolation and routes straight to
    #  node_execute (bypassing player input).
    # ══════════════════════════════════════════════════════════
    def node_check_vitality(graph_state: GraphState) -> dict:
        """Pre-parse vitality check. Forces death/desolation if terminal."""
        health = state.get_stat("health")
        spirit = state.get_stat("spirit")
        debils = state.character.debilities
        logs = []

        if health <= 0 and Condition.WOUNDED in debils and Condition.MAIMED in debils:
            logs.append("⚠ VITALITY CHECK: Health=0 with Wounded+Maimed → forcing Face Death")
            # Route straight to execute as a pending suffer move
            return {
                "pending_moves": ["face_death"],
                "primary_resolved": True,
                "move_id": "face_death",
                "turn_type": "move",
                "confidence": 1.0,
                "logs": logs,
                "story": (
                    "*Your body gives way. Blood fills your mouth and the world "
                    "dims to a narrow tunnel of gray light. Death reaches for you.*"
                ),
            }

        if spirit <= 0 and Condition.SHAKEN in debils and Condition.CORRUPTED in debils:
            logs.append("⚠ VITALITY CHECK: Spirit=0 with Shaken+Corrupted → forcing Face Desolation")
            return {
                "pending_moves": ["face_desolation"],
                "primary_resolved": True,
                "move_id": "face_desolation",
                "turn_type": "move",
                "confidence": 1.0,
                "logs": logs,
                "story": (
                    "*The weight of despair crushes your spirit. Your hands go slack, "
                    "your eyes vacant. The abyss whispers your name.*"
                ),
            }

        # Character is alive — proceed to parse normally
        return {"logs": []}

    # ══════════════════════════════════════════════════════════
    #  System 1 — GAME OVER terminal node
    # ══════════════════════════════════════════════════════════
    def node_game_over(graph_state: GraphState) -> dict:
        """Terminal node when face_death / face_desolation results in a miss.
        Generates a brief narrative epilogue before ending the game."""
        logs = list(graph_state.get("logs", []))
        logs.append("💀 YOUR JOURNEY ENDS HERE.")

        # Generate a narrative epilogue using the GM
        move_id = graph_state.get("move_id", "face_death")
        epilogue = ""
        try:
            if move_id == "face_desolation":
                epilogue_prompt = (
                    f"{hero.name}'s spirit has broken beyond repair. "
                    "Write a 2-3 sentence epilogue — the final moments as despair claims them. "
                    "Be spare and haunting. End with finality."
                )
            else:
                epilogue_prompt = (
                    f"{hero.name}'s wounds have proven fatal. "
                    "Write a 2-3 sentence epilogue — the final moments as death claims them. "
                    "Be spare and dignified. End with finality."
                )
            response = gm.client.chat.completions.create(
                model=gm.model_name,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are the narrator of a dark, low-fantasy novel. "
                            "Write a brief, dignified death scene. Cormac McCarthy style — "
                            "spare, brutal, beautiful. No sentimentality."
                        ),
                    },
                    *state.chat_history[-5:],
                    {"role": "user", "content": epilogue_prompt},
                ],
                temperature=0.7,
                max_tokens=200,
            )
            epilogue = response.choices[0].message.content.strip()
        except Exception:
            epilogue = ""

        story = graph_state.get("story", "")
        if epilogue:
            story = f"{story}\n\n{epilogue}" if story else epilogue

        return {
            "game_over": True,
            "logs": logs,
            "story": story,
            "narrative_reply": "💀 YOUR JOURNEY ENDS HERE.",
        }

    # ── Node: parse ────────────────────────────────────────────
    def node_parse(graph_state: GraphState) -> dict:
        """Classify user intent. Contains all guard logic from process_turn."""
        user_input = graph_state["user_input"]

        # ══════════════════════════════════════════════════════
        #  System 3: ORACLE INJECTION — 10% chance to inject a
        #  random Oracle Event at the start of a turn to spice
        #  up the narrative if the game feels stale.
        #  The drawn action+theme is stashed on state so the TUI
        #  can render it as a styled oracle block.
        # ══════════════════════════════════════════════════════
        if random.random() < 0.10 and rulebook:
            action_table = rulebook.get_oracle_table("action")
            theme_table = rulebook.get_oracle_table("theme")
            if (
                action_table != ["Table not found."]
                and theme_table != ["Table not found."]
            ):
                oracle_action = random.choice(action_table)
                oracle_theme = random.choice(theme_table)
                oracle_event = f"{oracle_action} + {oracle_theme}"

                # Generate a 1-sentence contextual interpretation
                oracle_effect = ""
                try:
                    context_summary = " ".join(
                        m["content"]
                        for m in state.chat_history[-4:]
                        if m.get("content")
                    )
                    effect_resp = gm.client.chat.completions.create(
                        model=gm.model_name,
                        messages=[{
                            "role": "user",
                            "content": (
                                f"Oracle action+theme: \"{oracle_action} + {oracle_theme}\"\n"
                                f"Scene context: {context_summary[:400]}\n\n"
                                "Write ONE short concrete sentence (under 20 words) "
                                "describing what unexpected event or shift this oracle "
                                "result means for the story right now. Be specific and "
                                "dramatic. Example: 'A rider emerges from the fog, "
                                "bearing a sigil thought lost for generations.'"
                            ),
                        }],
                        max_tokens=50,
                        temperature=0.8,
                    )
                    oracle_effect = effect_resp.choices[0].message.content.strip()
                except Exception:
                    oracle_effect = ""

                oracle_injection = (
                    f"[ORACLE EVENT: The world shifts — '{oracle_event}'. "
                    f"Weave this into the scene as an unexpected development.]"
                )
                state.chat_history.append(
                    {"role": "assistant", "content": oracle_injection}
                )
                state.log_history.append(f"🔮 Oracle Event: {oracle_event}")
                # Stash for TUI rendering (cleared after pickup)
                state._pending_oracle_events = getattr(
                    state, "_pending_oracle_events", []
                )
                state._pending_oracle_events.append({
                    "action": oracle_action,
                    "theme": oracle_theme,
                    "event": oracle_event,
                    "effect": oracle_effect,
                })

        # Combat context enrichment — smart default picks the most-progressed combat track
        combat_track = state.get_track("combat")  # smart default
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

        # Call perceive_intent (returns {move_id, confidence, presumed_goal, resource_cost, target_name})
        intent = gm.perceive_intent(enriched_input, rulebook, state.chat_history)
        move_id = intent["move_id"]
        confidence = intent["confidence"]
        presumed_goal = intent.get("presumed_goal", "")
        resource_cost = intent.get("resource_cost", "none")
        target_name = intent.get("target_name", "")

        # ══════════════════════════════════════════════════════
        #  LLM-TRUST POLICY:  We trust perceive_intent's classification.
        #  The old keyword-override blocks have been REMOVED to prevent
        #  the "Flint And" class of bugs (where "strike the flint" forced
        #  a combat move because of a naive keyword match).
        #
        #  Only two narrow structural guards remain:
        #  1. strike/clash without a combat track → enter_the_fray
        #  2. end_the_fight with < 4 progress → downgrade to strike
        #  3. Narrow exception: narrative_only + low confidence + active
        #     combat → enter_the_fray (player is probably trying to fight)
        # ══════════════════════════════════════════════════════

        # Guard: end_the_fight with insufficient progress → strike
        if combat_track and move_id == "end_the_fight":
            if combat_track.progress_score < 4:
                move_id = "strike"

        # Guard: strike/clash without ANY combat track → enter_the_fray
        if not combat_track and move_id in ("strike", "clash"):
            move_id = "enter_the_fray"

        # Narrow exception: narrative_only with low confidence during combat
        if (
            move_id == "narrative_only"
            and confidence < 0.5
            and combat_track
        ):
            move_id = "enter_the_fray"

        # ── Vow rescue: deterministic override. If the player mentions a
        #    vow/oath/swear, it's ALWAYS swear_an_iron_vow. The absurd-vow
        #    check below will catch trolls via LLM.
        if move_id == "narrative_pushback":
            vow_keywords = ["vow", "oath", "swear", "pledge", "promise"]
            if any(kw in user_input.lower() for kw in vow_keywords):
                move_id = "swear_an_iron_vow"

        # ── Vow guards ──
        if move_id == "forsake_your_vow":
            vow_tracks = state.find_tracks_by_type("vow")
            if not vow_tracks:
                move_id = "narrative_pushback"

        if move_id == "swear_an_iron_vow":
            # LLM-based absurdity check: catch trolls without keyword whack-a-mole
            try:
                absurd_resp = gm.client.chat.completions.create(
                    model=gm.model_name,
                    messages=[{
                        "role": "user",
                        "content": (
                            f'An Ironsworn RPG player wants to swear this vow: "{user_input}"\n\n'
                            "Ironsworn is dark-ages low fantasy. Vows can be violent, desperate, "
                            "vengeful, protective, or emotionally intense — all of that FITS.\n"
                            "A vow is ABSURD only if it involves: modern technology, memes, "
                            "internet culture, anachronisms, cannibalism, sexual content, "
                            "or obvious jokes that break the dark-ages fantasy tone.\n\n"
                            "Is this vow absurd? Answer ONLY 'yes' or 'no'."
                        ),
                    }],
                    max_tokens=5,
                    temperature=0.1,
                )
                if absurd_resp.choices[0].message.content.strip().lower().startswith("yes"):
                    move_id = "narrative_pushback"
            except Exception:
                pass  # On failure, let the vow through

        # ══════════════════════════════════════════════════════
        #  ANTI-CHEESE: VOW CAP — Do not swear a new vow if
        #  2+ active vows exist and one has < 2 progress.
        #  (A single active vow at 0 is fine — the player is
        #   just starting their journey.)
        # ══════════════════════════════════════════════════════
        if move_id == "swear_an_iron_vow":
            existing_vows = state.find_tracks_by_type("vow")
            if len(existing_vows) >= 2:
                low_progress_vow = None
                for _vk, vow in existing_vows.items():
                    if vow.progress_score < 2:
                        low_progress_vow = vow
                        break
                if low_progress_vow:
                    cap_msg = (
                        f"You already have an unfinished oath — *{low_progress_vow.name}* "
                        f"({low_progress_vow.progress_score}/10). You cannot swear another "
                        f"until you make meaningful progress on your current quest."
                    )
                    reason = (
                        f"Vow cap: You have {len(existing_vows)} active vows and "
                        f"'{low_progress_vow.name}' has only "
                        f"{low_progress_vow.progress_score}/10 progress."
                    )
                    state.chat_history.append({"role": "user", "content": user_input})
                    state.chat_history.append({"role": "assistant", "content": cap_msg})
                    state.log_history.append(
                        f"[VOW CAP] Blocked new vow — {low_progress_vow.name} has "
                        f"progress {low_progress_vow.progress_score}/10"
                    )
                    return {
                        "turn_type": "blocked",
                        "move_id": "narrative_pushback",
                        "confidence": 1.0,
                        "narrative_reply": f"*{cap_msg}*",
                        "pushback_reason": reason,
                        "target_name": target_name,
                        "logs": [
                            f"⛔ VOW CAP: Blocked swear_an_iron_vow — "
                            f"'{low_progress_vow.name}' has only "
                            f"{low_progress_vow.progress_score}/10 progress"
                        ],
                    }

        # ══════════════════════════════════════════════════════
        #  ANTI-CHEESE: PREP CAP — If the last 2 moves were
        #  secure_an_advantage, force a decisive move next.
        # ══════════════════════════════════════════════════════
        if move_id == "secure_an_advantage":
            _consecutive_prep[0] += 1
        else:
            _consecutive_prep[0] = 0

        if _consecutive_prep[0] > MAX_CONSECUTIVE_PREP:
            cap_msg = (
                "You've prepared enough. The moment demands action, not more planning. "
                "Strike, fight, journey onward, or compel — but stop stalling."
            )
            reason = (
                f"Prep cap: You used Secure an Advantage {_consecutive_prep[0]} times "
                f"in a row. Time to take a decisive action."
            )
            state.chat_history.append({"role": "user", "content": user_input})
            state.chat_history.append({"role": "assistant", "content": cap_msg})
            state.log_history.append(
                f"[PREP CAP] Blocked {_consecutive_prep[0]}th consecutive secure_an_advantage"
            )
            _consecutive_prep[0] = 0
            return {
                "turn_type": "blocked",
                "move_id": "narrative_pushback",
                "confidence": 1.0,
                "narrative_reply": f"*{cap_msg}*",
                "pushback_reason": reason,
                "target_name": "",
                "logs": [
                    f"⛔ PREP CAP: Blocked secure_an_advantage — "
                    f"{MAX_CONSECUTIVE_PREP}+ consecutive preps. "
                    f"Must take a decisive action."
                ],
            }

        # ══════════════════════════════════════════════════════
        #  System 2: TACTICAL COOLDOWN — If the classified move
        #  is in the forbidden_moves list (failed last turn),
        #  reject it with a narrative pushback and force the
        #  player to try a different approach.
        # ══════════════════════════════════════════════════════
        if move_id in _forbidden_moves and move_id not in (
            "narrative_only", "narrative_pushback", "strike", "clash",
            "enter_the_fray", "end_the_fight",  # Never block combat in-progress
        ):
            block_reasons = {
                "heal": "Your supplies are spent and the wound resists further treatment. You must try a different approach.",
                "resupply": "You've scoured every corner — there's nothing left to find here. Move on.",
                "make_camp": "This place offers no more rest. The ground is cold and hostile.",
                "gather_information": "You've learned all you can. The trail leads elsewhere.",
                "compel": "They've stopped listening. Further words will only bring steel.",
                "face_danger": "The same danger blocks you. You need a different approach.",
                "secure_an_advantage": "You've prepared all you can. It's time to act.",
            }
            block_msg = block_reasons.get(
                move_id,
                "You are too shaken to try that again immediately. You must try a different approach.",
            )
            reason = (
                f"Cooldown: {move_id.replace('_', ' ').title()} failed recently. "
                f"You must try a different approach first."
            )
            full_reply = f"*{block_msg}*"
            state.chat_history.append({"role": "user", "content": user_input})
            state.chat_history.append({"role": "assistant", "content": full_reply})
            state.log_history.append(f"[COOLDOWN] {move_id} is forbidden (failed last turn)")
            return {
                "turn_type": "blocked",
                "move_id": "narrative_pushback",
                "confidence": 1.0,
                "narrative_reply": full_reply,
                "pushback_reason": reason,
                "forbidden_moves": list(_forbidden_moves),
                "logs": [
                    f"⛔ TACTICAL COOLDOWN: {move_id} forbidden (failed recently) "
                    f"— blocked. Forbidden list: {_forbidden_moves}"
                ],
            }

        # ══════════════════════════════════════════════════════
        #  MISS STATE INJECTION — If the last turn was a miss,
        #  inject context so the fiction moves forward even if
        #  the player tries to retry the exact same action.
        # ══════════════════════════════════════════════════════
        if _last_outcome_was_miss[0] and _last_miss_context[0]:
            # Prepend the consequence context to the chat history so the
            # LLM is aware the situation has changed since the miss.
            miss_shift = (
                f"[GM NOTE: The last action FAILED. The situation shifted: "
                f"{_last_miss_context[0]}. The player cannot simply retry — "
                f"something has changed.]"
            )
            if state.chat_history and state.chat_history[-1]["role"] == "assistant":
                state.chat_history[-1]["content"] += f"\n\n{miss_shift}"
            _last_outcome_was_miss[0] = False
            _last_miss_context[0] = ""

        # ── Add to chat history ──
        state.chat_history.append({"role": "user", "content": user_input})

        # ── Handle narrative/pushback ──
        if move_id == "narrative_pushback":
            # The LLM flagged this as fiction-breaking. Generate a justification
            # and a brief in-character redirection.
            pushback_categories = [
                "Physically impossible or nonsensical in this world",
                "Meta-gaming or out-of-world reference",
                "Anachronism that breaks the dark-ages tone",
                "Joke, trivial, or grotesque action unfit for Ironsworn",
            ]
            # Ask the LLM to pick a category and give a brief reason
            reason_prompt = (
                f"The player said: \"{user_input}\"\n"
                f"You classified this as narrative_pushback. Pick the best reason:\n"
                + "\n".join(f"{i+1}. {cat}" for i, cat in enumerate(pushback_categories))
                + "\n\nRespond with ONLY the number and a 1-sentence explanation. "
                "Example: '1. You cannot eat a mountain — it is not physically possible.'"
            )
            try:
                reason_resp = gm.client.chat.completions.create(
                    model=gm.model_name,
                    messages=[{"role": "user", "content": reason_prompt}],
                    max_tokens=80,
                    temperature=0.3,
                )
                raw_reason = reason_resp.choices[0].message.content.strip()
                # Extract the category number if present
                cat_num = None
                for i in range(len(pushback_categories)):
                    if raw_reason.startswith(str(i + 1)):
                        cat_num = i
                        break
                if cat_num is not None:
                    pushback_reason = f"{pushback_categories[cat_num]}: {raw_reason.lstrip('0123456789. ')}"
                else:
                    pushback_reason = raw_reason
            except Exception:
                pushback_reason = "The GM deemed this action inappropriate for the fiction."

            reply = gm.respond_narrative(
                user_input, state.log_history, hero.name, state.chat_history
            )
            goal_note = f" [Goal: {presumed_goal}]" if presumed_goal else ""
            return {
                "turn_type": "pushback",
                "move_id": move_id,
                "confidence": confidence,
                "narrative_reply": reply or "",
                "pushback_reason": pushback_reason,
                "target_name": target_name,
                "logs": [f"Pushback: {move_id}{goal_note} — {pushback_reason}"],
            }

        if move_id == "narrative_only":
            reply = gm.respond_narrative(
                user_input, state.log_history, hero.name, state.chat_history
            )
            goal_note = f" [Goal: {presumed_goal}]" if presumed_goal else ""
            logs = [f"Narrative: {move_id}{goal_note}"]

            # ── RESOURCE GUARD: auto-deduct supply/health/spirit ──
            # If perceive_intent flagged a resource_cost, deduct it even
            # though no move was triggered. "I eat a ration" = supply -1.
            if resource_cost and resource_cost != "none":
                old_val = state.get_stat(resource_cost)
                if old_val > 0:
                    new_val = state.update_resource(resource_cost, -1)
                    logs.append(f"⚙ Resource Guard: {resource_cost} -1 → {new_val}")
                    # Append cost info to the narrative reply
                    if reply:
                        reply += f"\n\n*[{resource_cost.title()} -1 → {new_val}]*"
                    # Trigger suffer chains if needed
                    if resource_cost == "health" and new_val < old_val:
                        suffer_msgs = process_suffer_chain("endure_harm", state, mechanics)
                        logs.extend(suffer_msgs)
                    elif resource_cost == "spirit" and new_val < old_val:
                        suffer_msgs = process_suffer_chain("endure_stress", state, mechanics)
                        logs.extend(suffer_msgs)
                    elif resource_cost == "supply" and new_val == 0:
                        suffer_msgs = process_suffer_chain("out_of_supply", state, mechanics)
                        logs.extend(suffer_msgs)
                else:
                    logs.append(f"⚙ Resource Guard: {resource_cost} already at 0 — no deduction")

            return {
                "turn_type": "narrative",
                "move_id": move_id,
                "confidence": confidence,
                "narrative_reply": reply or "",
                "target_name": target_name,
                "logs": logs,
            }

        # ── Clarification loop breaker ──
        if confidence <= 0.8:
            if _clarify_streak[0] >= MAX_CLARIFY_STREAK:
                # Force breakout: use best-guess move, skip clarification
                _clarify_streak[0] = 0
                confidence = 1.0
                goal_note = f" [Goal: {presumed_goal}]" if presumed_goal else ""
                return {
                    "turn_type": "move",
                    "move_id": move_id,
                    "confidence": confidence,
                    "target_name": target_name,
                    "logs": [
                        f"Classified: {move_id} "
                        f"(forced breakout after {MAX_CLARIFY_STREAK} ambiguous turns){goal_note}"
                    ],
                }
            _clarify_streak[0] += 1
        else:
            _clarify_streak[0] = 0

        # ── Move triggered ──
        goal_note = f" [Goal: {presumed_goal}]" if presumed_goal else ""
        name_note = f" [Target: {target_name}]" if target_name else ""
        return {
            "turn_type": "move",
            "move_id": move_id,
            "confidence": confidence,
            "target_name": target_name,
            "logs": [f"Classified: {move_id} (confidence: {confidence:.0%}){goal_note}{name_note}"],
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
            combat_track = state.get_track("combat")  # smart default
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
            best_name = max(vow_tracks, key=lambda k: vow_tracks[k].progress_score)
            vow = vow_tracks[best_name]
            spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
            # Use interrupt to ask for confirmation
            answer = interrupt({
                "type": "forsake_confirm",
                "question": f"Forsaking {vow.name} costs -{spirit_cost} spirit. Confirm? [y/N]",
                "vow_name": vow.name,
                "spirit_cost": spirit_cost,
            })
            if answer and str(answer).lower() == "y":
                state.remove_track("vow", best_name)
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
            progress_msgs = handle_progress_effects(
                move_id, result, state, gm,
                user_input=graph_state.get("user_input", ""),
                target_name=graph_state.get("target_name", ""),
            )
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
            ptp_msgs = apply_pay_the_price(move_id, result, state, mechanics, gm=gm)
            if ptp_msgs:
                suffer_msgs.extend(ptp_msgs)
                # Track consecutive PtP streak for anti-zombie guard
                _ptp_streak[0] += 1
                if _ptp_streak[0] >= MAX_PTP_STREAK:
                    mercy_bonus = 2
                    state.update_resource("momentum", mercy_bonus)
                    suffer_msgs.append(
                        f"Mercy bounce: {_ptp_streak[0]} consecutive misses — "
                        f"+{mercy_bonus} momentum -> {state.get_stat('momentum')}"
                    )
                    _ptp_streak[0] = 0
            else:
                # Reset streak on non-miss turns
                _ptp_streak[0] = 0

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

            # ── MISS STATE INJECTION + TACTICAL COOLDOWN ──
            is_miss = result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE)
            miss_flag = False
            if is_miss:
                miss_flag = True
                _last_outcome_was_miss[0] = True

                # System 2: Add failed move to forbidden list
                if move_id not in _forbidden_moves:
                    _forbidden_moves.append(move_id)
                    logs.append(f"⛔ COOLDOWN: {move_id} added to forbidden list")

                # Generate a brief fiction shift so the player can't blindly retry.
                ptp_context = ""
                for msg in suffer_msgs:
                    if "Pay the Price" in msg:
                        ptp_context = msg
                        break
                if ptp_context:
                    _last_miss_context[0] = ptp_context
                else:
                    miss_shifts = [
                        "A new sound echoes from the darkness — something stirs",
                        "The ground shifts beneath your feet, unstable and treacherous",
                        "A shadow moves at the edge of your vision",
                        "The wind changes, carrying an acrid scent of danger",
                        "Your opponent presses the advantage, forcing you back",
                        "Time slips — the opportunity has passed",
                    ]
                    _last_miss_context[0] = random.choice(miss_shifts)
            else:
                _last_outcome_was_miss[0] = False
                _last_miss_context[0] = ""
                # System 2: Clear forbidden list on a successful turn
                if _forbidden_moves:
                    logs.append(f"✅ COOLDOWN CLEARED: {_forbidden_moves}")
                    _forbidden_moves.clear()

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
                "last_action_was_miss": miss_flag,
                "forbidden_moves": list(_forbidden_moves),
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

        # Edge-case guard: proposal was None and nothing is pending.
        # Log the anomaly so it surfaces in simulation reports.
        logs.append("WARNING: node_execute called with no proposal and no pending moves.")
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

    # ══════════════════════════════════════════════════════════
    #  System 3 — REACTION CHAIN: node_gm_move
    #  On a MISS, instead of looping back to the player, the
    #  GM describes a new threat / consequence.  The player
    #  must react to the new situation on the next turn.
    # ══════════════════════════════════════════════════════════
    def node_gm_move(graph_state: GraphState) -> dict:
        """Active GM: on a miss, the world fights back before returning control."""
        logs = list(graph_state.get("logs", []))
        existing_story = graph_state.get("story", "")

        # Build an oracle seed for flavor
        oracle_seed = "The world shifts"
        if rulebook:
            action_table = rulebook.get_oracle_table("action")
            theme_table = rulebook.get_oracle_table("theme")
            if (
                action_table != ["Table not found."]
                and theme_table != ["Table not found."]
            ):
                oracle_seed = (
                    f"{random.choice(action_table)} + {random.choice(theme_table)}"
                )

        # Use the GM's LLM to generate a reactive narrative threat
        recent_chat = state.chat_history[-6:] if state.chat_history else []
        gm_move_prompt = (
            "You are the GM for an Ironsworn dark-fantasy RPG. The player just FAILED.\n\n"
            "Your job: describe what the world does BACK. This is not a pause — the world ATTACKS.\n\n"
            "RULES:\n"
            "- 1-2 sentences. Fast, specific, visceral.\n"
            "- Name the threat: a blade, a scream, a crack in the ice, a torch going out.\n"
            "- The threat must DEMAND a response — end with an implicit 'what do you do?'\n"
            "- Do NOT resolve the threat. Leave it hanging.\n"
            "- Do NOT mention dice, stats, moves, or game mechanics.\n"
            "- Dark, gritty, low-fantasy. No poetry, no philosophy.\n\n"
            f"Oracle seed: {oracle_seed}\n"
        )

        try:
            response = gm.client.chat.completions.create(
                model=gm.model_name,
                messages=[
                    {"role": "system", "content": gm_move_prompt},
                    *recent_chat,
                    {"role": "user", "content": "Describe what happens next — the world's reaction."},
                ],
                temperature=0.9,
                max_tokens=300,
            )
            from phase1_agent import _trim_to_last_sentence
            gm_reaction = _trim_to_last_sentence(response.choices[0].message.content.strip())
        except Exception:
            gm_reaction = (
                "The ground trembles. A new danger emerges from the shadows, "
                "demanding your immediate attention."
            )

        logs.append(f"⚔ GM MOVE: {gm_reaction[:120]}...")

        # Inject into chat history so the player's next turn reacts to this
        state.chat_history.append({"role": "assistant", "content": gm_reaction})
        state.log_history.append(f"GM Move: {gm_reaction[:200]}")

        combined_story = existing_story
        if combined_story:
            combined_story += f"\n\n---\n\n*The world reacts:* {gm_reaction}"
        else:
            combined_story = f"*The world reacts:* {gm_reaction}"

        return {
            "story": combined_story,
            "logs": logs,
        }

    # ── Routing functions ──────────────────────────────────────

    def after_check_vitality(graph_state: GraphState) -> str:
        """Route after vitality check: death pending → execute, else → parse."""
        pending = graph_state.get("pending_moves", [])
        if pending:
            return "execute"  # Death/desolation move queued
        return "parse"

    def after_parse(graph_state: GraphState) -> str:
        """Route after node_parse based on turn type and confidence."""
        turn_type = graph_state.get("turn_type", "")
        if turn_type in ("narrative", "pushback", "blocked"):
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
        """Route after node_execute: pending → loop, game_over → game_over node,
        miss → gm_move (reaction chain), else → narrate."""
        if graph_state.get("game_over"):
            return "game_over"
        pending = graph_state.get("pending_moves", [])
        if pending:
            return "execute"
        # System 3: On a miss, route to GM move instead of narrate
        if graph_state.get("last_action_was_miss"):
            return "gm_move"
        return "narrate"

    # ── Build the StateGraph ───────────────────────────────────

    graph = StateGraph(GraphState)

    # Add nodes
    graph.add_node("check_vitality", node_check_vitality)
    graph.add_node("parse", node_parse)
    graph.add_node("clarify", node_clarify)
    graph.add_node("propose", node_propose)
    graph.add_node("execute", node_execute)
    graph.add_node("narrate", node_narrate)
    graph.add_node("gm_move", node_gm_move)
    graph.add_node("game_over", node_game_over)

    # Add edges: START → check_vitality
    graph.add_edge(START, "check_vitality")

    graph.add_conditional_edges("check_vitality", after_check_vitality, {
        "execute": "execute",
        "parse": "parse",
    })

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
        "gm_move": "gm_move",
        "game_over": "game_over",
    })

    graph.add_edge("narrate", END)
    graph.add_edge("gm_move", END)
    graph.add_edge("game_over", END)

    # Compile with checkpointer for interrupt support
    checkpointer = MemorySaver()
    return graph.compile(checkpointer=checkpointer)
