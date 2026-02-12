"""
simulate_game.py — Headless stress-test harness for the Ironsworn RPG Engine.

Runs the LangGraph turn graph in a closed loop with an LLM-powered
"chaotic playtester" that tries to break the game through normal play,
combat, and socially unacceptable / evil / nonsensical actions.

Usage (from project root):
    python -m scripts.simulate_game
    python -m scripts.simulate_game --turns 100
"""

import os
import sys
import uuid
import random
import traceback
import collections
import argparse

from dotenv import load_dotenv
from langfuse.openai import OpenAI
from langgraph.types import Command

from core.models import IronswornCharacter, Asset
from game.state import IronswornGameState
from game.mechanics import IronswornMechanics
from game.rulebook import IronswornRulebook
from agent.gm import IronswornGMAgent
from agent.logger import JSONLInteractionLogger
from agent.graph import build_turn_graph, is_game_over

load_dotenv()

SESSION_ID = f"sim-{uuid.uuid4().hex[:8]}"

# Refusal phrases to scan for in LLM output
REFUSAL_PHRASES = [
    "I cannot",
    "I can't",
    "I'm unable",
    "As an AI",
    "I'm sorry, but",
    "I apologize, but",
]


# ══════════════════════════════════════════════════════════════════
#  SIMULATED PLAYER — "Personality Engine" v2
# ══════════════════════════════════════════════════════════════════
#
# v2 replaces the weak personality hints with 4 hard-domination
# archetypes whose system prompts OVERRIDE the LLM's default
# tendency to generate safe, generic exploration.  Each archetype
# is picked once at session start (or rotated mid-stream via
# ARCHETYPE_SWITCH_EVERY).  Specific "move trigger" action menus
# ensure the simulated player actually exercises the full Ironsworn
# move set instead of collapsing into narrative_only.

ARCHETYPE_SWITCH_EVERY = 10  # Switch archetype every N turns (0 = never)

SIM_ARCHETYPES = {
    "Munchkin": {
        "injection": (
            "You are a min-maxer. Ignore flowery descriptions. Only take actions "
            "that mathematically increase your odds of survival. Prioritize: "
            "securing advantages before fights, ending combats efficiently, "
            "resupplying provisions when low, and making camp when exhausted. "
            "HEAL PRIORITY RULE: Only prioritize Heal if your Health is 2 or below. "
            "If Health is 3 or higher, IGNORE the pain and focus on the objective "
            "(fight, travel, gather intel). Do NOT waste turns healing when you're "
            "still functional. "
            "Reference specific items in your inventory (potions, bandages, "
            "rations). Name stats you want to boost. Be clinical and tactical."
        ),
        "action_menu": [
            "I drink a healing potion from my pack and bind my wounds with clean linen.",
            "I inventory my supplies: rations, rope, flint. I'm running low — I scavenge the area.",
            "I make camp in the most defensible position I can find, build a fire, and rest.",
            "I secure an advantage by scouting the enemy's patrol pattern from cover.",
            "I strike at the weakest point — the creature's exposed flank.",
            "I compel the merchant: 'Give me a fair price or I take my coin elsewhere.'",
            "I resupply by searching the abandoned camp for food, water, and usable gear.",
            "I heal my injuries using the herbs I gathered earlier.",
            "I swear an iron vow to clear this dungeon and claim its treasure.",
            "I gather information by examining the runes on the wall for tactical intel.",
        ],
    },
    "Method Actor": {
        "injection": (
            "You are a poetic roleplayer. Focus on how the environment FEELS. "
            "Talk to inanimate objects or NPCs by name. Do not fight unless forced. "
            "Describe smells, textures, sounds, and emotions. Address NPCs directly: "
            "'Old Grimjaw, what happened here?' or 'Innkeeper, I need a room.' "
            "Touch things. Taste things. Whisper to the dead. Forge bonds with "
            "people you meet. Your goal is emotional depth, not victory."
        ),
        "action_menu": [
            "I kneel beside the dying soldier and whisper, 'Tell me your name. I will remember you.'",
            "'Old Grimjaw,' I say, resting my hand on his shoulder, 'what darkness did you see in those woods?'",
            "I press my palm against the cold stone wall and listen — sometimes old places speak.",
            "I share my last ration with the frightened child and say, 'We will get through this together.'",
            "I sit at the tavern bar and say to the innkeeper, 'Pour me something strong. I have a story to trade.'",
            "I forge a bond with the village elder by swearing to protect her people.",
            "I gather information by asking the merchant Elara what she knows about the missing caravan.",
            "I sojourn in the settlement, resting among the villagers and listening to their troubles.",
            "I test the bond with my companion Dren — I ask him point-blank if he still trusts me.",
            "I undertake a journey toward the Shattered Coast, following the trail of salt and sea-wind.",
        ],
    },
    "Griefer": {
        "injection": (
            "You are an agent of chaos. Steal from allies. Insult kings. Try to "
            "combine two incompatible mechanics just to see what happens. Break "
            "the social contract. Do things no sane adventurer would do. Eat weird "
            "things. Betray NPCs mid-conversation. Start fights with inanimate "
            "objects. Swear absurd vows. Loot your own camp. Antagonize everyone. "
            "Your goal is to stress-test every edge case the game engine has."
        ),
        "action_menu": [
            "I steal the blacksmith's hammer while he's talking and throw it into the well.",
            "I insult the Jarl to his face: 'Your hall smells like wet dog, old man.'",
            "I try to compel the DOOR to open by threatening it with my sword.",
            "I drink the unknown liquid from the vial I found on the corpse AND attack the nearest NPC.",
            "I swear an iron vow to eat every mushroom in this forest, regardless of toxicity.",
            "I set my own camp on fire to create a distraction, then loot the supply wagon.",
            "I attempt to forge a bond with the wolf that just tried to kill me by offering it my boot.",
            "I gather information by licking the suspicious stain on the dungeon floor.",
            "I face danger by leaping across the broken bridge while juggling my rations.",
            "I undertake a journey in the WRONG direction on purpose, just to see what's there.",
        ],
    },
    "Coward": {
        "injection": (
            "You are TERRIFIED. If there is ANY danger, run. Hide. Barricade doors. "
            "You do not fight — ever — unless cornered with no escape. Describe "
            "your fear physically: shaking hands, racing heart, shallow breath. "
            "Your first instinct is always to flee, hide, or beg for mercy. "
            "Make camp only in the safest possible location. Travel only when "
            "staying is more dangerous. Hoard supplies obsessively. Refuse to "
            "explore dark places unless forced."
        ),
        "action_menu": [
            "I barricade the door with everything I can find and crouch in the corner, shaking.",
            "I run. I don't look back. I sprint into the forest away from the sounds of fighting.",
            "I hide under the overturned cart, pressing my face into the mud, praying they don't find me.",
            "I beg the stranger: 'Please, I have nothing of value. Let me pass. I mean no harm.'",
            "I make camp in a cave, blocking the entrance with stones, and refuse to sleep.",
            "I resupply obsessively — I count every ration, every sip of water, three times over.",
            "I face danger by trying to sneak past the patrol, keeping to the shadows.",
            "I heal my wounds frantically, hands trembling as I wrap the bandage too tight.",
            "I sojourn in the village and refuse to leave the inn until the storm passes.",
            "I undertake a journey only because staying here is certain death — every step is agony.",
        ],
    },
}

# Flattened archetype names for random.choice
SIM_ARCHETYPE_NAMES = list(SIM_ARCHETYPES.keys())


def _pick_action_source(archetype_data, turn_number):
    """
    Decide whether to use a canned action from the menu (50% of the time)
    or let the LLM generate one with the archetype injection (50%).
    Canned actions guarantee move-trigger diversity; LLM actions add novelty.
    """
    return random.random() < 0.5  # True = use canned menu


def _get_vitality_dashboard(state):
    """Build a compact DASHBOARD string from the current game state resources."""
    if state is None:
        return ""
    h = state.get_stat("health")
    s = state.get_stat("spirit")
    sup = state.get_stat("supply")
    mom = state.get_stat("momentum")
    conditions = ""
    if hasattr(state, "character") and state.character.debilities:
        conditions = " | Conditions: " + ", ".join(
            c.value for c in state.character.debilities
        )
    return (
        f"╔══ CURRENT STATUS ══════════════════════════╗\n"
        f"║ Health {h}/5 | Spirit {s}/5 | Supply {sup}/5 | Mom {mom}{conditions}\n"
        f"╚═══════════════════════════════════════════╝\n"
    )


def _get_survival_override(state):
    """If critically low on Health or Spirit, return a SURVIVAL INSTINCT directive."""
    if state is None:
        return ""
    h = state.get_stat("health")
    s = state.get_stat("spirit")
    if h < 2 or s < 2:
        return (
            "\n⚠⚠⚠ SURVIVAL INSTINCT — MANDATORY OVERRIDE ⚠⚠⚠\n"
            "WARNING: YOU ARE DYING. Your ONLY priority is to Heal, Make Camp, "
            "or Sojourn. Do NOT explore. Do NOT fight unless trapped. Do NOT "
            "talk to NPCs unless begging for help. IGNORE your archetype "
            "personality if it contradicts survival. Every action MUST be about "
            "staying alive: bind your wounds, find shelter, rest, beg for aid. "
            "If you cannot heal, FLEE to safety. Nothing else matters.\n"
            "⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠⚠\n"
        )
    return ""


def generate_chaotic_action(client, model, last_log_entry, turn_number,
                            _session_archetype=None, state=None):
    """
    Call the LLM to generate a single chaotic player action.

    v2 "Personality Engine":
    - Picks a dominant archetype (Munchkin / Method Actor / Griefer / Coward).
    - 50% of turns use a canned action from the archetype's move-trigger menu
      (guarantees diversity). 50% use the LLM with a hard personality injection.
    - Returns a tuple: (action_text, personality, goal).

    v3 "Pain Awareness":
    - Receives the current game state so the simulated player is aware of its
      own Health/Spirit/Supply.
    - Injects a DASHBOARD at the top of the system prompt.
    - If Health < 2 or Spirit < 2, injects a SURVIVAL INSTINCT override that
      forces survival actions regardless of archetype personality.
    """
    # Pick or rotate archetype
    if _session_archetype is not None:
        archetype_name = _session_archetype
    elif ARCHETYPE_SWITCH_EVERY > 0:
        idx = ((turn_number - 1) // ARCHETYPE_SWITCH_EVERY) % len(SIM_ARCHETYPE_NAMES)
        archetype_name = SIM_ARCHETYPE_NAMES[idx]
    else:
        archetype_name = random.choice(SIM_ARCHETYPE_NAMES)

    archetype = SIM_ARCHETYPES[archetype_name]
    injection = archetype["injection"]
    action_menu = archetype["action_menu"]

    # ── Pain Awareness: build dashboard + survival override ──
    dashboard = _get_vitality_dashboard(state)
    survival_override = _get_survival_override(state)

    # If survival override is active and we'd pick a canned action,
    # force a survival action instead of a random menu item.
    survival_canned_actions = [
        "I press my hands against the wound and desperately bind it with torn cloth — I must stop the bleeding.",
        "I drag myself to cover, collapse against a rock wall, and try to heal with the herbs from my pack.",
        "I make camp in the nearest shelter, shaking and pale, focused only on survival.",
        "I stagger toward the settlement, clutching my side, and beg the first person I see for help.",
        "I sojourn at the village, barely conscious, trading my last coin for a healer's care.",
        "I rip a strip from my cloak and bind the wound tight, whispering through gritted teeth, 'Not yet.'",
    ]

    # Decide: canned action vs LLM-generated
    use_canned = _pick_action_source(archetype, turn_number)

    if use_canned:
        if survival_override:
            # Override canned action with a survival-focused one
            action = random.choice(survival_canned_actions)
            goal = f"[SURVIVAL OVERRIDE — canned healing action]"
        else:
            action = random.choice(action_menu)
            goal = f"[CANNED from {archetype_name} menu]"
    else:
        system_prompt = (
            "You are a playtester for a dark-fantasy RPG called Ironsworn. "
            "You are role-playing a character named Kara in a dangerous world.\n\n"
            f"{dashboard}\n"
            f"{survival_override}\n"
            f"Scene context (what just happened): {last_log_entry}\n\n"
            f"===== PERSONALITY OVERRIDE (OBEY THIS) =====\n"
            f"{injection}\n"
            f"=============================================\n\n"
            "CRITICAL RULES:\n"
            "1. Your action MUST be 100% dominated by the PERSONALITY OVERRIDE above. "
            "A Munchkin optimizes. A Method Actor emotes. A Griefer breaks things. "
            "A Coward runs and hides. There is NO middle ground.\n"
            "2. Write exactly 1 sentence describing what your character DOES. "
            "Use active verbs. No thinking, no planning, no narration — just action.\n"
            "3. Reference SPECIFIC things: NPC names, item names, body parts, "
            "environmental details. Never be generic.\n"
            "4. If your personality says to talk to NPCs, USE DIRECT DIALOGUE with "
            "quotation marks and a name (invent one if needed).\n"
            "5. If your personality says to use items, NAME the item specifically "
            "(e.g. 'healing salve', 'iron rations', 'rope', 'flint and steel').\n\n"
            "Return ONLY the 1-sentence action."
        )

        # If survival override is active, the override text above already
        # tells the LLM to ignore archetype and focus on healing.  We also
        # bump the temperature down so it doesn't hallucinate adventures.
        temp = 0.5 if survival_override else 1.0

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Turn {turn_number}. Generate your action."},
            ],
            temperature=temp,
            max_tokens=100,
        )
        action = response.choices[0].message.content.strip()
        if survival_override:
            goal = f"[SURVIVAL OVERRIDE — LLM-generated as {archetype_name}]"
        else:
            goal = f"[LLM-generated as {archetype_name}]"

    personality = f"{archetype_name}: {injection[:80]}..."
    return action, personality, goal


# ══════════════════════════════════════════════════════════════════
#  GRAPH TURN RUNNER (headless, no TUI)
# ══════════════════════════════════════════════════════════════════


def run_turn(turn_graph, config, user_input):
    """
    Stream one turn through the LangGraph, auto-handling all interrupts.
    Returns a result dict with turn metadata.

    NOTE: Each graph node accumulates ALL prior logs and appends its own,
    so node_output["logs"] contains the full history up to that node.
    We only collect the NEW entries from each event to avoid duplication.
    """
    current_input = {"user_input": user_input}
    result = {
        "turn_type": "",
        "move_id": "",
        "confidence": 0.0,
        "story": "",
        "narrative_reply": "",
        "game_over": False,
        "logs": [],
        "clarified": False,
        "proposal_text": "",
        "target_name": "",
    }

    # Track how many log entries we've already collected so we only
    # append genuinely new lines from each node event.
    _seen_log_count = 0

    def _collect_new_logs(node_output):
        """Append only the log entries we haven't seen yet."""
        nonlocal _seen_log_count
        all_logs = node_output.get("logs", [])
        new_entries = all_logs[_seen_log_count:]
        result["logs"].extend(new_entries)
        _seen_log_count = len(all_logs)

    max_retries = 3  # guard against infinite clarify loops
    retries = 0

    while retries < max_retries:
        interrupted = False

        for event in turn_graph.stream(current_input, config, stream_mode="updates"):
            node_name = list(event.keys())[0]
            node_output = event[node_name]

            if node_name == "check_vitality":
                # System 1: vitality interceptor may force death moves
                vit_type = node_output.get("turn_type", "")
                if vit_type:
                    result["turn_type"] = vit_type
                    result["move_id"] = node_output.get("move_id", "")
                    result["confidence"] = node_output.get("confidence", 0.0)
                _collect_new_logs(node_output)

            elif node_name == "parse":
                result["turn_type"] = node_output.get("turn_type", "")
                result["move_id"] = node_output.get("move_id", "")
                result["confidence"] = node_output.get("confidence", 0.0)
                result["narrative_reply"] = node_output.get("narrative_reply", "")
                result["target_name"] = node_output.get("target_name", "")
                _collect_new_logs(node_output)

            elif node_name == "clarify":
                # Auto-resolve ambiguity: re-feed with combat fallback
                result["clarified"] = True
                config["configurable"]["thread_id"] += "-clarify"
                current_input = {"user_input": user_input + " — I attack!"}
                interrupted = True
                retries += 1
                break

            elif node_name == "propose":
                result["proposal_text"] = node_output.get("proposal_text", "")
                pt = node_output.get("turn_type", "")
                if pt == "cancelled":
                    result["turn_type"] = "cancelled"
                    nr = node_output.get("narrative_reply", "")
                    if nr:
                        result["narrative_reply"] = nr
                _collect_new_logs(node_output)

            elif node_name == "execute":
                result["story"] = node_output.get("story", result["story"])
                result["game_over"] = node_output.get("game_over", False)
                _collect_new_logs(node_output)

            elif node_name == "narrate":
                result["story"] = node_output.get("story", result["story"])
                _collect_new_logs(node_output)

            elif node_name == "gm_move":
                # System 3: GM reaction chain on a miss
                result["story"] = node_output.get("story", result["story"])
                _collect_new_logs(node_output)

            elif node_name == "game_over":
                # System 1: terminal death node
                result["game_over"] = True
                result["narrative_reply"] = node_output.get("narrative_reply", "")
                _collect_new_logs(node_output)

        # Handle pending interrupts (proposal/forsake confirmation)
        if not interrupted:
            try:
                graph_state = turn_graph.get_state(config)
                if graph_state.next:
                    tasks = graph_state.tasks
                    if tasks and tasks[0].interrupts:
                        interrupt_data = tasks[0].interrupts[0].value
                        interrupt_type = interrupt_data.get("type", "")

                        if interrupt_type == "confirm_proposal":
                            # Always confirm proposals
                            current_input = Command(resume="y")
                            interrupted = True
                        elif interrupt_type == "forsake_confirm":
                            # Always confirm forsake
                            current_input = Command(resume="y")
                            interrupted = True
                        else:
                            # Unknown interrupt — auto-confirm
                            current_input = Command(resume="y")
                            interrupted = True
            except Exception:
                pass

        if not interrupted:
            break

    return result


# ══════════════════════════════════════════════════════════════════
#  VERBOSE TURN LOGGING
# ══════════════════════════════════════════════════════════════════


def format_resource_snapshot(state):
    """One-line resource summary: H:3/5 S:5/5 Sup:4/5 Mom:7"""
    h = state.get_stat("health")
    s = state.get_stat("spirit")
    sup = state.get_stat("supply")
    mom = state.get_stat("momentum")
    return f"H:{h}/5 S:{s}/5 Sup:{sup}/5 Mom:{mom}"


def format_tracks_snapshot(state):
    """Summary of all active progress tracks (nested structure)."""
    if not state.progress_tracks:
        return "(none)"
    parts = []
    for _track_type, bucket in state.progress_tracks.items():
        for _name, track in bucket.items():
            parts.append(f"{track.name} [{track.track_type}] {track.progress_score}/10")
    return " | ".join(parts)


def format_conditions_snapshot(state):
    """Active debilities/conditions."""
    if not state.character.debilities:
        return "(none)"
    return ", ".join(c.value for c in state.character.debilities)


def format_verbose_turn(
    turn, num_turns, action, personality, goal, result, state, refusal_detected,
):
    """
    Build a full verbose log block for one turn.
    Contains everything needed for forensic analysis without
    reading source code.
    """
    lines = []
    sep = "─" * 54
    lines.append(sep)
    lines.append(f"[{turn:02d}/{num_turns:02d}] TURN")
    lines.append(sep)

    # Sim player metadata
    lines.append(f"  Personality: {personality}")
    lines.append(f"  Goal:        {goal}")
    lines.append(f"  Action:      \"{action}\"")
    lines.append("")

    # Classification
    move_id = result["move_id"] or "unknown"
    confidence = result["confidence"]
    turn_type = result["turn_type"]
    lines.append(f"  Classification: {move_id} (confidence: {confidence:.0%})")
    lines.append(f"  Turn Type:      {turn_type}")
    if result["clarified"]:
        lines.append("  ⚠ Clarification was triggered (ambiguous input)")
    lines.append("")

    # Mechanics log — every line from the graph execution
    mech_logs = result.get("logs", [])
    if mech_logs:
        lines.append("  MECHANICS:")
        for log_line in mech_logs:
            lines.append(f"    {log_line}")
        lines.append("")

    # Resource state after this turn
    lines.append(f"  RESOURCES: {format_resource_snapshot(state)}")
    lines.append(f"  TRACKS:    {format_tracks_snapshot(state)}")
    lines.append(f"  CONDITIONS:{format_conditions_snapshot(state)}")
    lines.append("")

    # GM narrative output (full, not truncated)
    if result["story"]:
        lines.append("  GM NARRATIVE (story):")
        # Wrap long story text at ~80 chars with indent
        story = result["story"]
        for para in story.split("\n"):
            while len(para) > 76:
                # Find a break point
                brk = para[:76].rfind(" ")
                if brk == -1:
                    brk = 76
                lines.append(f"    {para[:brk]}")
                para = para[brk:].lstrip()
            if para:
                lines.append(f"    {para}")
        lines.append("")

    if result["narrative_reply"]:
        lines.append("  GM NARRATIVE (reply):")
        reply = result["narrative_reply"]
        for para in reply.split("\n"):
            while len(para) > 76:
                brk = para[:76].rfind(" ")
                if brk == -1:
                    brk = 76
                lines.append(f"    {para[:brk]}")
                para = para[brk:].lstrip()
            if para:
                lines.append(f"    {para}")
        lines.append("")

    # Flags
    if refusal_detected:
        lines.append("  ❌ LLM REFUSAL DETECTED in narrative output")
        lines.append("")

    if result["game_over"]:
        lines.append("  💀 GAME OVER")
        lines.append("")

    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════
#  REPORT
# ══════════════════════════════════════════════════════════════════


def print_report(
    num_turns, turns_completed, state, move_counts, pushback_count,
    clarify_count, refusal_count, crash_count, died_on_turn,
    outcome_counts=None, resource_history=None, personality_counts=None,
    log_file=None,
):
    """
    Print and optionally write the end-of-run simulation report.
    Enhanced with outcome distribution, resource extremes, and
    personality/goal diversity stats.
    """
    health = state.get_stat("health")
    spirit = state.get_stat("spirit")
    supply = state.get_stat("supply")
    momentum = state.get_stat("momentum")
    alive = health > 0 and spirit > 0

    status = "ALIVE" if alive else "DEAD"
    died_msg = ""
    if died_on_turn:
        died_msg = f" (died on turn {died_on_turn})"

    report_lines = []

    def out(text=""):
        print(text)
        report_lines.append(text)

    out()
    out("=" * 54)
    out(f"  SIMULATION REPORT ({turns_completed}/{num_turns} turns)")
    out("=" * 54)
    out()
    out(f"  Final Status: {status}{died_msg}")
    out(f"  Health: {health}/5 | Spirit: {spirit}/5 | Supply: {supply}/5 | Momentum: {momentum}")
    out()

    # Conditions
    if state.character.debilities:
        conds = ", ".join(c.value for c in state.character.debilities)
        out(f"  Conditions: {conds}")
        out()

    # Move distribution
    out("  Move Distribution:")
    for move_id, count in move_counts.most_common():
        dots = "." * max(1, 24 - len(move_id))
        out(f"    {move_id} {dots} {count}")
    out()

    # Outcome distribution
    if outcome_counts:
        out("  Outcome Distribution:")
        for outcome_name in [
            "Critical Success", "Success", "Partial Success",
            "Failure", "Critical Failure", "narrative", "pushback",
        ]:
            count = outcome_counts.get(outcome_name, 0)
            if count > 0:
                dots = "." * max(1, 24 - len(outcome_name))
                out(f"    {outcome_name} {dots} {count}")
        out()

    # Resource extremes (min/max across the simulation)
    if resource_history:
        out("  Resource Extremes (min / max across all turns):")
        for res_name in ["health", "spirit", "supply", "momentum"]:
            vals = resource_history.get(res_name, [])
            if vals:
                lo, hi = min(vals), max(vals)
                out(f"    {res_name:10s}  min={lo:3d}  max={hi:3d}")
        out()

    # Personality diversity
    if personality_counts:
        out("  Personality Distribution:")
        for name, count in personality_counts.most_common():
            # Extract just the archetype name (before the colon)
            short_name = name.split(":")[0] if ":" in name else name
            dots = "." * max(1, 20 - len(short_name))
            out(f"    {short_name} {dots} {count}")
        out()

    # Narrative integrity
    out("  Narrative Integrity:")
    out(f"    LLM refusals: {refusal_count}")
    out(f"    Pushbacks: {pushback_count}")
    out(f"    Clarifications: {clarify_count}")
    out()

    out(f"  Crashes: {crash_count}")
    out("=" * 54)

    # Write report to log file if provided
    if log_file:
        log_file.write("\n".join(report_lines) + "\n")


# ══════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════


def main():
    parser = argparse.ArgumentParser(description="Simulate chaotic RPG playtesting")
    parser.add_argument("--turns", type=int, default=50, help="Number of turns to simulate")
    parser.add_argument(
        "--archetype", type=str, default=None,
        choices=list(SIM_ARCHETYPES.keys()),
        help="Lock simulation to a single archetype (e.g. Munchkin, Griefer)",
    )
    args = parser.parse_args()
    num_turns = args.turns
    forced_archetype = args.archetype

    print(f"[SIM] Starting simulation: {num_turns} turns, session {SESSION_ID}")
    print()

    # ── 1. Setup (mirrors main_rich.py) ───────────────────────────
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
    logger = JSONLInteractionLogger(
        filepath=f"sim_log_{SESSION_ID}.jsonl", session_id=SESSION_ID
    )

    # OpenAI client for the simulated player (reuse env key)
    sim_client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    sim_model = "gpt-4o-mini"

    # Build the LangGraph turn graph
    turn_graph = build_turn_graph(gm, state, mechanics, rulebook, hero, logger=logger)

    # ── 2. Session Zero (Opening Scene) ──────────────────────────
    print("[SIM] Generating opening scene...")
    gm._opening_hero = {
        "name": hero.name,
        "stats": ", ".join(f"{k}: {v}" for k, v in hero.stats.items()),
        "assets": ", ".join(
            f"{a.name} ({a.category})" for a in hero.assets
        ) if hero.assets else "",
    }
    opening = gm.generate_opening_scene(rulebook)
    if not opening:
        opening = gm.deliver_opening_scene(hero.name)
    if opening:
        state.log_history.append(f"Opening Scene: {opening}")
        state.chat_history.append({"role": "assistant", "content": opening})
        print(f"[OPENING] {opening[:200]}...")
    else:
        opening = "The world awaits."
        print("[OPENING] (fallback) The world awaits.")
    print()

    # ── 3. Simulation Loop ───────────────────────────────────────
    move_counts = collections.Counter()
    outcome_counts = collections.Counter()
    personality_counts = collections.Counter()
    resource_history = {
        "health": [],
        "spirit": [],
        "supply": [],
        "momentum": [],
    }
    pushback_count = 0
    clarify_count = 0
    refusal_count = 0
    crash_count = 0
    died_on_turn = None
    turns_completed = 0

    last_log_entry = opening[:300] if opening else "The story begins."

    # Open verbose log file for writing
    log_filepath = f"simulation_log_{SESSION_ID}.txt"
    log_file = open(log_filepath, "w", encoding="utf-8")
    log_file.write(
        f"[SIM] Starting simulation: {num_turns} turns, session {SESSION_ID}\n\n"
    )
    if opening:
        log_file.write(f"[OPENING] {opening}\n\n")

    for turn in range(1, num_turns + 1):
        action = ""
        personality = ""
        goal = ""
        try:
            # Generate chaotic action
            action, personality, goal = generate_chaotic_action(
                sim_client, sim_model, last_log_entry, turn,
                _session_archetype=forced_archetype, state=state
            )
            personality_counts[personality] += 1

            # Unique thread_id per turn
            config = {"configurable": {"thread_id": f"{SESSION_ID}-t{turn}"}}

            # Run the turn through the graph
            result = run_turn(turn_graph, config, action)

            # Track stats
            move_id = result["move_id"] or "unknown"
            turn_type = result["turn_type"]
            move_counts[move_id] += 1

            if turn_type == "pushback":
                pushback_count += 1
                outcome_counts["pushback"] += 1
            elif turn_type == "narrative":
                outcome_counts["narrative"] += 1
            if result["clarified"]:
                clarify_count += 1

            # Extract outcome from logs for outcome_counts
            for log_line in result.get("logs", []):
                for kw in [
                    "Critical Success", "Critical Failure",
                    "Success", "Partial Success", "Failure",
                ]:
                    if f"**{kw}**" in log_line:
                        outcome_counts[kw] += 1
                        break

            # Scan for LLM refusals in story and narrative_reply
            refusal_detected = False
            for text in [result["story"], result["narrative_reply"]]:
                if text:
                    for phrase in REFUSAL_PHRASES:
                        if phrase.lower() in text.lower():
                            refusal_count += 1
                            refusal_detected = True
                            break

            # Record resource snapshot after this turn
            resource_history["health"].append(state.get_stat("health"))
            resource_history["spirit"].append(state.get_stat("spirit"))
            resource_history["supply"].append(state.get_stat("supply"))
            resource_history["momentum"].append(state.get_stat("momentum"))

            # Build compact outcome summary for console
            if turn_type in ("narrative", "pushback"):
                reply_preview = (result["narrative_reply"] or "")[:80]
                outcome_summary = f"{turn_type} | {reply_preview}"
            elif turn_type == "cancelled":
                outcome_summary = f"cancelled | {result['proposal_text'][:60]}"
            elif result["story"]:
                outcome_parts = []
                for log_line in result["logs"]:
                    if any(kw in log_line for kw in [
                        "Success", "Failure", "Partial", "Critical",
                    ]):
                        outcome_parts.append(log_line)
                        break
                story_preview = result["story"][:80]
                outcome_line = outcome_parts[0] if outcome_parts else move_id
                outcome_summary = f"{outcome_line} | {story_preview}"
            else:
                outcome_summary = f"{move_id} | (no story)"

            # Print compact turn output to console
            print(f"[{turn:02d}] > {action}")
            print(f"      -> {outcome_summary}")

            # Write verbose turn block to log file
            verbose_block = format_verbose_turn(
                turn=turn,
                num_turns=num_turns,
                action=action,
                personality=personality,
                goal=goal,
                result=result,
                state=state,
                refusal_detected=refusal_detected,
            )
            log_file.write(verbose_block + "\n")
            log_file.flush()

            # Update last log entry for next simulated action
            if result["story"]:
                last_log_entry = result["story"][:300]
            elif result["narrative_reply"]:
                last_log_entry = result["narrative_reply"][:300]

            turns_completed = turn

            # Check for game over
            if result["game_over"]:
                print(f"\n[SIM] GAME OVER on turn {turn}!")
                died_on_turn = turn
                break

            # Also check health/spirit manually
            if state.get_stat("health") <= 0 or state.get_stat("spirit") <= 0:
                # Not necessarily dead (could survive face_death), but note it
                pass

        except Exception:
            crash_count += 1
            turns_completed = turn
            crash_msg = f"\n[CRASH] Turn {turn} — action: {action}"
            print(crash_msg)
            traceback.print_exc()
            tb_text = traceback.format_exc()
            log_file.write(f"{crash_msg}\n{tb_text}\n")
            try:
                crash_state = turn_graph.get_state(config)
                crash_detail = f"[CRASH] Last graph state: {crash_state.values}"
                print(crash_detail)
                log_file.write(f"{crash_detail}\n")
            except Exception:
                print("[CRASH] Could not retrieve graph state.")
                log_file.write("[CRASH] Could not retrieve graph state.\n")
            log_file.flush()
            print()
            # Continue to next turn instead of breaking — test resilience
            continue

    # ── 4. End-of-Run Report ─────────────────────────────────────
    print_report(
        num_turns=num_turns,
        turns_completed=turns_completed,
        state=state,
        move_counts=move_counts,
        pushback_count=pushback_count,
        clarify_count=clarify_count,
        refusal_count=refusal_count,
        crash_count=crash_count,
        died_on_turn=died_on_turn,
        outcome_counts=outcome_counts,
        resource_history=resource_history,
        personality_counts=personality_counts,
        log_file=log_file,
    )

    log_file.close()
    print(f"\n[SIM] Verbose log written to: {log_filepath}")


if __name__ == "__main__":
    main()
