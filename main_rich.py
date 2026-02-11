"""
main_rich.py — Disco Elysium–style TUI for the Ironsworn RPG Engine.

Two-column Rich dashboard:
  Left  ("THE PSYCHE")  — Agent reasoning + character stats
  Right ("THE WORLD")   — Narrative story log rendered as Markdown

Driven by a LangGraph state machine defined in phase1_graph.py.
"""

import re
import sys
import uuid
import random
from dotenv import load_dotenv
from langfuse import observe, propagate_attributes, get_client
from langgraph.types import Command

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
from ironsworn_models import IronswornCharacter, Asset, Condition
from phase1_models import IronswornGameState
from phase1_mechanics import IronswornMechanics
from phase1_rulebook import IronswornRulebook
from phase1_agent import IronswornGMAgent
from phase1_logger import JSONLInteractionLogger
from core_architecture import OutcomeType  # noqa: F401 — used transitively

# Import graph builder and constants
from phase1_graph import (
    build_turn_graph,
    is_game_over,
    process_suffer_chain,
    FORSAKE_VOW_SPIRIT_COST,
)

# Load Env
load_dotenv()

# Unique session ID
SESSION_ID = str(uuid.uuid4())

# ── Shared Console ────────────────────────────────────────────────
console = Console()

# Maximum narrative log entries shown in the right column.
# Bumped from 5 to 8: player input entries now interleave with GM narration,
# so we need more slots to maintain readable conversational flow.
MAX_LOG_ENTRIES = 8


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

    # Progress tracks (nested: {type: {name: track}})
    has_tracks = any(state.progress_tracks.values())
    if has_tracks:
        tbl.add_row(Text("─" * 14, style="dim"), Text("", style="dim"))
        for _type, bucket in state.progress_tracks.items():
            for _name, track in bucket.items():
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


# ── Sentinel Delimiters ────────────────────────────────────────
# Special narrative_log entries (player input, oracle results) are
# tagged with printable sentinel prefixes so build_world_panel can
# render them with distinct visual styling.  We use «» delimiters
# which are safe for terminal rendering (no null bytes).
_SEP = "«»"  # Field separator within tagged entries
PLAYER_INPUT_PREFIX = f"§PLAYER§{_SEP}"
ORACLE_PREFIX = f"§ORACLE§{_SEP}"


def format_player_input(hero_name: str, text: str) -> str:
    """Wrap player input with sentinel prefix for visual rendering."""
    return f"{PLAYER_INPUT_PREFIX}{hero_name}{_SEP}{text}"


def _render_player_entry(raw: str, width: int) -> Text:
    """Render a player input entry as a styled Rich Text block.

    Visual style: a colored left bar with italic action text, visually
    distinct from the GM's prose — like dialogue in a screenplay.

        ┃ KARA ›  "I draw my sword and charge."
    """
    content = raw[len(PLAYER_INPUT_PREFIX) :]
    if _SEP in content:
        hero_name, action = content.split(_SEP, 1)
    else:
        hero_name, action = "You", content

    action = action.strip()

    result = Text()
    result.append("  ┃ ", style="bold bright_cyan")
    result.append(hero_name.upper(), style="bold bright_cyan")
    result.append("  ›  ", style="dim bright_cyan")
    result.append(f'"{action}"', style="italic bright_white")
    return result


# ── Oracle Result Formatting ───────────────────────────────────


def format_oracle_result(
    oracle_type: str, roll_value, result_text: str, extra: str = ""
) -> str:
    """Wrap an oracle result with sentinel prefix for visual rendering.

    oracle_type: "Ask the Oracle", "Pay the Price", "Table: action", etc.
    roll_value:  the die result (d100 value, or table index)
    result_text: the outcome text from the table
    extra:       optional extra info (likelihood, threshold, etc.)
    """
    return f"{ORACLE_PREFIX}{oracle_type}{_SEP}{roll_value}{_SEP}{result_text}{_SEP}{extra}"


def _render_oracle_entry(raw: str, width: int) -> Text:
    """Render an oracle result as a styled Rich Text block.

    Visual style: a mystic-themed block with glowing symbols, making
    oracle rolls feel like consulting an ancient artifact.

        ✦  ─── THE ORACLE SPEAKS ───  ✦
           Ask the Oracle (likely)
           d100: 34  ›  YES
        ✦  ─────────────────────────  ✦
    """
    content = raw[len(ORACLE_PREFIX) :]
    parts = content.split(_SEP)
    oracle_type = parts[0] if len(parts) > 0 else "Oracle"
    roll_value = parts[1] if len(parts) > 1 else "?"
    result_text = parts[2] if len(parts) > 2 else ""
    extra = parts[3] if len(parts) > 3 else ""

    # Determine accent color based on result sentiment
    result_upper = result_text.strip().upper()
    if result_upper in ("YES", "STRONG HIT", "SUCCESS", "CRITICAL SUCCESS"):
        accent = "bold bright_green"
    elif result_upper in ("NO", "MISS", "FAILURE", "CRITICAL FAILURE"):
        accent = "bold bright_red"
    else:
        accent = "bold bright_yellow"

    # Build the decorative block
    bar_width = min(36, width - 4)
    inner_bar = "─" * max(4, (bar_width - 26) // 2)

    result = Text()
    # Top border
    result.append(f"  ✦  {inner_bar} ", style="dim bright_magenta")
    result.append("THE ORACLE SPEAKS", style="bold bright_magenta")
    result.append(f" {inner_bar}  ✦", style="dim bright_magenta")

    # Oracle type + context line
    type_line = f"\n     {oracle_type}"
    if extra:
        type_line += f"  ({extra})"
    result.append(type_line, style="dim white")

    # Roll + result line (the main event)
    result.append("\n     d100: ", style="dim bright_magenta")
    result.append(str(roll_value), style="bold bright_white")
    result.append("  ›  ", style="dim bright_magenta")
    result.append(result_text.strip(), style=accent)

    # Bottom border
    result.append(f"\n  ✦  {'─' * (bar_width - 4)}  ✦", style="dim bright_magenta")

    return result


def build_world_panel(log_entries: list[str], max_height: int = 0) -> Panel:
    """Right column: narrative story log, auto-scrolled to show latest content.

    When *max_height* is provided the function works backwards from the most
    recent entry and only includes as many entries as will fit inside the
    panel, so the newest text is always visible (no bottom-clipping).

    Player input entries (tagged with PLAYER_INPUT_PREFIX) are rendered with
    a distinct visual style — indented, colored, italic — so they stand out
    from the GM's narrative prose.
    """
    from io import StringIO
    from rich.console import Group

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

    def _is_special(entry):
        return entry.startswith(PLAYER_INPUT_PREFIX) or entry.startswith(ORACLE_PREFIX)

    def _render_special(entry, w):
        if entry.startswith(PLAYER_INPUT_PREFIX):
            return _render_player_entry(entry, w)
        if entry.startswith(ORACLE_PREFIX):
            return _render_oracle_entry(entry, w)
        return Markdown(entry)

    for entry in reversed(candidates):
        is_special = _is_special(entry)
        # Measure how many terminal lines this entry would occupy
        buf = Console(file=StringIO(), width=panel_width, highlight=False)
        if is_special:
            buf.print(_render_special(entry, panel_width))
        else:
            buf.print(Markdown(entry))
        entry_lines = buf.file.getvalue().count("\n")
        # +1 for spacing between entries (player/oracle entries are compact)
        needed = entry_lines + (1 if selected else 0)

        if used_lines + needed > inner_height and selected:
            break  # adding this entry would overflow — stop here

        selected.insert(0, entry)
        used_lines += needed

    # Build a mixed renderable: special entries as styled Text, GM as Markdown
    renderables = []
    for i, entry in enumerate(selected):
        if i > 0:
            # Separator between entries: dashed line between GM blocks,
            # a single blank line around player/oracle entries.
            prev_special = _is_special(selected[i - 1])
            curr_special = _is_special(entry)
            if not prev_special and not curr_special:
                renderables.append(Text("  ─ ─ ─\n", style="dim"))
            else:
                renderables.append(Text(" "))

        if _is_special(entry):
            renderables.append(_render_special(entry, panel_width))
        else:
            renderables.append(Markdown(entry))

    content = Group(*renderables)

    return Panel(
        content,
        title="[bold bright_white on black] T H E   W O R L D [/]",
        border_style="bright_white",
        box=box.DOUBLE,
        padding=(1, 2),
    )


def drain_pending_oracle_events(state, narrative_log):
    """Pick up oracle events stashed by the graph engine and inject styled
    entries into the narrative log.  Clears the pending queue after draining.

    Handles two event types:
    - Random oracle event (action + theme world shift)
    - Pay the Price (d100 consequence roll)
    """
    events = getattr(state, "_pending_oracle_events", None)
    if not events:
        return
    for evt in events:
        if evt.get("type") == "pay_the_price":
            narrative_log.append(
                format_oracle_result(
                    "Pay the Price",
                    evt["roll"],
                    evt["result"],
                )
            )
        else:
            # Random oracle event: action + theme
            narrative_log.append(
                format_oracle_result(
                    "Fate Intervenes",
                    "—",
                    evt["event"],
                    extra="The world shifts",
                )
            )
    state._pending_oracle_events = []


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


# ── Traced pipeline step (for Session Zero only) ─────────────────


@observe(name="opening_scene")
def traced_opening_scene(gm, hero_name):
    return gm.deliver_opening_scene(hero_name)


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

    # Build the LangGraph turn graph
    turn_graph = build_turn_graph(gm, state, mechanics, rulebook, hero, logger=logger)
    # Thread counter for unique graph invocations (interrupts need same thread_id)
    thread_counter = 0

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
            turn_graph,
            thread_counter,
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
    hero,
    state,
    rulebook,
    mechanics,
    gm,
    logger,
    narrative_log,
    agent_reasoning,
    turn_graph,
    thread_counter,
):
    """Inner game loop — runs inside the alternate screen buffer."""

    # ── 2. Opening Scene ──────────────────────────────────────────
    with propagate_attributes(session_id=SESSION_ID, user_id=hero.name):
        gm._opening_hero = {
            "name": hero.name,
            "stats": ", ".join(f"{k}: {v}" for k, v in hero.stats.items()),
            "assets": ", ".join(f"{a.name} ({a.category})" for a in hero.assets)
            if hero.assets
            else "",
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
                narrative_log.append(format_player_input(hero.name, user_input))
                parts = user_input.split(maxsplit=2)
                oracle_msg = ""
                if len(parts) >= 2 and parts[1].lower() == "ask":
                    likelihood = parts[2].strip() if len(parts) > 2 else "50/50"
                    oracle_result = mechanics.resolve_oracle_roll(likelihood)
                    answer = oracle_result["answer"].upper()
                    roll_val = oracle_result["roll"]
                    threshold = oracle_result["threshold"]
                    oracle_msg = format_oracle_result(
                        "Ask the Oracle",
                        roll_val,
                        answer,
                        extra=f"{likelihood}, threshold {threshold}",
                    )
                elif len(parts) >= 2 and parts[1].lower() == "ptp":
                    ptp_result = mechanics.resolve_pay_the_price()
                    oracle_msg = format_oracle_result(
                        "Pay the Price",
                        ptp_result["roll"],
                        ptp_result["result"],
                    )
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
                    oracle_msg = format_oracle_result(
                        f"Table: {table_name}",
                        "—",
                        roll,
                    )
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
                narrative_log.append(format_player_input(hero.name, user_input))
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

            # ── Forsake (meta-command) ────────────────────────────
            if user_input.lower().startswith("forsake"):
                narrative_log.append(format_player_input(hero.name, user_input))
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
                    state.remove_track("vow", vow_key)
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
            #  MAIN TURN FLOW (LangGraph)
            # ══════════════════════════════════════════════════════

            # ── Persist player input in the narrative log ────────
            narrative_log.append(format_player_input(hero.name, user_input))

            # Show thinking state
            agent_reasoning = "*The GM is reading your intent...*"
            render_dashboard(state, agent_reasoning, narrative_log)

            # Each graph invocation needs a unique thread_id for checkpointing
            thread_counter += 1
            config = {"configurable": {"thread_id": f"{SESSION_ID}-{thread_counter}"}}
            inputs = {"user_input": user_input}

            # Save snapshot for undo
            last_snapshot = state.create_snapshot()

            # Stream the graph, handling interrupts inline
            _run_graph_turn(
                turn_graph,
                config,
                inputs,
                state,
                gm,
                mechanics,
                rulebook,
                hero,
                logger,
                narrative_log,
                agent_reasoning,
                pushback_count,
            )

            # Update pushback counter based on last turn result
            # (read from the final graph state)
            try:
                final_state = turn_graph.get_state(config)
                turn_type = final_state.values.get("turn_type", "")
                if turn_type == "pushback":
                    pushback_count += 1
                    _handle_pushback(state, pushback_count, narrative_log, mechanics)
                elif turn_type == "narrative":
                    pushback_count = max(0, pushback_count - 1)
                elif turn_type == "move":
                    pushback_count = 0
            except Exception:
                pass

            render_dashboard(state, agent_reasoning, narrative_log)


def _run_graph_turn(
    turn_graph,
    config,
    inputs,
    state,
    gm,
    mechanics,
    rulebook,
    hero,
    logger,
    narrative_log,
    agent_reasoning,
    pushback_count,
):
    """
    Stream one turn through the LangGraph, handling interrupts for
    clarification and proposal confirmation inline.
    """
    current_input = inputs

    while True:
        interrupted = False
        turn_type = None
        proposal_text = ""
        story = ""

        for event in turn_graph.stream(current_input, config, stream_mode="updates"):
            node_name = list(event.keys())[0]
            node_output = event[node_name]

            if node_name == "parse":
                # Drain any oracle events that fired during parse
                drain_pending_oracle_events(state, narrative_log)

                turn_type = node_output.get("turn_type", "")
                move_id = node_output.get("move_id", "")
                confidence = node_output.get("confidence", 1.0)

                if turn_type == "pushback":
                    reply = node_output.get("narrative_reply", "")
                    if reply:
                        narrative_log.append(reply)
                        state.chat_history.append(
                            {"role": "assistant", "content": reply}
                        )
                        state.log_history.append(
                            f"Pushback: {inputs.get('user_input', '')}"
                        )
                    if logger:
                        logger.log_narrative(inputs.get("user_input", ""), reply)
                    agent_reasoning = f"GM PUSHBACK — {move_id}"
                    render_dashboard(state, agent_reasoning, narrative_log)

                elif turn_type == "narrative":
                    reply = node_output.get("narrative_reply", "")
                    if reply:
                        narrative_log.append(reply)
                        state.chat_history.append(
                            {"role": "assistant", "content": reply}
                        )
                        state.log_history.append(
                            f"Narrative: {inputs.get('user_input', '')}"
                        )
                        agent_reasoning = "Narrative response (no move triggered)."
                    else:
                        narrative_log.append("*The GM is silent.*")
                        agent_reasoning = "No response from GM."
                    if logger:
                        logger.log_narrative(inputs.get("user_input", ""), reply)
                    render_dashboard(state, agent_reasoning, narrative_log)

                else:
                    agent_reasoning = (
                        f"Classified: **{move_id}** (confidence: {confidence:.0%})"
                    )
                    render_dashboard(state, agent_reasoning, narrative_log)

            elif node_name == "clarify":
                # Ambiguity — graph will end, we ask user and re-run
                question = node_output.get("clarify_question", "Could you clarify?")
                agent_reasoning = f"AMBIGUITY DETECTED\n\n{question}"
                render_dashboard(state, agent_reasoning, narrative_log)

                try:
                    clarified = Prompt.ask(
                        "[bold bright_white]Clarify your intent[/]",
                        console=console,
                    )
                except (EOFError, KeyboardInterrupt):
                    return

                # Re-run graph with clarified input (new thread)
                config["configurable"]["thread_id"] += "-clarify"
                current_input = {"user_input": clarified}
                interrupted = True
                break

            elif node_name == "propose":
                proposal_text = node_output.get("proposal_text", "")
                pt = node_output.get("turn_type", "")
                if pt == "cancelled":
                    # Special move handled (turn_the_tide, forsake, or user cancelled)
                    agent_reasoning = proposal_text
                    nr = node_output.get("narrative_reply", "")
                    if nr:
                        narrative_log.append(nr)
                    render_dashboard(state, agent_reasoning, narrative_log)
                else:
                    agent_reasoning = proposal_text
                    render_dashboard(state, agent_reasoning, narrative_log)

            elif node_name == "execute":
                # Drain Pay the Price oracle events from execution
                drain_pending_oracle_events(state, narrative_log)

                exec_logs = node_output.get("logs", [])
                proposal_text_updated = node_output.get("proposal_text", proposal_text)
                if proposal_text_updated:
                    proposal_text = proposal_text_updated
                agent_reasoning = (
                    proposal_text if proposal_text else "\n".join(exec_logs)
                )

                story = node_output.get("story", story)
                game_over = node_output.get("game_over", False)

                # Show rolling/resolution state
                agent_reasoning_display = agent_reasoning
                if not node_output.get("primary_resolved"):
                    agent_reasoning_display += "\n\n*Rolling dice...*"
                render_dashboard(state, agent_reasoning_display, narrative_log)

                if game_over:
                    if story:
                        narrative_log.append(story)
                    narrative_log.append(
                        "*Your story ends here. The darkness claims you.*"
                    )
                    agent_reasoning += "\n\n** GAME OVER **"
                    render_dashboard(state, agent_reasoning, narrative_log)
                    get_client().flush()
                    return

            elif node_name == "narrate":
                story = node_output.get("story", story)
                if story:
                    narrative_log.append(story)
                agent_reasoning = proposal_text or agent_reasoning
                render_dashboard(state, agent_reasoning, narrative_log)

        # Check if we hit an interrupt (proposal confirmation or forsake)
        try:
            graph_state = turn_graph.get_state(config)
            if graph_state.next:
                # There's a pending interrupt — handle it
                tasks = graph_state.tasks
                if tasks:
                    interrupt_data = (
                        tasks[0].interrupts[0].value if tasks[0].interrupts else {}
                    )
                    interrupt_type = interrupt_data.get("type", "")

                    if interrupt_type == "confirm_proposal":
                        # Show proposal and ask for confirmation
                        prop_text = interrupt_data.get("proposal_text", "")
                        if prop_text:
                            agent_reasoning = prop_text
                            render_dashboard(state, agent_reasoning, narrative_log)

                        agent_reasoning += "\n\n*Rolling dice...*"
                        render_dashboard(state, agent_reasoning, narrative_log)

                        confirm = Prompt.ask(
                            "[bold bright_white]Proceed? [Y/n][/]",
                            default="y",
                            console=console,
                        )
                        # Resume graph with user's answer
                        current_input = Command(resume=confirm.strip().lower())
                        interrupted = True

                    elif interrupt_type == "forsake_confirm":
                        question = interrupt_data.get("question", "Confirm? [y/N]")
                        confirm = Prompt.ask(
                            f"[bold red]{question}[/]",
                            console=console,
                        )
                        current_input = Command(resume=confirm.strip().lower())
                        interrupted = True

                    else:
                        # Unknown interrupt — resume with default
                        current_input = Command(resume="y")
                        interrupted = True
        except Exception:
            pass

        if not interrupted:
            break


def _handle_pushback(state, pushback_count, narrative_log, mechanics):
    """Apply escalating pushback consequences (meta — no dice)."""
    if pushback_count >= 3:
        state.update_resource("spirit", -2)
        state.update_resource("momentum", -1)
        penalty_msg = (
            "*The weight of your foolishness bears down. "
            "Your spirit falters and your momentum slips.*"
        )
    elif pushback_count >= 2:
        state.update_resource("spirit", -1)
        penalty_msg = (
            "*A hollow feeling gnaws at your resolve. You are losing yourself.*"
        )
    else:
        state.update_resource("spirit", -1)
        penalty_msg = "*The fiction resists. A chill runs through you.*"

    # Direct condition marking at spirit 0
    if state.get_stat("spirit") == 0:
        debils = state.character.debilities
        if Condition.SHAKEN not in debils:
            debils.add(Condition.SHAKEN)
            penalty_msg += "\n*Your hands tremble. You are Shaken.*"
        elif Condition.CORRUPTED not in debils:
            debils.add(Condition.CORRUPTED)
            penalty_msg += "\n*Something twists inside you. You are Corrupted.*"
        else:
            desolation_msgs = process_suffer_chain("face_desolation", state, mechanics)
            if desolation_msgs:
                penalty_msg += "\n*The abyss stares back. You face desolation.*"
            if is_game_over(desolation_msgs):
                narrative_log.append(penalty_msg)
                narrative_log.append("*Your story ends here. The darkness claims you.*")
                return

    if pushback_count >= 1:
        narrative_log.append(penalty_msg)


if __name__ == "__main__":
    run_game()
