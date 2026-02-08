"""
main_rich.py — Disco Elysium–style TUI for the Ironsworn RPG Engine.

Two-column Rich dashboard:
  Left  ("THE PSYCHE")  — Agent reasoning + character stats
  Right ("THE WORLD")   — Narrative story log rendered as Markdown

Requires: pip install rich
"""

import re
import sys
import uuid
import random
from dotenv import load_dotenv
from langfuse import observe, propagate_attributes, get_client

# Rich TUI imports
from rich.console import Console
from rich.layout import Layout
from rich.panel import Panel
from rich.markdown import Markdown
from rich.text import Text
from rich.table import Table
from rich.prompt import Prompt
from rich import box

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

# Unique session ID
SESSION_ID = str(uuid.uuid4())

# ── Constants (mirrored from main.py) ─────────────────────────────
DEFAULT_FOE_RANK = Rank.DANGEROUS
DEFAULT_JOURNEY_RANK = Rank.DANGEROUS

XP_PER_RANK = {
    Rank.TROUBLESOME: 1,
    Rank.DANGEROUS: 2,
    Rank.FORMIDABLE: 3,
    Rank.EXTREME: 4,
    Rank.EPIC: 5,
}

HARM_ON_MISS = {}  # Combat miss harm removed — Pay the Price handles it per RAW
STRESS_ON_MISS = {}  # Compel miss stress removed — Pay the Price handles it per RAW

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

# ── Shared Console ────────────────────────────────────────────────
console = Console()

# Maximum narrative log entries shown in the right column
MAX_LOG_ENTRIES = 5


# ══════════════════════════════════════════════════════════════════
#  LAYOUT RENDERING
# ══════════════════════════════════════════════════════════════════


def build_stats_table(state: IronswornGameState) -> Table:
    """Build a Rich Table showing the character's current stats."""
    tbl = Table(
        show_header=False,
        box=box.SIMPLE_HEAVY,
        padding=(0, 1),
        expand=True,
    )
    tbl.add_column("Stat", style="bold", ratio=1)
    tbl.add_column("Val", justify="right", ratio=1)

    # Core stats with distinct colours
    stat_styles = {
        "edge": "bold green",
        "heart": "bold magenta",
        "iron": "bold red",
        "shadow": "bold blue",
        "wits": "bold cyan",
    }
    for stat_name, style in stat_styles.items():
        val = state.character.stats.get(stat_name, 0)
        tbl.add_row(
            Text(stat_name.upper(), style=style),
            Text(str(val), style=style),
        )

    tbl.add_row(Text("─" * 14, style="dim"), Text("", style="dim"))

    # Resource tracks
    hp = state.get_stat("health")
    sp = state.get_stat("spirit")
    su = state.get_stat("supply")
    mom = state.get_stat("momentum")
    mom_max = state.effective_momentum_max

    tbl.add_row(Text("Health", style="red"), Text(f"{hp}/5", style="red"))
    tbl.add_row(Text("Spirit", style="magenta"), Text(f"{sp}/5", style="magenta"))
    tbl.add_row(Text("Supply", style="yellow"), Text(f"{su}/5", style="yellow"))
    tbl.add_row(
        Text("Momentum", style="bright_white"),
        Text(f"{mom}/{mom_max}", style="bright_white"),
    )
    tbl.add_row(
        Text("Bonds", style="cyan"),
        Text(f"{state.character.bonds // 4}/10", style="cyan"),
    )
    tbl.add_row(
        Text("XP", style="bright_yellow"),
        Text(
            f"{state.character.xp_earned}e/{state.character.xp_spent}s",
            style="bright_yellow",
        ),
    )

    # Conditions
    if state.character.debilities:
        conds = ", ".join(c.value for c in state.character.debilities)
        tbl.add_row(Text("─" * 14, style="dim"), Text("", style="dim"))
        tbl.add_row(Text("Conditions", style="bold red"), Text(conds, style="red"))

    # Progress tracks
    if state.progress_tracks:
        tbl.add_row(Text("─" * 14, style="dim"), Text("", style="dim"))
        for _key, track in state.progress_tracks.items():
            tbl.add_row(
                Text(track.name, style="bold white"),
                Text(f"{track.progress_score}/10", style="white"),
            )

    return tbl


def build_psyche_panel(state: IronswornGameState, reasoning: str) -> Panel:
    """Left column: agent reasoning + stats."""
    parts = []

    # Agent reasoning section
    if reasoning:
        parts.append(Text("INTERNAL LOGIC", style="bold cyan underline"))
        parts.append(Text(""))
        # Wrap reasoning in dim cyan to represent inner thought
        for line in reasoning.split("\n"):
            parts.append(Text(line, style="dim cyan"))
        parts.append(Text(""))
        parts.append(Text("─" * 24, style="dim"))
        parts.append(Text(""))

    # Stats section
    parts.append(Text("CHARACTER SHEET", style="bold white underline"))
    parts.append(Text(""))

    group = Text()
    for part in parts:
        group.append_text(part)
        group.append("\n")

    # We return a layout-compatible renderable by composing text + table
    from rich.console import Group

    content = Group(group, build_stats_table(state))

    return Panel(
        content,
        title="[bold bright_white on black] T H E   P S Y C H E [/]",
        border_style="cyan",
        box=box.DOUBLE,
        padding=(1, 2),
    )


def build_world_panel(log_entries: list[str], max_height: int = 0) -> Panel:
    """Right column: narrative story log, auto-scrolled to show latest content.

    When *max_height* is provided the function works backwards from the most
    recent entry and only includes as many entries as will fit inside the
    panel, so the newest text is always visible (no bottom-clipping).
    """
    from io import StringIO

    if not log_entries:
        md = Markdown("*The story has not yet begun...*")
        return Panel(
            md,
            title="[bold bright_white on black] T H E   W O R L D [/]",
            border_style="bright_white",
            box=box.DOUBLE,
            padding=(1, 2),
        )

    # Available lines inside the panel (border 2 + padding 2 + title 1)
    inner_height = max(6, max_height - 5) if max_height else 200
    # Approximate content width (3/4 of terminal minus panel chrome)
    panel_width = max(40, (console.size.width * 3 // 4) - 8)

    # Work backwards from the newest entry, accumulating only what fits.
    candidates = log_entries[-MAX_LOG_ENTRIES:]
    selected: list[str] = []
    used_lines = 0

    for entry in reversed(candidates):
        # Measure how many terminal lines this entry would occupy by
        # rendering the Markdown into a temporary console.
        buf = Console(file=StringIO(), width=panel_width, highlight=False)
        buf.print(Markdown(entry))
        entry_lines = buf.file.getvalue().count("\n")
        # +2 for the "---" separator between entries
        needed = entry_lines + (2 if selected else 0)

        if used_lines + needed > inner_height and selected:
            break  # adding this entry would overflow — stop here

        selected.insert(0, entry)
        used_lines += needed

    md_source = "\n\n---\n\n".join(selected)
    md = Markdown(md_source)

    return Panel(
        md,
        title="[bold bright_white on black] T H E   W O R L D [/]",
        border_style="bright_white",
        box=box.DOUBLE,
        padding=(1, 2),
    )


def render_dashboard(
    state: IronswornGameState,
    reasoning: str,
    log_entries: list[str],
) -> None:
    """Clear the terminal and render the full two-column dashboard.

    Uses the full terminal height so the layout fills the screen.
    Leave 2 rows free at the bottom for the input prompt.
    """
    console.clear()

    term_height = console.size.height - 2  # reserve rows for prompt

    layout = Layout(size=term_height)
    layout.split_row(
        Layout(name="psyche", ratio=1),
        Layout(name="world", ratio=3),
    )
    layout["psyche"].update(build_psyche_panel(state, reasoning))
    layout["world"].update(build_world_panel(log_entries, max_height=term_height))

    console.print(layout)


# ══════════════════════════════════════════════════════════════════
#  GAME MECHANICS  (identical logic to main.py)
# ══════════════════════════════════════════════════════════════════


def add_miss_consequences(move_id, result):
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
            # "Roll twice more on this table. Both results occur."
            rolls_remaining += 2
        # All other results (3-50, 77-85, 91-94) are narrative-only —
        # the narrator/GM weaves them into the fiction.

    return messages


def trigger_suffer_move(move_id, state, mechanics):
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
    return any(phrase in msg for msg in suffer_messages for phrase in _GAME_OVER_PHRASES)


# ── Traced pipeline steps ─────────────────────────────────────────


@observe(name="opening_scene")
def traced_opening_scene(gm, hero_name):
    return gm.deliver_opening_scene(hero_name)


@observe(name="game_turn")
def process_turn(gm, user_input, state, rulebook, hero):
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

    move_id = gm.perceive_intent(enriched_input, rulebook, state.chat_history)

    if combat_track:
        lower_input = user_input.lower()
        progress = combat_track.progress_score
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
        elif progress >= 10 and move_id == "strike":
            move_id = "end_the_fight"

        # Guard: end_the_fight at very low progress is a near-guaranteed miss.
        # Redirect to strike and let the player build progress first.
        if move_id == "end_the_fight" and progress < 4:
            move_id = "strike"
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
    # If the LLM hallucinated this (e.g. player said "I vow to eat..."),
    # redirect to pushback since the intent is absurd, not vow management.
    if move_id == "forsake_your_vow":
        vow_tracks = state.find_tracks_by_type("vow")
        if not vow_tracks:
            move_id = "narrative_pushback"

    # Guard: swear_an_iron_vow for absurd/impossible vows should be pushback.
    # The LLM sometimes sees "vow" and auto-classifies even absurd content.
    if move_id == "swear_an_iron_vow":
        absurd_vow_keywords = ["eat", "cannib", "consume the", "devour"]
        if any(kw in user_input.lower() for kw in absurd_vow_keywords):
            move_id = "narrative_pushback"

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

    proposal = gm.propose_action(move_id, state, user_input)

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


def apply_resource_updates(state, result):
    changes = []
    for resource, delta in result.resource_updates.items():
        new_val = state.update_resource(resource, delta)
        direction = "+" if delta > 0 else ""
        changes.append(f"{resource.title()} {direction}{delta} -> {new_val}")
    return changes


def handle_progress_effects(move_id, result, state, gm):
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


# ══════════════════════════════════════════════════════════════════
#  MAIN GAME LOOP
# ══════════════════════════════════════════════════════════════════


def run_game():
    # ── 1. Setup ──────────────────────────────────────────────────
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
        model_name="gpt-4o-mini", rulebook=rulebook, mechanics=mechanics
    )
    logger = JSONLInteractionLogger(filepath="game_log.jsonl", session_id=SESSION_ID)

    # Mutable TUI state
    narrative_log: list[str] = []  # Markdown strings for the right column
    agent_reasoning: str = ""  # Current reasoning for the left column

    # ── Enter alternate screen buffer (full-screen mode) ──────────
    # This is the same mechanism vim/htop/less use.  When the game
    # exits, the terminal is restored to its previous state.
    sys.stdout.write("\033[?1049h")  # enter alt screen
    sys.stdout.flush()

    try:
        _run_game_inner(
            hero,
            state,
            rulebook,
            mechanics,
            gm,
            logger,
            narrative_log,
            agent_reasoning,
        )
    finally:
        # ── Exit alternate screen buffer ──────────────────────────
        sys.stdout.write("\033[?1049l")  # leave alt screen
        sys.stdout.flush()

    # ── Cleanup ───────────────────────────────────────────────────
    get_client().flush()
    console.print(
        Panel(
            "[bold bright_white]Traces flushed to Langfuse. Session complete.[/]",
            border_style="dim",
        )
    )


def _run_game_inner(
    hero, state, rulebook, mechanics, gm, logger, narrative_log, agent_reasoning
):
    """Inner game loop — runs inside the alternate screen buffer."""

    # ── 2. Opening Scene ──────────────────────────────────────────
    with propagate_attributes(session_id=SESSION_ID, user_id=hero.name):
        gm._opening_hero = {
            "name": hero.name,
            "stats": ", ".join(f"{k}: {v}" for k, v in hero.stats.items()),
        }

        # Show a loading screen while the GM generates the opening
        render_dashboard(state, "*The GM is setting the scene...*", narrative_log)

        opening = gm.generate_opening_scene(rulebook)
        if not opening:
            opening = traced_opening_scene(gm, hero.name)
        if opening:
            narrative_log.append(opening)
            state.log_history.append(f"Opening Scene: {opening}")
            state.chat_history.append({"role": "assistant", "content": opening})
            narrative_log.append("*A Vow is required to begin your journey.*")
        else:
            narrative_log.append("*The world awaits. Speak to begin.*")

        # Initial render
        render_dashboard(state, "", narrative_log)

        # ── 3. Game Loop ──────────────────────────────────────────
        last_snapshot = None
        pushback_count = 0  # Escalating consequences for repeated absurd inputs

        while True:
            # Prompt at the bottom
            try:
                user_input = Prompt.ask(
                    f"\n[bold bright_white][{hero.name}][/]",
                    console=console,
                )
            except (EOFError, KeyboardInterrupt):
                break

            # Strip ANSI escape sequences (arrow keys, etc.) that Rich may
            # capture as raw text, then discard if nothing meaningful remains.
            user_input = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", user_input).strip()

            if not user_input:
                continue

            if user_input.lower() in ("quit", "exit"):
                break

            # ── Help ──────────────────────────────────────────────
            if user_input.lower() in ("help", "?"):
                agent_reasoning = (
                    "COMMANDS\n"
                    "status / tracks — Stats & progress\n"
                    "undo — Revert last roll\n"
                    "oracle — Oracle tables\n"
                    "oracle <table> — Roll an oracle\n"
                    "oracle ask [odds] — Yes/no question\n"
                    "oracle ptp — Pay the Price\n"
                    "rules <keyword> — Search moves\n"
                    "advance — Spend XP\n"
                    "milestone — Mark vow progress\n"
                    "forsake — Abandon a vow\n"
                    "help / ? — This help\n"
                    "quit / exit — End session"
                )
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Undo ──────────────────────────────────────────────
            if user_input.lower() == "undo":
                if last_snapshot:
                    state.load_snapshot(last_snapshot)
                    last_snapshot = None
                    agent_reasoning = "State restored to before last roll."
                    if narrative_log:
                        narrative_log.pop()
                else:
                    agent_reasoning = "Nothing to undo."
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Status ────────────────────────────────────────────
            if user_input.lower() in ("status", "tracks"):
                agent_reasoning = "Displaying full character status."
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Oracle ────────────────────────────────────────────
            if user_input.lower().startswith("oracle"):
                parts = user_input.split(maxsplit=2)
                oracle_msg = ""
                if len(parts) >= 2 and parts[1].lower() == "ask":
                    likelihood = parts[2].strip() if len(parts) > 2 else "50/50"
                    oracle_result = mechanics.resolve_oracle_roll(likelihood)
                    answer = oracle_result["answer"].upper()
                    roll_val = oracle_result["roll"]
                    threshold = oracle_result["threshold"]
                    oracle_msg = f"**Ask the Oracle** ({likelihood}): **{answer}** (d100: {roll_val}, threshold: {threshold})"
                elif len(parts) >= 2 and parts[1].lower() == "ptp":
                    ptp_result = mechanics.resolve_pay_the_price()
                    oracle_msg = f"**Pay the Price** (d100: {ptp_result['roll']}): {ptp_result['result']}"
                elif len(parts) < 2:
                    tables = (
                        sorted(rulebook.oracles_index.keys())
                        if rulebook.oracles_index
                        else []
                    )
                    oracle_msg = (
                        "**Oracle Tables:** " + ", ".join(tables)
                        if tables
                        else "No oracle tables loaded."
                    )
                else:
                    table_name = parts[1].strip()
                    table = rulebook.get_oracle_table(table_name)
                    roll = random.choice(table)
                    oracle_msg = f"**Oracle** ({table_name}): {roll}"
                narrative_log.append(oracle_msg)
                agent_reasoning = "Oracle consulted."
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Rules Search ──────────────────────────────────────
            if user_input.lower().startswith("rules"):
                parts = user_input.split(maxsplit=1)
                if len(parts) < 2 or not parts[1].strip():
                    agent_reasoning = "Usage: rules <keyword>"
                else:
                    query = parts[1].strip()
                    matches = rulebook.search_rules(query)
                    if not matches:
                        agent_reasoning = f"No moves matching '{query}'."
                    else:
                        lines = []
                        for m in matches:
                            text = rulebook.get_move_text(m)
                            lines.append(f"**{m}**: {text[:100]}...")
                        agent_reasoning = "Rules found:\n" + "\n".join(lines)
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Advance ───────────────────────────────────────────
            if user_input.lower().startswith("advance"):
                xp_avail = state.character.xp_earned - state.character.xp_spent
                agent_reasoning = (
                    f"XP available: {xp_avail}\n"
                    f"• 3 XP to add a new asset\n"
                    f"• 2 XP to upgrade an existing asset\n"
                    "Use 'advance new <name>' or 'advance upgrade'."
                )
                parts = user_input.split(maxsplit=2)
                if len(parts) >= 2 and parts[1].lower() == "new":
                    if xp_avail < 3:
                        agent_reasoning += "\nNot enough XP (need 3)."
                    else:
                        asset_name = parts[2].strip() if len(parts) > 2 else "New Asset"
                        new_asset = Asset(
                            name=asset_name,
                            category="Acquired",
                            abilities=["(Describe ability)"],
                        )
                        state.character.assets.append(new_asset)
                        state.character.xp_spent += 3
                        agent_reasoning += f"\nAdded asset: {asset_name} (spent 3 XP)"
                elif len(parts) >= 2 and parts[1].lower() == "upgrade":
                    if xp_avail < 2:
                        agent_reasoning += "\nNot enough XP (need 2)."
                    else:
                        state.character.xp_spent += 2
                        agent_reasoning += "\nUpgraded asset (spent 2 XP)"
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Milestone ─────────────────────────────────────────
            if user_input.lower().startswith("milestone"):
                vow_tracks = state.find_tracks_by_type("vow")
                if not vow_tracks:
                    agent_reasoning = "No active vows to mark progress on."
                else:
                    vow_items = list(vow_tracks.items())
                    if len(vow_items) == 1:
                        pick = 0
                    else:
                        render_dashboard(
                            state, "Pick a vow (enter number)...", narrative_log
                        )
                        choices = "\n".join(
                            f"[{i}] {t.name}: {t.progress_display}"
                            for i, (_, t) in enumerate(vow_items)
                        )
                        agent_reasoning = f"Vows:\n{choices}"
                        render_dashboard(state, agent_reasoning, narrative_log)
                        try:
                            pick = int(Prompt.ask("[bold]Vow #[/]", console=console))
                        except (ValueError, EOFError):
                            agent_reasoning = "Invalid selection."
                            render_dashboard(state, agent_reasoning, narrative_log)
                            continue
                    if 0 <= pick < len(vow_items):
                        vow_key, vow = vow_items[pick]
                        ticks_added = vow.mark_progress()
                        boxes_added = ticks_added // 4
                        agent_reasoning = (
                            f"Reach a Milestone! Marked {boxes_added} progress on "
                            f"{vow.name}: {vow.progress_display}"
                        )
                        if vow.progress_score >= 8:
                            agent_reasoning += f"\nVow progress high ({vow.progress_score}/10) — Fulfill Your Vow!"
                    else:
                        agent_reasoning = "Invalid selection."
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Forsake ───────────────────────────────────────────
            if user_input.lower().startswith("forsake"):
                vow_tracks = state.find_tracks_by_type("vow")
                if not vow_tracks:
                    agent_reasoning = "No active vows to forsake."
                    render_dashboard(state, agent_reasoning, narrative_log)
                    continue
                vow_items = list(vow_tracks.items())
                if len(vow_items) == 1:
                    pick = 0
                else:
                    choices = "\n".join(
                        f"[{i}] {t.name} ({t.rank.value}): {t.progress_display}"
                        for i, (_, t) in enumerate(vow_items)
                    )
                    agent_reasoning = f"Vows:\n{choices}"
                    render_dashboard(state, agent_reasoning, narrative_log)
                    try:
                        pick = int(
                            Prompt.ask("[bold]Vow # to forsake[/]", console=console)
                        )
                    except (ValueError, EOFError):
                        agent_reasoning = "Invalid selection."
                        render_dashboard(state, agent_reasoning, narrative_log)
                        continue
                if 0 <= pick < len(vow_items):
                    vow_key, vow = vow_items[pick]
                    spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
                    confirm = Prompt.ask(
                        f"[bold red]Forsaking {vow.name} costs -{spirit_cost} spirit. Confirm? [y/N][/]",
                        console=console,
                    )
                    if confirm.lower() != "y":
                        agent_reasoning = "Cancelled."
                        render_dashboard(state, agent_reasoning, narrative_log)
                        continue
                    state.remove_track(vow_key)
                    spirit_before = state.get_stat("spirit")
                    new_spirit = state.update_resource("spirit", -spirit_cost)
                    suffer_lines = []
                    spirit_after = state.get_stat("spirit")
                    if spirit_after < spirit_before:
                        suffer_lines = process_suffer_chain(
                            "endure_stress", state, mechanics
                        )
                    condition_msgs = state.check_and_apply_conditions()
                    agent_reasoning = (
                        f"Vow forsaken: {vow.name}\n"
                        f"Spirit -{spirit_cost} -> {new_spirit}\n"
                        + "\n".join(suffer_lines + condition_msgs)
                    )
                    narrative_log.append(
                        f"*You forsake your vow: {vow.name}. The weight of broken oaths settles on your shoulders.*"
                    )
                else:
                    agent_reasoning = "Invalid selection."
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ══════════════════════════════════════════════════════
            #  MAIN TURN FLOW
            # ══════════════════════════════════════════════════════

            # Show thinking state
            agent_reasoning = "*The GM is reading your intent...*"
            render_dashboard(state, agent_reasoning, narrative_log)

            # A. Classify intent + get proposal
            turn = process_turn(gm, user_input, state, rulebook, hero)

            # ── Pushback: absurd/tonally-wrong input ─────────────
            # Pushback is a META consequence — no Endure Stress saving
            # throw.  Spirit drops directly, conditions mark directly.
            if turn["type"] == "pushback":
                pushback_count += 1
                reply = turn["reply"] or ""

                # Escalating consequences (no dice — this is GM fiat)
                if pushback_count >= 3:
                    # Severe: -2 spirit, -1 momentum (no save)
                    state.update_resource("spirit", -2)
                    state.update_resource("momentum", -1)
                    penalty_msg = (
                        "*The weight of your foolishness bears down. "
                        "Your spirit falters and your momentum slips.*"
                    )
                    agent_reasoning = (
                        f"GM PUSHBACK ({pushback_count}x) — "
                        f"Spirit -2 -> {state.get_stat('spirit')}, "
                        f"Momentum -1 -> {state.get_stat('momentum')}\n"
                        "The world does not suffer fools."
                    )
                elif pushback_count >= 2:
                    # Moderate: -1 spirit (no save)
                    state.update_resource("spirit", -1)
                    penalty_msg = (
                        "*A hollow feeling gnaws at your resolve. "
                        "You are losing yourself.*"
                    )
                    agent_reasoning = (
                        f"GM PUSHBACK ({pushback_count}x) — "
                        f"Spirit -1 -> {state.get_stat('spirit')}\n"
                        "Repeated absurdity drains the spirit."
                    )
                else:
                    # First offense: warning + mild spirit tap
                    state.update_resource("spirit", -1)
                    penalty_msg = (
                        "*The fiction resists. A chill runs through you.*"
                    )
                    agent_reasoning = (
                        f"GM PUSHBACK — Spirit -1 -> "
                        f"{state.get_stat('spirit')}\n"
                        "Further absurdity will carry harsher consequences."
                    )

                # Direct condition marking at spirit 0 (no Endure Stress roll)
                if state.get_stat("spirit") == 0:
                    debils = state.character.debilities
                    if Condition.SHAKEN not in debils:
                        debils.add(Condition.SHAKEN)
                        agent_reasoning += "\nMarked: Shaken"
                        penalty_msg += "\n*Your hands tremble. You are Shaken.*"
                    elif Condition.CORRUPTED not in debils:
                        debils.add(Condition.CORRUPTED)
                        agent_reasoning += "\nMarked: Corrupted"
                        penalty_msg += (
                            "\n*Something twists inside you. You are Corrupted.*"
                        )
                    else:
                        # Both marked — Face Desolation (this one IS a roll)
                        agent_reasoning += (
                            "\nShaken & Corrupted at spirit 0 — Face Desolation!"
                        )
                        desolation_msgs = process_suffer_chain(
                            "face_desolation", state, mechanics
                        )
                        if desolation_msgs:
                            agent_reasoning += "\n" + "\n".join(desolation_msgs)
                        penalty_msg += (
                            "\n*The abyss stares back. You face desolation.*"
                        )
                        if is_game_over(desolation_msgs):
                            narrative_log.append(reply)
                            narrative_log.append(penalty_msg)
                            narrative_log.append(
                                "*Your story ends here. The darkness claims you.*"
                            )
                            agent_reasoning += "\n\n** GAME OVER **"
                            render_dashboard(
                                state, agent_reasoning, narrative_log
                            )
                            logger.log_narrative(user_input, reply)
                            get_client().flush()
                            return

                narrative_log.append(reply)
                if pushback_count >= 1:
                    narrative_log.append(penalty_msg)

                state.chat_history.append({"role": "assistant", "content": reply})
                state.log_history.append(f"Pushback: {user_input}")
                logger.log_narrative(user_input, reply)
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Legitimate narrative (no move triggered) ──────
            if turn["type"] == "narrative":
                # Narrative alone doesn't prove engagement — only decay
                # the counter by 1. Real moves (below) fully reset it.
                pushback_count = max(0, pushback_count - 1)
                reply = turn["reply"]
                if reply:
                    narrative_log.append(reply)
                    state.chat_history.append({"role": "assistant", "content": reply})
                    state.log_history.append(f"Narrative: {user_input}")
                    agent_reasoning = "Narrative response (no move triggered)."
                else:
                    narrative_log.append("*The GM is silent.*")
                    agent_reasoning = "No response from GM."
                logger.log_narrative(user_input, reply)
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # ── Move triggered — reset pushback counter ───────
            pushback_count = 0

            # B. Handle special no-roll moves
            move_id = turn["move_id"]

            if move_id == "turn_the_tide":
                combat_track = state.get_track("combat")
                if not combat_track:
                    agent_reasoning = "Turn the Tide requires an active combat."
                elif not combat_track.turn_the_tide_available:
                    agent_reasoning = "Turn the Tide already used this fight."
                else:
                    combat_track.turn_the_tide_available = False
                    state._turn_the_tide_bonus = True
                    agent_reasoning = (
                        "Turn the Tide! You seize initiative.\n"
                        "Next Strike/Clash gains +1. On hit, +1 bonus momentum."
                    )
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            if move_id == "forsake_your_vow":
                vow_tracks = state.find_tracks_by_type("vow")
                if not vow_tracks:
                    agent_reasoning = "No active vows to forsake."
                    render_dashboard(state, agent_reasoning, narrative_log)
                    continue
                best_key = max(vow_tracks, key=lambda k: vow_tracks[k].progress_score)
                vow = vow_tracks[best_key]
                spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
                confirm = Prompt.ask(
                    f"[bold red]Forsaking {vow.name} costs -{spirit_cost} spirit. Confirm? [y/N][/]",
                    console=console,
                )
                if confirm.lower() != "y":
                    agent_reasoning = "Cancelled."
                    render_dashboard(state, agent_reasoning, narrative_log)
                    continue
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
                agent_reasoning = (
                    f"Vow forsaken: {vow.name}\n"
                    f"Spirit -{spirit_cost} -> {new_spirit}\n"
                    + "\n".join(suffer_lines + condition_msgs)
                )
                narrative_log.append(f"*You forsake your vow: {vow.name}.*")
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # C. Show proposal — update the PSYCHE column with reasoning
            proposal: ActionProposal = turn["proposal"]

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
            agent_reasoning = proposal_text

            # Render the proposal so the player can "see" the AI thinking
            render_dashboard(state, agent_reasoning, narrative_log)

            # Ask for confirmation
            confirm = Prompt.ask(
                "[bold bright_white]Proceed? [Y/n][/]",
                default="y",
                console=console,
            )
            if confirm.lower() == "n":
                agent_reasoning = "Action cancelled."
                render_dashboard(state, agent_reasoning, narrative_log)
                continue

            # D. Execute the roll
            agent_reasoning += "\n\n*Rolling dice...*"
            render_dashboard(state, agent_reasoning, narrative_log)

            last_snapshot = state.create_snapshot()
            result, story = resolve_move(gm, proposal, state, mechanics, rulebook)

            # D2. Miss consequences
            add_miss_consequences(move_id, result)

            # E. Resource tracking
            health_before = state.get_stat("health")
            spirit_before = state.get_stat("spirit")
            supply_before = state.get_stat("supply")
            momentum_before = state.get_stat("momentum")
            changes = apply_resource_updates(state, result)
            progress_msgs = handle_progress_effects(move_id, result, state, gm)
            critical_msgs = apply_critical_progress_effects(move_id, result, state, gm)
            progress_msgs.extend(critical_msgs)

            # F. Suffer moves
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
            momentum_delta = result.resource_updates.get("momentum", 0)
            if (
                momentum_before + momentum_delta < -6
                and state.get_stat("momentum") == -6
            ):
                suffer_msgs.extend(
                    process_suffer_chain("face_a_setback", state, mechanics)
                )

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

            # F2. Pay the Price — automatic on misses for non-combat moves
            ptp_msgs = apply_pay_the_price(
                move_id, result, state, mechanics
            )
            if ptp_msgs:
                suffer_msgs.extend(ptp_msgs)
                # Add PtP text to narrative log so the player sees it
                narrative_log.append(
                    "*" + ptp_msgs[0] + "*"  # italicize the headline
                )

            condition_msgs = state.check_and_apply_conditions()

            # G. Build the updated reasoning (post-roll)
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
            mech_lines.extend(condition_msgs)
            agent_reasoning = proposal_text + "\n\n" + "\n".join(mech_lines)

            # H. Append narrative to the story log
            narrative_log.append(story)
            state.log_history.append(f"Action: {user_input} -> {result.outcome.value}")
            state.chat_history.append({"role": "assistant", "content": story})
            logger.log_turn(user_input, proposal, result, story)

            # I. Check for game-over (Face Death / Face Desolation miss)
            if is_game_over(suffer_msgs):
                narrative_log.append(
                    "*Your story ends here. The darkness claims you.*"
                )
                agent_reasoning += "\n\n** GAME OVER **"
                render_dashboard(state, agent_reasoning, narrative_log)
                get_client().flush()
                return

            # Final render for this turn
            render_dashboard(state, agent_reasoning, narrative_log)


if __name__ == "__main__":
    run_game()
