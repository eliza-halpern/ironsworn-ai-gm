"""
main_web.py — Streamlit Web UI for the Ironsworn RPG Engine.

Two-column layout:
  Left  ("THE PSYCHE")  — Character Sheet + Agent reasoning / internal logic
  Right ("THE WORLD")   — Scrolling narrative log with chat-style messages

Driven by the LangGraph state machine defined in phase1_graph.py.
Run with:  streamlit run main_web.py
"""

import base64
import json
import random
import uuid
from datetime import datetime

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

# ── Custom CSS (dynamic based on text size setting) ───────────────

TEXT_SIZE_MAP = {
    "Small": "0.85rem",
    "Medium": "1rem",
    "Large": "1.15rem",
    "Extra Large": "1.35rem",
}


def inject_css(narrative_font_size: str = "1rem"):
    """Inject theme CSS with configurable narrative text size."""
    st.markdown(
        f"""
<style>
/* Dark atmospheric theme overrides */
[data-testid="stAppViewContainer"] {{
    background-color: #0e0e0e;
}}
[data-testid="stHeader"] {{
    background: transparent !important;
    height: 3rem !important;
    min-height: 3rem !important;
    pointer-events: none !important;
}}
/* Make the sidebar toggle button itself still clickable */
[data-testid="stHeader"] * {{
    pointer-events: auto !important;
}}

/* Strip all default top/bottom padding from Streamlit layout */
[data-testid="stAppViewContainer"] > div:first-child {{
    padding-top: 0.25rem !important;
}}
[data-testid="stMainBlockContainer"] {{
    padding-top: 0.5rem !important;
    padding-bottom: 0 !important;
}}
.block-container {{
    padding-top: 0.5rem !important;
    padding-bottom: 0 !important;
}}

/* Tighten gap between panels and chat input */
[data-testid="stChatInput"] {{
    padding-top: 0.25rem !important;
}}

/* Narrative text size (adjustable) */
[data-testid="stChatMessage"] p,
[data-testid="stChatMessage"] li {{
    font-size: {narrative_font_size} !important;
}}

/* Compact metrics */
div[data-testid="stMetricValue"] {{
    font-size: 1.3rem;
}}

/* Right world panel scrollbar styling */
[data-testid="stColumn"]:nth-child(2) [data-testid="stVerticalBlockBorderWrapper"] {{
    scrollbar-width: thin;
    scrollbar-color: #555 #0e0e0e;
}}
[data-testid="stColumn"]:nth-child(2) [data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar {{
    width: 6px;
}}
[data-testid="stColumn"]:nth-child(2) [data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar-track {{
    background: #0e0e0e;
}}
[data-testid="stColumn"]:nth-child(2) [data-testid="stVerticalBlockBorderWrapper"]::-webkit-scrollbar-thumb {{
    background-color: #555;
    border-radius: 3px;
}}

/* Roll result badge */
.roll-badge {{
    display: inline-block;
    padding: 2px 10px;
    border-radius: 4px;
    font-family: monospace;
    font-size: 0.8rem;
    font-weight: bold;
    margin: 4px 0;
}}
.roll-strong-hit {{
    background: rgba(76, 175, 80, 0.2);
    border: 1px solid #4caf50;
    color: #81c784;
}}
.roll-weak-hit {{
    background: rgba(255, 193, 7, 0.15);
    border: 1px solid #ffc107;
    color: #ffd54f;
}}
.roll-miss {{
    background: rgba(244, 67, 54, 0.15);
    border: 1px solid #f44336;
    color: #ef9a9a;
}}
.roll-match {{
    border-width: 2px;
    text-shadow: 0 0 6px currentColor;
}}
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
#  SAVE / LOAD GAME STATE
# ══════════════════════════════════════════════════════════════════


def _json_safe(obj):
    """Recursively convert sets and other non-serializable types for JSON."""
    if isinstance(obj, set):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    if hasattr(obj, "value"):  # Enum-like (Condition, Rank, etc.)
        return obj.value
    return obj


def create_save_data() -> dict:
    """Serialize the full game state to a JSON-compatible dict."""
    state = st.session_state.state
    snapshot = state.create_snapshot()
    return _json_safe({
        "save_version": 1,
        "timestamp": snapshot.timestamp,
        "session_id": st.session_state.session_id,
        "character_data": snapshot.character_data,
        "log_history": snapshot.log_history,
        "chat_history": snapshot.chat_history,
        "extra_data": snapshot.extra_data,
        "narrative_log": st.session_state.narrative_log,
        "thread_counter": st.session_state.thread_counter,
        "pushback_count": st.session_state.pushback_count,
        "opening_generated": st.session_state.opening_generated,
        "agent_reasoning": st.session_state.agent_reasoning,
    })


def load_save_data(save_data: dict):
    """Restore full game state from a save dict. Rebuilds all session objects."""
    # Clear existing state
    for key in list(st.session_state.keys()):
        del st.session_state[key]

    session_id = save_data.get("session_id", str(uuid.uuid4()))
    st.session_state.session_id = session_id

    # Rebuild character from save data
    char_data = save_data["character_data"]

    # Reconstruct assets
    assets = []
    for a in char_data.get("assets", []):
        assets.append(
            Asset(
                name=a["name"],
                category=a.get("category", ""),
                abilities=a.get("abilities", []),
                health=a.get("health"),
                move_bonuses=a.get("move_bonuses", {}),
            )
        )

    # Reconstruct debilities
    debilities = set()
    for d in char_data.get("debilities", []):
        try:
            debilities.add(Condition(d))
        except (ValueError, KeyError):
            pass

    hero = IronswornCharacter(
        name=char_data.get("name", "Hero"),
        stats=char_data.get("stats", {"edge": 1, "heart": 1, "iron": 1, "shadow": 1, "wits": 1}),
        assets=assets,
    )
    # Restore resource tracks
    if "health" in char_data:
        h = char_data["health"]
        hero.health.current = h if isinstance(h, int) else h.get("current", 5)
    if "spirit" in char_data:
        s = char_data["spirit"]
        hero.spirit.current = s if isinstance(s, int) else s.get("current", 5)
    if "supply" in char_data:
        su = char_data["supply"]
        hero.supply.current = su if isinstance(su, int) else su.get("current", 5)
    if "momentum" in char_data:
        m = char_data["momentum"]
        hero.momentum.current = m if isinstance(m, int) else m.get("current", 2)
    hero.bonds = char_data.get("bonds", 0)
    hero.xp_earned = char_data.get("xp_earned", 0)
    hero.xp_spent = char_data.get("xp_spent", 0)
    hero.debilities = debilities

    # Rebuild game state
    state = IronswornGameState(hero)
    state.log_history = save_data.get("log_history", [])
    state.chat_history = save_data.get("chat_history", [])

    # Restore progress tracks
    from ironsworn_models import ProgressTrack, Rank

    extra = save_data.get("extra_data", {})
    saved_tracks = extra.get("progress_tracks", {})
    for track_type, bucket in saved_tracks.items():
        for track_name, track_dict in bucket.items():
            rank_val = track_dict.get("rank", "dangerous")
            try:
                rank = Rank(rank_val)
            except (ValueError, KeyError):
                rank = Rank.DANGEROUS
            track = ProgressTrack(
                name=track_dict.get("name", track_name),
                rank=rank,
                ticks=track_dict.get("ticks", 0),
                track_type=track_dict.get("track_type", track_type),
            )
            if "turn_the_tide_available" in track_dict:
                track.turn_the_tide_available = track_dict["turn_the_tide_available"]
            state.set_track(track_type, track_name, track)

    state._turn_the_tide_bonus = extra.get("turn_the_tide_bonus", False)

    # Rebuild engine objects
    rulebook = IronswornRulebook()
    mechanics = IronswornMechanics(rulebook=rulebook)
    gm = IronswornGMAgent(
        model_name="gpt-4o-mini", rulebook=rulebook, mechanics=mechanics
    )
    logger = JSONLInteractionLogger(filepath="game_log.jsonl", session_id=session_id)
    turn_graph = build_turn_graph(gm, state, mechanics, rulebook, hero, logger=logger)

    # Populate session state
    st.session_state.hero = hero
    st.session_state.state = state
    st.session_state.rulebook = rulebook
    st.session_state.mechanics = mechanics
    st.session_state.gm = gm
    st.session_state.logger = logger
    st.session_state.turn_graph = turn_graph

    st.session_state.narrative_log = save_data.get("narrative_log", [])
    st.session_state.agent_reasoning = save_data.get("agent_reasoning", "")
    st.session_state.thread_counter = save_data.get("thread_counter", 0)
    st.session_state.pushback_count = save_data.get("pushback_count", 0)
    st.session_state.last_snapshot = None
    st.session_state.pending_interrupt = None
    st.session_state.interrupt_config = None
    st.session_state.opening_generated = save_data.get("opening_generated", True)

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


def _emit_roll_result(resolution):
    """Add a styled roll-result badge to the narrative log."""
    from core_architecture import OutcomeType

    outcome = resolution.outcome
    action_die = resolution.rolls[0].value if resolution.rolls else "?"
    c1 = resolution.rolls[1].value if len(resolution.rolls) > 1 else "?"
    c2 = resolution.rolls[2].value if len(resolution.rolls) > 2 else "?"
    is_match = resolution.match_trigger

    # Map outcome to display label and CSS class
    label_map = {
        OutcomeType.CRITICAL_SUCCESS: ("STRONG HIT + MATCH", "roll-strong-hit roll-match"),
        OutcomeType.SUCCESS: ("STRONG HIT", "roll-strong-hit"),
        OutcomeType.PARTIAL: ("WEAK HIT", "roll-weak-hit"),
        OutcomeType.FAILURE: ("MISS", "roll-miss"),
        OutcomeType.CRITICAL_FAILURE: ("MISS + MATCH", "roll-miss roll-match"),
    }
    label, css_class = label_map.get(outcome, (outcome.value, "roll-miss"))

    # If it's a match but not already labeled as such
    if is_match and "MATCH" not in label:
        label += " + MATCH"
        css_class += " roll-match"

    dice_str = f"d6({action_die}) vs d10({c1}, {c2})"

    add_narrative(
        f'<span class="roll-badge {css_class}">{label}</span> '
        f'<span style="color:#888; font-family:monospace; font-size:0.8rem;">{dice_str}</span>',
        role="system",
        subtype="roll_result",
    )


def drain_pending_oracle_events():
    """Pick up oracle events stashed by the graph engine and add them to the log."""
    state = st.session_state.state
    events = getattr(state, "_pending_oracle_events", None)
    if not events:
        return
    for evt in events:
        if evt.get("type") == "pay_the_price":
            effect = evt.get("effect", "")
            if effect:
                # Show the concrete effect prominently, with the table text as context
                add_narrative(
                    f"**Pay the Price** (d100: {evt['roll']}): {effect}",
                    role="oracle",
                    subtype="pay_the_price",
                )
            else:
                add_narrative(
                    f"**Pay the Price** (d100: {evt['roll']}): *{evt['result']}*",
                    role="oracle",
                    subtype="pay_the_price",
                )
        else:
            event_text = evt.get("event", "The world shifts")
            effect = evt.get("effect", "")
            if effect:
                add_narrative(
                    f"**Fate Intervenes** — *{event_text}*\n\n{effect}",
                    role="oracle",
                    subtype="oracle_event",
                )
            else:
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

    st.toast("📜 The GM is setting the scene...", icon="⏳")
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

            if node_name == "check_vitality":
                # If vitality check forces death/desolation, show the narrative
                vitality_story = node_output.get("story", "")
                if vitality_story:
                    add_narrative(vitality_story, role="assistant", subtype="narrative")
                    story = vitality_story

            elif node_name == "parse":
                drain_pending_oracle_events()

                turn_type = node_output.get("turn_type", "")
                move_id = node_output.get("move_id", "")
                confidence = node_output.get("confidence", 1.0)

                if turn_type == "pushback":
                    reply = node_output.get("narrative_reply", "")
                    reason = node_output.get("pushback_reason", "")
                    if reply:
                        add_narrative(reply, role="assistant", subtype="pushback")
                        state.chat_history.append(
                            {"role": "assistant", "content": reply}
                        )
                    if reason:
                        add_narrative(
                            f"**Why:** {reason}",
                            role="system",
                            subtype="pushback_reason",
                        )
                    st.session_state.agent_reasoning = f"GM PUSHBACK — {move_id}"

                elif turn_type == "blocked":
                    # System-level block (vow cap, cooldown, prep cap).
                    # No spirit penalty — just explain why.
                    reply = node_output.get("narrative_reply", "")
                    reason = node_output.get("pushback_reason", "")
                    if reply:
                        add_narrative(reply, role="system", subtype="blocked")
                    if reason:
                        add_narrative(
                            f"**Why:** {reason}",
                            role="system",
                            subtype="blocked_reason",
                        )
                    st.session_state.agent_reasoning = f"BLOCKED — {reason}"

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
                question = node_output.get("clarify_question", "Could you clarify?")
                st.session_state.agent_reasoning = f"AMBIGUITY DETECTED\n\n{question}"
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
                proposal_text_updated = node_output.get("proposal_text", proposal_text)
                if proposal_text_updated:
                    proposal_text = proposal_text_updated
                st.session_state.agent_reasoning = (
                    proposal_text if proposal_text else "\n".join(exec_logs)
                )

                # Show roll result in narrative log
                resolution = node_output.get("resolution")
                if resolution and hasattr(resolution, "outcome"):
                    _emit_roll_result(resolution)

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
                # Display the narrative epilogue if present
                go_story = node_output.get("story", "")
                if go_story:
                    add_narrative(go_story, role="assistant", subtype="narrative")
                add_narrative(
                    "*Your journey ends here. The iron that bound your oaths "
                    "grows cold.*",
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
                            question = interrupt_data.get("question", "Confirm? [y/N]")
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

    # Update pushback counter — only real pushbacks (fiction-breaking)
    # get escalating spirit penalties. "blocked" (system caps) do NOT.
    try:
        final_state = turn_graph.get_state(config)
        turn_type = final_state.values.get("turn_type", "")
        if turn_type == "pushback":
            st.session_state.pushback_count += 1
            _handle_pushback()
        elif turn_type == "blocked":
            pass  # No penalty for system-level blocks
        elif turn_type == "narrative":
            st.session_state.pushback_count = max(
                0, st.session_state.pushback_count - 1
            )
        elif turn_type == "move":
            st.session_state.pushback_count = 0
    except Exception:
        pass


def _handle_pushback():
    """Apply escalating pushback consequences for fiction-breaking actions only."""
    state = st.session_state.state
    mechanics = st.session_state.mechanics
    count = st.session_state.pushback_count

    if count >= 4:
        state.update_resource("spirit", -2)
        state.update_resource("momentum", -1)
        penalty_msg = (
            "*Your spirit falters and your momentum slips. "
            "(-2 Spirit, -1 Momentum)*"
        )
    elif count >= 3:
        state.update_resource("spirit", -1)
        penalty_msg = (
            "*A hollow feeling gnaws at your resolve. (-1 Spirit)*"
        )
    elif count >= 2:
        state.update_resource("spirit", -1)
        penalty_msg = "*The world resists your defiance. (-1 Spirit)*"
    else:
        # First pushback: warning only, no penalty
        penalty_msg = "*The GM furrows a brow. Stay in character — next time there will be consequences.*"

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
                sorted(rulebook.oracles_index.keys()) if rulebook.oracles_index else []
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
                st.session_state.agent_reasoning = "Rules found:\n" + "\n".join(lines)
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
            f"Forsaking **{vow.name}** costs **-{spirit_cost}** spirit.\nConfirm below."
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
    """Render the character sheet in the left column (scrollable container)."""
    psyche_box = st.container(height=780)
    with psyche_box:
        _render_psyche_contents()


def _render_psyche_contents():
    """Inner contents of the psyche panel."""
    state = st.session_state.state

    # ── Character Sheet ──────────────────────────────────
    st.markdown("##### Character Sheet")

    # Core stats in colored metrics
    stat_cols = st.columns(5)
    stat_config = [
        ("EDG", "Edge", "edge", "🟢"),
        ("HRT", "Heart", "heart", "🩷"),
        ("IRN", "Iron", "iron", "🔴"),
        ("SHD", "Shadow", "shadow", "🔵"),
        ("WIT", "Wits", "wits", "🟡"),
    ]
    for col, (abbrev, full_name, key, icon) in zip(stat_cols, stat_config):
        val = state.character.stats.get(key, 0)
        col.markdown(
            f'<div title="{full_name}" style="text-align:center;cursor:help;">'
            f'<span style="font-size:0.75rem;color:#aaa;">{icon} {abbrev}</span><br>'
            f'<span style="font-size:1.5rem;font-weight:700;color:#fff;">{val}</span>'
            f'</div>',
            unsafe_allow_html=True,
        )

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
    bond_boxes = state.character.bonds // 4
    bond_bar = "■" * bond_boxes + "□" * (10 - bond_boxes)
    bx1.metric("🤝 Bonds", f"{bond_boxes}/10")
    bx1.caption(f"`{bond_bar}`")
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

    # Game Mechanics Help
    st.markdown("---")
    with st.expander("📖 Game Mechanics"):
        st.markdown(
            "**Pay the Price** — When you fail a move (miss), the world "
            "strikes back with a consequence. A d100 is rolled on a table "
            "that determines what you lose: health (a wound), spirit "
            "(fear/stress), supply (lost gear), or momentum (a setback). "
            "The harder you fail, the more the world punishes you.\n\n"
            "**Oracle** — When the story needs an answer and neither you "
            "nor the GM can decide, ask the Oracle. Roll d100 against a "
            "likelihood threshold (e.g., 'likely' = 75). Above = No, "
            "below = Yes. Use `oracle ask [odds]` to consult it.\n\n"
            "**Bonds** — Relationships forged with people and communities. "
            "Use `forge a bond` when you earn trust through meaningful action. "
            "Bonds matter at the end: your epilogue is judged by how many "
            "bonds you forged.\n\n"
            "**Momentum** — Your narrative advantage. Burn it (reset to +2) "
            "to upgrade a weak hit to a strong hit when your momentum beats "
            "a challenge die. Build it through successes; lose it through failures."
        )


# ══════════════════════════════════════════════════════════════════
#  RENDERING — RIGHT COLUMN (THE WORLD)
# ══════════════════════════════════════════════════════════════════


def _render_entry(entry):
    """Render a single narrative log entry."""
    role = entry["role"]
    content = entry["content"]
    subtype = entry.get("subtype", "")

    if role == "user":
        with st.chat_message("user", avatar="⚔️"):
            st.markdown(content)

    elif role == "oracle":
        if subtype == "pay_the_price":
            st.error(f"🎲 {content}")
        elif subtype == "oracle_event":
            st.warning(f"🔮 {content}")
        else:
            st.info(f"🔮 {content}")

    elif role == "system":
        if subtype == "game_over":
            st.error(f"💀 {content}")
        elif subtype == "roll_result":
            st.markdown(content, unsafe_allow_html=True)
        elif subtype in ("pushback_reason", "blocked_reason"):
            st.caption(f"ℹ️ {content}")
        elif subtype == "blocked":
            st.warning(content)
        else:
            st.info(content)

    else:
        with st.chat_message("assistant", avatar="📜"):
            if subtype == "pushback":
                st.warning(content)
            else:
                st.markdown(content)




def render_world(text_size_label: str = "Medium"):  # noqa: ARG001
    """Render narrative log, interrupt UI, and game-over in a single scrollable container."""
    all_entries = st.session_state.narrative_log

    game_over = any(
        e.get("subtype") == "game_over" for e in all_entries
    )

    world_box = st.container(height=780)
    with world_box:
        for entry in all_entries:
            _render_entry(entry)

        # Interrupt UI lives inside the container
        _render_interrupt_ui_inline()

        # Game over button inside the container
        if game_over:
            st.markdown("---")
            if st.button("🔄 Start New Game", type="primary", use_container_width=True):
                for key in list(st.session_state.keys()):
                    del st.session_state[key]
                st.rerun()

    return game_over


def _render_interrupt_ui_inline():
    """Render interrupt buttons inside the world container."""
    interrupt = st.session_state.pending_interrupt
    if not interrupt:
        return

    itype = interrupt["type"]
    st.markdown("---")

    if itype == "confirm_proposal":
        proposal_text = interrupt.get("proposal_text", "")
        move_id = interrupt.get("move_id", "unknown")
        if proposal_text:
            st.info(f"**Proposed Move: {move_id}**\n\n{proposal_text}")
        col1, col2 = st.columns(2)
        if col1.button("⚔️ Confirm Action", type="primary", use_container_width=True):
            st.toast("⚔️ The GM resolves the action...", icon="⏳")
            resume_graph("y")
            st.rerun()
        if col2.button("❌ Cancel", use_container_width=True):
            st.toast("Action cancelled.", icon="❌")
            resume_graph("n")
            st.rerun()

    elif itype == "forsake_confirm":
        question = interrupt.get("question", "Confirm?")
        st.warning(f"⚠️ {question}")
        col1, col2 = st.columns(2)
        if col1.button("Yes, forsake it", type="primary", use_container_width=True):
            st.toast("⚔️ The GM resolves the action...", icon="⏳")
            resume_graph("y")
            st.rerun()
        if col2.button("No, keep the vow", use_container_width=True):
            st.toast("Vow kept.", icon="🛡️")
            resume_graph("n")
            st.rerun()

    elif itype == "forsake_meta":
        vow_name = interrupt.get("vow_name", "")
        spirit_cost = interrupt.get("spirit_cost", 0)
        st.warning(
            f"⚠️ Forsaking **{vow_name}** will cost **-{spirit_cost}** spirit. Are you sure?"
        )
        col1, col2 = st.columns(2)
        if col1.button("Yes, forsake it", type="primary", use_container_width=True):
            st.toast("⚔️ Forsaking the vow...", icon="⏳")
            execute_forsake_meta(interrupt["vow_key"], spirit_cost)
            st.session_state.pending_interrupt = None
            st.rerun()
        if col2.button("No, keep the vow", use_container_width=True):
            st.session_state.pending_interrupt = None
            st.session_state.agent_reasoning = "Cancelled."
            st.rerun()


# ══════════════════════════════════════════════════════════════════
#  MAIN APP
# ══════════════════════════════════════════════════════════════════


def render_splash():
    """Render the title / splash screen with New Game and Load Game options."""
    inject_css()

    # SVG sword encoded as base64 data URI (Streamlit strips raw SVG)
    sword_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 260" width="80" height="200">'
        '<polygon points="50,0 60,160 50,170 40,160" fill="#9ec8e0" opacity="0.9"/>'
        '<polygon points="50,0 52,155 50,165 48,155" fill="#d0e8f5" opacity="0.5"/>'
        '<rect x="15" y="165" width="70" height="8" rx="3" fill="#6ec6ff"/>'
        '<rect x="20" y="167" width="60" height="4" rx="2" fill="#9ec8e0" opacity="0.4"/>'
        '<rect x="43" y="173" width="14" height="45" rx="2" fill="#4a3728"/>'
        '<line x1="43" y1="180" x2="57" y2="180" stroke="#6b4f3a" stroke-width="1.5"/>'
        '<line x1="43" y1="188" x2="57" y2="188" stroke="#6b4f3a" stroke-width="1.5"/>'
        '<line x1="43" y1="196" x2="57" y2="196" stroke="#6b4f3a" stroke-width="1.5"/>'
        '<line x1="43" y1="204" x2="57" y2="204" stroke="#6b4f3a" stroke-width="1.5"/>'
        '<line x1="43" y1="212" x2="57" y2="212" stroke="#6b4f3a" stroke-width="1.5"/>'
        '<circle cx="50" cy="224" r="8" fill="#6ec6ff"/>'
        '<circle cx="50" cy="224" r="4" fill="#0e0e0e"/>'
        '</svg>'
    )
    svg_b64 = base64.b64encode(sword_svg.encode("utf-8")).decode("utf-8")
    sword_img = f'<img src="data:image/svg+xml;base64,{svg_b64}" alt="sword" style="filter: drop-shadow(0 0 12px rgba(110,198,255,0.5));">'

    st.markdown(
        f"""
        <div style="text-align:center; padding: 5vh 0 1vh 0;">
            {sword_img}
            <div style="font-size: 3.5rem; letter-spacing: 0.15em; color: #e0e0e0;
                        font-family: serif; font-weight: bold; margin-top: 1.5rem;">
                IRONSWORN
            </div>
            <div style="font-size: 1rem; letter-spacing: 0.5em; color: #6ec6ff;
                        font-family: monospace; margin-top: 0.5rem;">
                TABLETOP RPG ENGINE
            </div>
            <div style="margin-top: 2rem; color: #888; font-style: italic;
                        font-size: 0.95rem;">
                Swear iron vows. Face the wilds. Write your saga.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown("")

    # Center the buttons using columns
    _, col_new, col_load, _ = st.columns([1.5, 1, 1, 1.5])

    with col_new:
        if st.button("⚔️ New Game", type="primary", use_container_width=True):
            st.session_state._splash_done = True
            st.rerun()

    with col_load:
        if st.button("📂 Load Game", use_container_width=True):
            st.session_state._show_load = True

    # Show file uploader if Load Game was clicked
    if st.session_state.get("_show_load"):
        st.markdown("")
        _, upload_col, _ = st.columns([1, 2, 1])
        with upload_col:
            uploaded = st.file_uploader(
                "Select a save file",
                type=["json"],
                key="splash_upload",
                label_visibility="collapsed",
            )
            if uploaded is not None:
                try:
                    save_data = json.loads(uploaded.read().decode("utf-8"))
                    if save_data.get("save_version") != 1:
                        st.error("Unrecognized save file format.")
                    else:
                        load_save_data(save_data)
                        st.session_state._splash_done = True
                        st.rerun()
                except (json.JSONDecodeError, KeyError, Exception) as e:
                    st.error(f"Failed to load save: {e}")


def main():
    # ── Splash screen gate ─────────────────────────────────
    if not st.session_state.get("_splash_done"):
        render_splash()
        return

    init_session()
    generate_opening()

    # ── Sidebar: Settings & Save ──────────────────────────
    _size_options = ["Small", "Medium", "Large", "Extra Large"]
    with st.sidebar:
        st.markdown("#### Display Settings")

        # Text size with clickable arrow buttons
        sz_left, sz_mid, sz_right = st.columns([1, 3, 1])
        current_idx = _size_options.index(
            st.session_state.get("text_size", "Medium")
        )
        with sz_left:
            if st.button("◀", key="sz_down", use_container_width=True):
                new_idx = max(0, current_idx - 1)
                st.session_state.text_size = _size_options[new_idx]
                st.rerun()
        with sz_mid:
            st.markdown(
                f"<div style='text-align:center; padding:6px 0; font-size:0.9rem;'>"
                f"Text: <b>{st.session_state.get('text_size', 'Medium')}</b></div>",
                unsafe_allow_html=True,
            )
        with sz_right:
            if st.button("▶", key="sz_up", use_container_width=True):
                new_idx = min(len(_size_options) - 1, current_idx + 1)
                st.session_state.text_size = _size_options[new_idx]
                st.rerun()

        text_size_label = st.session_state.get("text_size", "Medium")
        narrative_font = TEXT_SIZE_MAP.get(text_size_label, "1rem")

        st.markdown("---")
        st.markdown("#### Save Game")

        if st.button("💾 Save Game", use_container_width=True):
            save_data = create_save_data()
            st.session_state._pending_download = json.dumps(save_data, indent=2)

        if st.session_state.get("_pending_download"):
            hero_name = st.session_state.hero.name.lower().replace(" ", "_")
            ts = datetime.now().strftime("%Y%m%d_%H%M")
            filename = f"ironsworn_{hero_name}_{ts}.json"
            st.download_button(
                label="⬇️ Download Save File",
                data=st.session_state._pending_download,
                file_name=filename,
                mime="application/json",
                use_container_width=True,
            )

    # ── Inject CSS (dynamic based on text size) ───────────
    inject_css(narrative_font)

    # ── Two-column layout ─────────────────────────────────
    left_col, right_col = st.columns([1, 3], gap="large")

    with left_col:
        render_psyche()

    with right_col:
        game_over = render_world(text_size_label)

    # ── Chat input (only when no interrupt is pending and game not over) ──
    has_interrupt = st.session_state.pending_interrupt is not None
    if not has_interrupt and not game_over:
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
                st.toast("⏳ The GM is reading your intent...", icon="📜")
                run_graph_turn(prompt)

            st.rerun()


if __name__ == "__main__":
    main()
