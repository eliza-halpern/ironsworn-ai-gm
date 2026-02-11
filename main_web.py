"""
main_web.py — Streamlit Web UI for the Ironsworn RPG Engine.

Two-column layout:
  Left  ("THE PSYCHE")  — Character Sheet + Agent reasoning / internal logic
  Right ("THE WORLD")   — Scrolling narrative log with chat-style messages

Driven by the LangGraph state machine defined in phase1_graph.py.
Run with:  streamlit run main_web.py
"""

import random
import uuid

import streamlit as st
from dotenv import load_dotenv
from langgraph.types import Command

# Import Phase 1 Modules
from ironsworn_models import IronswornCharacter, Asset, Condition
from phase1_models import IronswornGameState
from phase1_mechanics import IronswornMechanics
from phase1_rulebook import IronswornRulebook
from phase1_agent import IronswornGMAgent
from phase1_logger import JSONLInteractionLogger

# Import graph builder and constants
from phase1_graph import (
    build_turn_graph,
    is_game_over,
    process_suffer_chain,
    FORSAKE_VOW_SPIRIT_COST,
)

load_dotenv()

# ══════════════════════════════════════════════════════════════════
#  PAGE CONFIG
# ══════════════════════════════════════════════════════════════════

st.set_page_config(
    page_title="Ironsworn — The Psyche & The World",
    page_icon="⚔️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Custom CSS ────────────────────────────────────────────────────
st.markdown(
    """
<style>
/* Dark atmospheric theme overrides */
[data-testid="stAppViewContainer"] {
    background-color: #0e0e0e;
}
[data-testid="stHeader"] {
    background-color: #0e0e0e;
}

/* Psyche column styling */
.psyche-header {
    text-align: center;
    color: #6ec6ff;
    font-size: 1.1rem;
    letter-spacing: 0.3em;
    border: 2px solid #2a6496;
    padding: 8px 0;
    margin-bottom: 16px;
    font-family: monospace;
}

/* World column header */
.world-header {
    text-align: center;
    color: #e0e0e0;
    font-size: 1.1rem;
    letter-spacing: 0.3em;
    border: 2px solid #555;
    padding: 8px 0;
    margin-bottom: 16px;
    font-family: monospace;
}

/* Stat table styling */
.stat-label {
    font-weight: bold;
    font-family: monospace;
}
.stat-value {
    font-family: monospace;
    text-align: right;
}

/* Oracle block */
.oracle-block {
    border-left: 3px solid #b388ff;
    padding: 8px 12px;
    margin: 8px 0;
    background: rgba(179, 136, 255, 0.05);
    font-family: monospace;
}

/* Reasoning box */
.reasoning-box {
    border-left: 3px solid #4fc3f7;
    padding: 8px 12px;
    background: rgba(79, 195, 247, 0.05);
    color: #81d4fa;
    font-family: monospace;
    font-size: 0.85rem;
    white-space: pre-wrap;
}

/* Compact metrics */
div[data-testid="stMetricValue"] {
    font-size: 1.3rem;
}
</style>
""",
    unsafe_allow_html=True,
)


# ══════════════════════════════════════════════════════════════════
#  SESSION STATE INITIALIZATION
# ══════════════════════════════════════════════════════════════════


def init_session():
    """One-time initialization of all game objects in session state."""
    if "initialized" in st.session_state:
        return

    session_id = str(uuid.uuid4())
    st.session_state.session_id = session_id

    # Character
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
    logger = JSONLInteractionLogger(filepath="game_log.jsonl", session_id=session_id)

    turn_graph = build_turn_graph(gm, state, mechanics, rulebook, hero, logger=logger)

    st.session_state.hero = hero
    st.session_state.state = state
    st.session_state.rulebook = rulebook
    st.session_state.mechanics = mechanics
    st.session_state.gm = gm
    st.session_state.logger = logger
    st.session_state.turn_graph = turn_graph

    # Display state
    st.session_state.narrative_log = []  # list of dicts: {role, content, type}
    st.session_state.agent_reasoning = ""
    st.session_state.thread_counter = 0
    st.session_state.pushback_count = 0
    st.session_state.last_snapshot = None

    # Interrupt handling
    st.session_state.pending_interrupt = None  # dict or None
    st.session_state.interrupt_config = None

    # Opening scene flag
    st.session_state.opening_generated = False

    st.session_state.initialized = True


# ══════════════════════════════════════════════════════════════════
#  NARRATIVE LOG HELPERS
# ══════════════════════════════════════════════════════════════════

# Narrative log entries are dicts:
#   {"role": "user"|"assistant"|"oracle"|"system", "content": str, "subtype": str}
# subtype can be: "narrative", "pushback", "pay_the_price", "oracle_event",
#                 "move_result", "game_over", etc.


def add_narrative(content, role="assistant", subtype="narrative"):
    """Append a narrative entry to the log."""
    st.session_state.narrative_log.append(
        {"role": role, "content": content, "subtype": subtype}
    )


def drain_pending_oracle_events():
    """Pick up oracle events stashed by the graph engine and add them to the log."""
    state = st.session_state.state
    events = getattr(state, "_pending_oracle_events", None)
    if not events:
        return
    for evt in events:
        if evt.get("type") == "pay_the_price":
            add_narrative(
                f"**Pay the Price** (d100: {evt['roll']}): {evt['result']}",
                role="oracle",
                subtype="pay_the_price",
            )
        else:
            event_text = evt.get("event", "The world shifts")
            add_narrative(
                f"**Fate Intervenes** — *{event_text}*",
                role="oracle",
                subtype="oracle_event",
            )
    state._pending_oracle_events = []


# ══════════════════════════════════════════════════════════════════
#  OPENING SCENE
# ══════════════════════════════════════════════════════════════════


def generate_opening():
    """Generate the opening scene (called once)."""
    if st.session_state.opening_generated:
        return

    gm = st.session_state.gm
    hero = st.session_state.hero
    state = st.session_state.state
    rulebook = st.session_state.rulebook

    gm._opening_hero = {
        "name": hero.name,
        "stats": ", ".join(f"{k}: {v}" for k, v in hero.stats.items()),
        "assets": (
            ", ".join(f"{a.name} ({a.category})" for a in hero.assets)
            if hero.assets
            else ""
        ),
    }

    with st.spinner("The GM is setting the scene..."):
        opening = gm.generate_opening_scene(rulebook)
        if not opening:
            opening = gm.deliver_opening_scene(hero.name)

    if opening:
        state.log_history.append(f"Opening Scene: {opening}")
        state.chat_history.append({"role": "assistant", "content": opening})
        add_narrative(opening, role="assistant", subtype="opening")
        add_narrative(
            "*A Vow is required to begin your journey.*",
            role="system",
            subtype="system",
        )
    else:
        add_narrative(
            "*The world awaits. Speak to begin.*", role="system", subtype="system"
        )

    st.session_state.opening_generated = True


# ══════════════════════════════════════════════════════════════════
#  GRAPH EXECUTION
# ══════════════════════════════════════════════════════════════════


def run_graph_turn(user_input):
    """Execute one turn through the LangGraph, handling interrupts."""
    turn_graph = st.session_state.turn_graph
    state = st.session_state.state
    gm = st.session_state.gm
    mechanics = st.session_state.mechanics
    hero = st.session_state.hero

    # Save snapshot for potential undo
    st.session_state.last_snapshot = state.create_snapshot()

    # Unique thread per turn
    st.session_state.thread_counter += 1
    config = {
        "configurable": {
            "thread_id": f"{st.session_state.session_id}-{st.session_state.thread_counter}"
        }
    }
    st.session_state.interrupt_config = config

    inputs = {"user_input": user_input}
    _stream_graph(turn_graph, config, inputs)


def resume_graph(answer):
    """Resume the graph after an interrupt with the user's answer."""
    turn_graph = st.session_state.turn_graph
    config = st.session_state.interrupt_config

    st.session_state.pending_interrupt = None
    current_input = Command(resume=answer)
    _stream_graph(turn_graph, config, current_input)


def _stream_graph(turn_graph, config, current_input):
    """Stream graph events and collect results. May set pending_interrupt."""
    state = st.session_state.state
    proposal_text = ""
    story = ""

    while True:
        interrupted = False

        for event in turn_graph.stream(current_input, config, stream_mode="updates"):
            node_name = list(event.keys())[0]
            node_output = event[node_name]

            if node_name == "parse":
                drain_pending_oracle_events()

                turn_type = node_output.get("turn_type", "")
                move_id = node_output.get("move_id", "")
                confidence = node_output.get("confidence", 1.0)

                if turn_type == "pushback":
                    reply = node_output.get("narrative_reply", "")
                    if reply:
                        add_narrative(reply, role="assistant", subtype="pushback")
                        state.chat_history.append(
                            {"role": "assistant", "content": reply}
                        )
                    st.session_state.agent_reasoning = f"GM PUSHBACK — {move_id}"

                elif turn_type == "narrative":
                    reply = node_output.get("narrative_reply", "")
                    if reply:
                        add_narrative(reply, role="assistant", subtype="narrative")
                        state.chat_history.append(
                            {"role": "assistant", "content": reply}
                        )
                        st.session_state.agent_reasoning = (
                            "Narrative response (no move triggered)."
                        )
                    else:
                        add_narrative(
                            "*The GM is silent.*", role="system", subtype="system"
                        )
                        st.session_state.agent_reasoning = "No response from GM."

                else:
                    st.session_state.agent_reasoning = (
                        f"Classified: **{move_id}** (confidence: {confidence:.0%})"
                    )

            elif node_name == "clarify":
                question = node_output.get(
                    "clarify_question", "Could you clarify?"
                )
                st.session_state.agent_reasoning = (
                    f"AMBIGUITY DETECTED\n\n{question}"
                )
                # For simplicity, auto-resolve clarifications by re-running
                # with original input + hint. In a more advanced version,
                # you could set a pending_interrupt for user input.
                config["configurable"]["thread_id"] += "-clarify"
                original = (
                    current_input.get("user_input", "")
                    if isinstance(current_input, dict)
                    else ""
                )
                current_input = {"user_input": original}
                interrupted = True
                break

            elif node_name == "propose":
                proposal_text = node_output.get("proposal_text", "")
                pt = node_output.get("turn_type", "")
                if pt == "cancelled":
                    st.session_state.agent_reasoning = proposal_text
                    nr = node_output.get("narrative_reply", "")
                    if nr:
                        add_narrative(nr, role="assistant", subtype="narrative")
                else:
                    st.session_state.agent_reasoning = proposal_text

            elif node_name == "execute":
                drain_pending_oracle_events()

                exec_logs = node_output.get("logs", [])
                proposal_text_updated = node_output.get(
                    "proposal_text", proposal_text
                )
                if proposal_text_updated:
                    proposal_text = proposal_text_updated
                st.session_state.agent_reasoning = (
                    proposal_text if proposal_text else "\n".join(exec_logs)
                )

                story = node_output.get("story", story)
                game_over = node_output.get("game_over", False)

                if game_over:
                    if story:
                        add_narrative(story, role="assistant", subtype="narrative")
                    add_narrative(
                        "*Your story ends here. The darkness claims you.*",
                        role="system",
                        subtype="game_over",
                    )
                    st.session_state.agent_reasoning += "\n\n**GAME OVER**"
                    return

            elif node_name == "narrate":
                story = node_output.get("story", story)
                if story:
                    add_narrative(story, role="assistant", subtype="narrative")
                st.session_state.agent_reasoning = (
                    proposal_text or st.session_state.agent_reasoning
                )

            elif node_name == "gm_move":
                story = node_output.get("story", story)
                if story:
                    add_narrative(story, role="assistant", subtype="narrative")

            elif node_name == "game_over":
                add_narrative(
                    "*Your journey ends here.*",
                    role="system",
                    subtype="game_over",
                )
                st.session_state.agent_reasoning = "**GAME OVER**"
                return

        # Check for pending interrupts
        if not interrupted:
            try:
                graph_state = turn_graph.get_state(config)
                if graph_state.next:
                    tasks = graph_state.tasks
                    if tasks and tasks[0].interrupts:
                        interrupt_data = tasks[0].interrupts[0].value
                        interrupt_type = interrupt_data.get("type", "")

                        if interrupt_type == "confirm_proposal":
                            prop_text = interrupt_data.get("proposal_text", "")
                            if prop_text:
                                st.session_state.agent_reasoning = prop_text
                            st.session_state.pending_interrupt = {
                                "type": "confirm_proposal",
                                "proposal_text": prop_text,
                                "move_id": interrupt_data.get("move_id", ""),
                            }
                            return  # Let the UI render buttons

                        elif interrupt_type == "forsake_confirm":
                            question = interrupt_data.get(
                                "question", "Confirm? [y/N]"
                            )
                            st.session_state.pending_interrupt = {
                                "type": "forsake_confirm",
                                "question": question,
                            }
                            return  # Let the UI render buttons

                        else:
                            # Unknown interrupt — auto-confirm
                            current_input = Command(resume="y")
                            interrupted = True
            except Exception:
                pass

        if not interrupted:
            break

    # Update pushback counter
    try:
        final_state = turn_graph.get_state(config)
        turn_type = final_state.values.get("turn_type", "")
        if turn_type == "pushback":
            st.session_state.pushback_count += 1
            _handle_pushback()
        elif turn_type == "narrative":
            st.session_state.pushback_count = max(
                0, st.session_state.pushback_count - 1
            )
        elif turn_type == "move":
            st.session_state.pushback_count = 0
    except Exception:
        pass


def _handle_pushback():
    """Apply escalating pushback consequences."""
    state = st.session_state.state
    mechanics = st.session_state.mechanics
    count = st.session_state.pushback_count

    if count >= 3:
        state.update_resource("spirit", -2)
        state.update_resource("momentum", -1)
        penalty_msg = (
            "*The weight of your foolishness bears down. "
            "Your spirit falters and your momentum slips.*"
        )
    elif count >= 2:
        state.update_resource("spirit", -1)
        penalty_msg = (
            "*A hollow feeling gnaws at your resolve. You are losing yourself.*"
        )
    else:
        state.update_resource("spirit", -1)
        penalty_msg = "*The fiction resists. A chill runs through you.*"

    if state.get_stat("spirit") == 0:
        debils = state.character.debilities
        if Condition.SHAKEN not in debils:
            debils.add(Condition.SHAKEN)
            penalty_msg += "\n*Your hands tremble. You are Shaken.*"
        elif Condition.CORRUPTED not in debils:
            debils.add(Condition.CORRUPTED)
            penalty_msg += "\n*Something twists inside you. You are Corrupted.*"
        else:
            desolation_msgs = process_suffer_chain(
                "face_desolation", state, mechanics
            )
            if desolation_msgs:
                penalty_msg += (
                    "\n*The abyss stares back. You face desolation.*"
                )
            if is_game_over(desolation_msgs):
                add_narrative(penalty_msg, role="system", subtype="system")
                add_narrative(
                    "*Your story ends here. The darkness claims you.*",
                    role="system",
                    subtype="game_over",
                )
                return

    if count >= 1:
        add_narrative(penalty_msg, role="system", subtype="system")


# ══════════════════════════════════════════════════════════════════
#  META-COMMANDS (oracle, undo, etc.)
# ══════════════════════════════════════════════════════════════════


def handle_meta_command(user_input):
    """Handle meta-commands that don't go through the graph. Returns True if handled."""
    cmd = user_input.strip().lower()
    state = st.session_state.state
    hero = st.session_state.hero
    mechanics = st.session_state.mechanics
    rulebook = st.session_state.rulebook

    if cmd in ("help", "?"):
        st.session_state.agent_reasoning = (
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
        return True

    if cmd == "undo":
        if st.session_state.last_snapshot:
            state.load_snapshot(st.session_state.last_snapshot)
            st.session_state.last_snapshot = None
            st.session_state.agent_reasoning = "State restored to before last roll."
            if st.session_state.narrative_log:
                st.session_state.narrative_log.pop()
        else:
            st.session_state.agent_reasoning = "Nothing to undo."
        return True

    if cmd in ("status", "tracks"):
        st.session_state.agent_reasoning = "Displaying full character status."
        return True

    if cmd.startswith("oracle"):
        add_narrative(user_input, role="user", subtype="command")
        parts = user_input.split(maxsplit=2)

        if len(parts) >= 2 and parts[1].lower() == "ask":
            likelihood = parts[2].strip() if len(parts) > 2 else "50/50"
            oracle_result = mechanics.resolve_oracle_roll(likelihood)
            answer = oracle_result["answer"].upper()
            roll_val = oracle_result["roll"]
            threshold = oracle_result["threshold"]
            add_narrative(
                f"**Ask the Oracle** ({likelihood}, threshold {threshold})\n\n"
                f"d100: **{roll_val}** → **{answer}**",
                role="oracle",
                subtype="oracle_ask",
            )
        elif len(parts) >= 2 and parts[1].lower() == "ptp":
            ptp_result = mechanics.resolve_pay_the_price()
            add_narrative(
                f"**Pay the Price** (d100: {ptp_result['roll']}): {ptp_result['result']}",
                role="oracle",
                subtype="pay_the_price",
            )
        elif len(parts) < 2:
            tables = (
                sorted(rulebook.oracles_index.keys())
                if rulebook.oracles_index
                else []
            )
            msg = (
                "**Oracle Tables:** " + ", ".join(tables)
                if tables
                else "No oracle tables loaded."
            )
            add_narrative(msg, role="oracle", subtype="oracle_list")
        else:
            table_name = parts[1].strip()
            table = rulebook.get_oracle_table(table_name)
            roll = random.choice(table)
            add_narrative(
                f"**Table: {table_name}** → *{roll}*",
                role="oracle",
                subtype="oracle_roll",
            )

        st.session_state.agent_reasoning = "Oracle consulted."
        return True

    if cmd.startswith("rules"):
        parts = user_input.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            st.session_state.agent_reasoning = "Usage: rules <keyword>"
        else:
            query = parts[1].strip()
            matches = rulebook.search_rules(query)
            if not matches:
                st.session_state.agent_reasoning = f"No moves matching '{query}'."
            else:
                lines = []
                for m in matches:
                    text = rulebook.get_move_text(m)
                    lines.append(f"**{m}**: {text[:100]}...")
                st.session_state.agent_reasoning = "Rules found:\n" + "\n".join(
                    lines
                )
        return True

    if cmd.startswith("advance"):
        xp_avail = state.character.xp_earned - state.character.xp_spent
        st.session_state.agent_reasoning = (
            f"XP available: {xp_avail}\n"
            f"- 3 XP to add a new asset\n"
            f"- 2 XP to upgrade an existing asset\n"
            "Use 'advance new <name>' or 'advance upgrade'."
        )
        parts = user_input.split(maxsplit=2)
        if len(parts) >= 2 and parts[1].lower() == "new":
            if xp_avail < 3:
                st.session_state.agent_reasoning += "\nNot enough XP (need 3)."
            else:
                asset_name = parts[2].strip() if len(parts) > 2 else "New Asset"
                new_asset = Asset(
                    name=asset_name,
                    category="Acquired",
                    abilities=["(Describe ability)"],
                )
                state.character.assets.append(new_asset)
                state.character.xp_spent += 3
                st.session_state.agent_reasoning += (
                    f"\nAdded asset: {asset_name} (spent 3 XP)"
                )
        elif len(parts) >= 2 and parts[1].lower() == "upgrade":
            if xp_avail < 2:
                st.session_state.agent_reasoning += "\nNot enough XP (need 2)."
            else:
                state.character.xp_spent += 2
                st.session_state.agent_reasoning += "\nUpgraded asset (spent 2 XP)"
        return True

    if cmd.startswith("milestone"):
        add_narrative(user_input, role="user", subtype="command")
        vow_tracks = state.find_tracks_by_type("vow")
        if not vow_tracks:
            st.session_state.agent_reasoning = "No active vows to mark progress on."
        else:
            vow_items = list(vow_tracks.items())
            # Auto-pick the first vow for simplicity; could add a selectbox
            vow_key, vow = vow_items[0]
            ticks_added = vow.mark_progress()
            boxes_added = ticks_added // 4
            st.session_state.agent_reasoning = (
                f"Reach a Milestone! Marked {boxes_added} progress on "
                f"{vow.name}: {vow.progress_display}"
            )
            if vow.progress_score >= 8:
                st.session_state.agent_reasoning += (
                    f"\nVow progress high ({vow.progress_score}/10) — Fulfill Your Vow!"
                )
        return True

    if cmd.startswith("forsake"):
        add_narrative(user_input, role="user", subtype="command")
        vow_tracks = state.find_tracks_by_type("vow")
        if not vow_tracks:
            st.session_state.agent_reasoning = "No active vows to forsake."
            return True
        vow_items = list(vow_tracks.items())
        vow_key, vow = vow_items[0]
        spirit_cost = FORSAKE_VOW_SPIRIT_COST.get(vow.rank, 2)
        # Set up a forsake interrupt for the user to confirm
        st.session_state.pending_interrupt = {
            "type": "forsake_meta",
            "vow_key": vow_key,
            "vow_name": vow.name,
            "spirit_cost": spirit_cost,
        }
        st.session_state.agent_reasoning = (
            f"Forsaking **{vow.name}** costs **-{spirit_cost}** spirit.\n"
            f"Confirm below."
        )
        return True

    return False


def execute_forsake_meta(vow_key, spirit_cost):
    """Execute a forsake from the meta-command (not graph interrupt)."""
    state = st.session_state.state
    mechanics = st.session_state.mechanics

    vow = state.progress_tracks.get("vow", {}).get(vow_key)
    if not vow:
        st.session_state.agent_reasoning = "Vow not found."
        return

    state.remove_track("vow", vow_key)
    spirit_before = state.get_stat("spirit")
    new_spirit = state.update_resource("spirit", -spirit_cost)
    suffer_lines = []
    spirit_after = state.get_stat("spirit")
    if spirit_after < spirit_before:
        suffer_lines = process_suffer_chain("endure_stress", state, mechanics)
    condition_msgs = state.check_and_apply_conditions()
    st.session_state.agent_reasoning = (
        f"Vow forsaken: {vow.name}\n"
        f"Spirit -{spirit_cost} → {new_spirit}\n"
        + "\n".join(suffer_lines + condition_msgs)
    )
    add_narrative(
        f"*You forsake your vow: {vow.name}. The weight of broken oaths settles on your shoulders.*",
        role="assistant",
        subtype="narrative",
    )


# ══════════════════════════════════════════════════════════════════
#  RENDERING — LEFT COLUMN (THE PSYCHE)
# ══════════════════════════════════════════════════════════════════


def render_psyche():
    """Render the character sheet and agent reasoning in the left column."""
    state = st.session_state.state

    st.markdown(
        '<div class="psyche-header">T H E &nbsp; P S Y C H E</div>',
        unsafe_allow_html=True,
    )

    # ── Agent Reasoning ──────────────────────────────────
    reasoning = st.session_state.agent_reasoning
    if reasoning:
        st.markdown("##### Internal Logic")
        st.markdown(
            f'<div class="reasoning-box">{reasoning}</div>',
            unsafe_allow_html=True,
        )
        st.markdown("---")

    # ── Character Sheet ──────────────────────────────────
    st.markdown("##### Character Sheet")

    # Core stats in colored metrics
    stat_cols = st.columns(5)
    stat_config = [
        ("EDGE", "edge", "🟢"),
        ("HEART", "heart", "🩷"),
        ("IRON", "iron", "🔴"),
        ("SHADOW", "shadow", "🔵"),
        ("WITS", "wits", "🟡"),
    ]
    for col, (label, key, icon) in zip(stat_cols, stat_config):
        val = state.character.stats.get(key, 0)
        col.metric(f"{icon} {label}", val)

    st.markdown("")

    # Resource tracks
    r1, r2 = st.columns(2)
    hp = state.get_stat("health")
    sp = state.get_stat("spirit")
    su = state.get_stat("supply")
    mom = state.get_stat("momentum")
    mom_max = state.effective_momentum_max

    r1.metric("❤️ Health", f"{hp}/5")
    r2.metric("💜 Spirit", f"{sp}/5")
    r1.metric("📦 Supply", f"{su}/5")
    r2.metric("⚡ Momentum", f"{mom}/{mom_max}")

    # Bonds & XP
    bx1, bx2 = st.columns(2)
    bx1.metric("🤝 Bonds", f"{state.character.bonds // 4}/10")
    bx2.metric(
        "✨ XP",
        f"{state.character.xp_earned}e / {state.character.xp_spent}s",
    )

    # Conditions
    if state.character.debilities:
        conds = ", ".join(c.value for c in state.character.debilities)
        st.error(f"**Conditions:** {conds}")

    # Progress tracks
    has_tracks = any(state.progress_tracks.values())
    if has_tracks:
        st.markdown("---")
        st.markdown("##### Progress Tracks")
        for _type, bucket in state.progress_tracks.items():
            for _name, track in bucket.items():
                pct = track.progress_score / 10.0
                st.markdown(
                    f"**{track.name}** ({track.rank.value}) — {track.progress_score}/10"
                )
                st.progress(pct)

    # Assets
    if state.character.assets:
        st.markdown("---")
        st.markdown("##### Assets")
        for asset in state.character.assets:
            with st.expander(f"{asset.name} ({asset.category})"):
                for ability in asset.abilities:
                    st.markdown(f"- {ability}")
                if asset.move_bonuses:
                    bonuses = ", ".join(
                        f"{k}: +{v}" for k, v in asset.move_bonuses.items()
                    )
                    st.caption(f"Bonuses: {bonuses}")


# ══════════════════════════════════════════════════════════════════
#  RENDERING — RIGHT COLUMN (THE WORLD)
# ══════════════════════════════════════════════════════════════════


def render_world():
    """Render the narrative log in the right column using chat messages."""
    st.markdown(
        '<div class="world-header">T H E &nbsp; W O R L D</div>',
        unsafe_allow_html=True,
    )

    # Scrolling narrative log
    narrative_container = st.container(height=600)

    with narrative_container:
        for entry in st.session_state.narrative_log:
            role = entry["role"]
            content = entry["content"]
            subtype = entry.get("subtype", "")

            if role == "user":
                with st.chat_message("user", avatar="⚔️"):
                    st.markdown(content)

            elif role == "oracle":
                # Styled oracle blocks
                if subtype == "pay_the_price":
                    st.error(f"🎲 {content}")
                elif subtype == "oracle_event":
                    st.warning(f"🔮 {content}")
                else:
                    st.info(f"🔮 {content}")

            elif role == "system":
                if subtype == "game_over":
                    st.error(f"💀 {content}")
                else:
                    st.info(content)

            else:
                # Assistant / GM messages
                with st.chat_message("assistant", avatar="📜"):
                    if subtype == "pushback":
                        st.warning(content)
                    else:
                        st.markdown(content)


# ══════════════════════════════════════════════════════════════════
#  RENDERING — INTERRUPT UI
# ══════════════════════════════════════════════════════════════════


def render_interrupt_ui():
    """Render buttons/inputs for pending interrupts. Returns True if interrupt is active."""
    interrupt = st.session_state.pending_interrupt
    if not interrupt:
        return False

    itype = interrupt["type"]

    if itype == "confirm_proposal":
        st.markdown("---")
        proposal_text = interrupt.get("proposal_text", "")
        move_id = interrupt.get("move_id", "unknown")
        if proposal_text:
            st.info(f"**Proposed Move: {move_id}**\n\n{proposal_text}")

        col1, col2 = st.columns(2)
        if col1.button("⚔️ Confirm Action", type="primary", use_container_width=True):
            resume_graph("y")
            st.rerun()
        if col2.button("❌ Cancel", use_container_width=True):
            resume_graph("n")
            st.rerun()
        return True

    elif itype == "forsake_confirm":
        st.markdown("---")
        question = interrupt.get("question", "Confirm?")
        st.warning(f"⚠️ {question}")

        col1, col2 = st.columns(2)
        if col1.button("Yes, forsake it", type="primary", use_container_width=True):
            resume_graph("y")
            st.rerun()
        if col2.button("No, keep the vow", use_container_width=True):
            resume_graph("n")
            st.rerun()
        return True

    elif itype == "forsake_meta":
        st.markdown("---")
        vow_name = interrupt.get("vow_name", "")
        spirit_cost = interrupt.get("spirit_cost", 0)
        st.warning(
            f"⚠️ Forsaking **{vow_name}** will cost **-{spirit_cost}** spirit. Are you sure?"
        )

        col1, col2 = st.columns(2)
        if col1.button("Yes, forsake it", type="primary", use_container_width=True):
            execute_forsake_meta(interrupt["vow_key"], spirit_cost)
            st.session_state.pending_interrupt = None
            st.rerun()
        if col2.button("No, keep the vow", use_container_width=True):
            st.session_state.pending_interrupt = None
            st.session_state.agent_reasoning = "Cancelled."
            st.rerun()
        return True

    return False


# ══════════════════════════════════════════════════════════════════
#  MAIN APP
# ══════════════════════════════════════════════════════════════════


def main():
    init_session()
    generate_opening()

    # ── Two-column layout ─────────────────────────────────
    left_col, right_col = st.columns([1, 3], gap="large")

    with left_col:
        render_psyche()

    with right_col:
        render_world()

        # Interrupt UI (buttons for confirm/cancel)
        has_interrupt = render_interrupt_ui()

    # ── Chat input (only when no interrupt is pending) ────
    if not has_interrupt:
        if prompt := st.chat_input(
            f"[{st.session_state.hero.name}] What do you do?",
        ):
            if prompt.lower() in ("quit", "exit"):
                st.info("Session ended. Refresh to start a new game.")
                st.stop()

            # Check meta-commands first
            if not handle_meta_command(prompt):
                # Add player input to narrative log
                add_narrative(prompt, role="user", subtype="player_action")

                # Run through the graph
                with st.spinner("The GM is reading your intent..."):
                    run_graph_turn(prompt)

            st.rerun()


if __name__ == "__main__":
    main()
