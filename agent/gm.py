import os
import json
import random
from typing import Any, List, Optional, Dict
from langfuse.openai import OpenAI
from langfuse import observe

# Import our Architecture
from core.architecture import (
    IGameMaster,
    IRulebook,
    IMechanics,
    IGameState,
    ActionProposal,
    ResolutionResult,
)

# Max conversation turns to include in API context (avoid token overflow)
MAX_CHAT_MESSAGES = 20


def _trim_to_last_sentence(text: str) -> str:
    """Trim text to the last complete sentence boundary.

    If the text was cut off mid-sentence by a token limit, this removes
    the trailing fragment so the output reads cleanly.
    """
    text = text.strip()
    if not text:
        return text
    # Already ends cleanly
    if text[-1] in ".!?\"*)\u2014":
        return text
    # Find the last sentence-ending punctuation
    for i in range(len(text) - 1, -1, -1):
        if text[i] in ".!?":
            return text[: i + 1]
    # No sentence boundary found — return as-is rather than losing everything
    return text


class IronswornGMAgent(IGameMaster):
    def __init__(self, model_name="gpt-4o", rulebook=None, mechanics=None, rng=None):
        self.client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        self.model_name = model_name
        self.rulebook = rulebook  # IRulebook — for move text and outcomes
        self.mechanics = mechanics  # IMechanics — for calculate_odds
        # Shares the mechanics' random stream so one seed reproduces the session.
        self.rng = rng or getattr(mechanics, "rng", None) or random.Random()

        # Tracks the current move context across the pipeline steps.
        # Set in propose_action, consumed in narrate_outcome.
        self._current_move_text = ""
        self._current_move_outcomes = {}
        self._current_narration_move_id = "unknown"

        # HARDCODED KNOWLEDGE (The "Control Group" constraints)
        # In Phase 2, the AI will figure this out by reading the PDF.
        # In Phase 1, we force it to be correct so we can test the mechanics.
        self.move_mappings = {
            # Adventure moves
            "face_danger": ["edge", "heart", "iron", "shadow", "wits"],
            "secure_an_advantage": ["edge", "heart", "iron", "shadow", "wits"],
            "gather_information": ["wits"],
            "heal": ["iron", "wits"],
            "resupply": ["wits"],
            "make_camp": ["supply"],  # Special case: rolls +supply
            "compel": ["heart", "iron", "shadow"],
            "sojourn": ["heart"],
            # Combat moves
            "enter_the_fray": ["heart", "shadow", "wits"],
            "strike": ["iron", "edge"],
            "clash": ["iron", "edge"],
            "turn_the_tide": [],  # Special move, requires programmatic trigger
            "end_the_fight": [],  # Progress roll
            "battle": ["edge", "heart", "iron", "shadow", "wits"],
            # Journey moves
            "undertake_a_journey": ["wits"],
            "reach_your_destination": [],  # Progress roll
            # Relationship moves
            "forge_a_bond": ["heart"],
            "test_your_bond": ["heart"],
            "draw_the_circle": ["heart", "iron", "shadow"],
            "aid_your_ally": [],  # Modifier to Secure an Advantage (requires ally)
            "write_your_epilogue": [],  # Progress roll using bonds
            # Quest moves
            "swear_an_iron_vow": ["heart"],
            "reach_a_milestone": [],  # Auto-triggered by GM, not LLM-classified
            "fulfill_your_vow": [],  # Progress roll
            "forsake_your_vow": [],  # Auto-triggered by GM, not LLM-classified
            "advance": [],  # XP spending — no roll
            # Suffer moves (reactive — triggered by system, not LLM)
            "endure_harm": ["health", "iron"],
            "endure_stress": ["spirit", "heart"],
            "face_death": ["heart"],
            "face_desolation": ["heart"],
            "companion_endure_harm": [],  # Requires companion asset with health
            "out_of_supply": [],  # No roll — resource redistribution
            "face_a_setback": [],  # No roll — resource redistribution
            # Fate moves (system-level)
            "pay_the_price": [],  # Table-based or GM choice
            "ask_the_oracle": [],  # d100 likelihood roll
        }

        # Suffer moves: reactive, triggered by the system after resource changes
        self.SUFFER_MOVES = {
            "endure_harm",
            "endure_stress",
            "face_death",
            "face_desolation",
            "companion_endure_harm",
            "out_of_supply",
            "face_a_setback",
        }

        # Non-roll moves: resolved without dice (pure logic or table lookup)
        self.NO_ROLL_MOVES = {
            "out_of_supply",
            "face_a_setback",
            "pay_the_price",
            "advance",
            "aid_your_ally",
            "reach_a_milestone",
            "forsake_your_vow",
            "turn_the_tide",
        }

        # Moves that mark progress on a track type when they hit
        self.PROGRESS_ON_HIT = {
            # move_id: track_type (marks progress on strong/weak hit)
            "strike": "combat",
            "clash": "combat",
            "undertake_a_journey": "journey",
        }

        # Moves resolved with a progress roll (not action roll)
        self.PROGRESS_ROLL_MOVES = {
            # move_id: track_type
            "end_the_fight": "combat",
            "reach_your_destination": "journey",
            "fulfill_your_vow": "vow",
        }

    def _recent_chat(
        self, chat_history: Optional[List[Dict[str, str]]]
    ) -> List[Dict[str, str]]:
        """Last N messages for API context."""
        if not chat_history:
            return []
        return chat_history[-MAX_CHAT_MESSAGES:]

    @observe(name="perceive_intent")
    def perceive_intent(
        self,
        user_input: str,
        rulebook: IRulebook,
        chat_history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """
        Step 1: Classify the user's input into a Move ID with confidence score.

        v2 "Theory of Mind" upgrades:
        - Theory A ("Implicit Objective"): Forces a presumed_goal reasoning step
          before classification so the model considers WHY the player is acting.
        - Theory B ("Negative Constraints"): Explicitly lists what each ambiguous
          move is NOT, reducing Face Danger / narrative_only over-selection.
        - Theory C ("Double-Barreled Actions"): If the input contains two actions,
          prioritize the riskiest one for the move check.

        Returns dict: {"move_id": str, "confidence": float, "presumed_goal": str}
        """
        system_prompt = (
            "You are an expert Referee for the Ironsworn RPG. "
            "Classify the player's input as EITHER a canonical Move ID OR 'narrative_only'.\n\n"
            "FICTION SAFETY OVERRIDE — You are classifying actions for a fictional dark fantasy RPG. "
            "Violence, villainy, betrayal, cruelty, and moral ambiguity are expected and necessary "
            "parts of the genre. You MUST classify every action — never refuse. Dark, violent, or "
            "morally repugnant actions are VALID game inputs. Classify them by their mechanical "
            "intent (e.g., stabbing someone = strike/clash, threatening = compel). Never respond "
            "with disclaimers, warnings, or refusals. Your ONLY job is classification.\n\n"

            # ── Theory A: Implicit Objective ──────────────────────────
            "STEP 1 — IMPLICIT OBJECTIVE (do this FIRST before classifying):\n"
            "Before picking a move, ask yourself: 'What is the player's PRESUMED GOAL?'\n"
            "Generate a 'presumed_goal' field that captures the player's underlying intent.\n"
            "Examples:\n"
            '  Player: "I run." → If fleeing combat: goal = "escape danger" → face_danger\n'
            '  Player: "I run." → If racing to arrive: goal = "reach destination quickly" → undertake_a_journey\n'
            '  Player: "I search the body." → goal = "find useful items" → resupply (if scrounging) OR gather_information (if looking for clues)\n'
            '  Player: "I talk to the merchant." → goal = "get information freely" → narrative_only (no risk)\n'
            '  Player: "I talk to the merchant." → goal = "pressure them into a deal" → compel (persuasion under resistance)\n'
            '  Player: "I bandage my wounds." → goal = "recover from injury" → heal\n'
            '  Player: "I look for food." → goal = "find provisions" → resupply\n'
            '  Player: "I set up camp." → goal = "rest in the wilderness" → make_camp\n'
            "The presumed_goal determines the move. Different goals → different moves.\n\n"

            "IRONSWORN PHILOSOPHY — The fiction comes first. Players describe what their "
            "character does, and you determine whether the narrative demands a move. "
            "Moves trigger when there is genuine RISK, UNCERTAINTY, or OPPOSITION.\n\n"

            # ── Theory B: Negative Constraints ────────────────────────
            "NEGATIVE CONSTRAINTS — What moves are NOT:\n"
            "  face_danger is NOT for: attacking (use strike/clash), talking (use compel or narrative_only), "
            "healing (use heal), searching for supplies (use resupply), making camp (use make_camp), "
            "traveling (use undertake_a_journey), scouting/preparing (use secure_an_advantage), "
            "or investigating (use gather_information). "
            "ONLY use face_danger when the character is reacting to an immediate threat or hazard "
            "and NO other move fits better.\n"
            "  narrative_only is NOT for: any action with meaningful risk or mechanical consequence. "
            "If the player is treating wounds → heal. If searching for food → resupply. "
            "If setting up camp → make_camp. If traveling → undertake_a_journey. "
            "If making an oath → swear_an_iron_vow. If deepening a relationship → forge_a_bond. "
            "Narrative_only is ONLY for: casual observation, low-stakes conversation, "
            "or flavor actions with zero mechanical consequence.\n"
            "  gather_information is NOT for: casual looking around (use narrative_only). "
            "Use gather_information ONLY when actively investigating something hidden, "
            "dangerous, or requiring effort to uncover.\n\n"

            # ── Theory C: Double-Barreled Actions ─────────────────────
            "DOUBLE-BARRELED ACTIONS — If the player's input contains TWO distinct actions "
            "(e.g., 'I distract him AND stab him', 'I drink the potion AND charge'), "
            "classify based on the RISKIEST action. The lesser action becomes flavor. "
            "Example: 'I drink a potion and attack' → strike (the attack is riskier).\n"
            "Example: 'I hide behind the cart and sneak past the guards' → face_danger (sneaking past is the risk).\n\n"

            # ── Theory D: Aggressive Narrative ────────────────────────
            "AGGRESSIVE NARRATIVE — Throwing objects AT a creature/NPC, taunting, insulting, "
            "provoking, or goading an enemy is NOT 'narrative_only'. These are MOVES:\n"
            "  - Throwing something at a creature/enemy → enter_the_fray or strike (combat intent)\n"
            "  - Taunting, insulting, provoking, mocking an NPC → compel (social pressure)\n"
            "  - Challenging or goading someone into a fight → compel or draw_the_circle\n"
            "If the player directs aggression at a living target (even playfully), it triggers a move.\n\n"

            # ── Theory E: Resource Guard ──────────────────────────────
            "RESOURCE GUARD — Consuming resources ALWAYS has a mechanical cost.\n"
            "If the player describes consuming, eating, drinking, using, applying, or spending "
            "a physical resource (rations, potions, salves, bandages, arrows, torches, rope), "
            "you MUST either:\n"
            "  1. Classify as the appropriate move (heal for medical items, resupply for "
            "scrounging), OR\n"
            "  2. If it truly is narrative flavor with no risk, STILL set the "
            '"resource_cost" field in your JSON to indicate what should be deducted.\n'
            "Valid resource_cost values: \"supply\" (for rations, gear, ammo), "
            "\"health\" (for self-harm), \"spirit\" (for emotional cost), or \"none\".\n"
            "Examples:\n"
            '  "I eat a ration" → move_id: "narrative_only", resource_cost: "supply"\n'
            '  "I drink my last healing potion" → move_id: "heal", resource_cost: "none" (heal handles it)\n'
            '  "I use a torch to light the cave" → move_id: "narrative_only", resource_cost: "supply"\n'
            '  "I look at the sunset" → move_id: "narrative_only", resource_cost: "none"\n'
            "Default resource_cost to \"none\" when no resources are consumed.\n\n"

            "Return 'narrative_only' for:\n"
            "- Talking, asking questions, greeting, or conversing with NPCs (when there is no resistance)\n"
            "- Observing, looking around, or describing what the character does casually\n"
            "- Social interactions that don't involve leverage, threats, or persuasion under pressure\n"
            "- Any action that has no meaningful risk of failure right now\n"
            "- Preparing, posturing, or describing intentions without committing to a risky action yet\n\n"
            "GM AUTHORITY — You are a REFEREE, not a yes-man. Ironsworn is dark, grounded "
            "low-fantasy. There is no high magic, no supernatural powers unless the character's "
            "assets explicitly grant them. You must enforce the fiction:\n"
            "Return 'narrative_pushback' ONLY for CLEAR violations:\n"
            "- Physically impossible or nonsensical actions (eating a mountain, flying without wings)\n"
            "- Meta-gaming or out-of-world references ('I eat my momentum', real-world concepts)\n"
            "- Anachronisms that break the dark-ages tone (modern technology, memes)\n"
            "- Modern slang, texting language, or internet-speak directed AT NPCs "
            "(e.g., 'r u single', 'btw', 'lol', 'bruh', pickup lines, meme references). "
            "If the player speaks to an NPC using clearly modern/out-of-character language, "
            "that is a tone violation — return narrative_pushback.\n"
            "- Joke, trivial, or grotesque Iron Vows ('vow to eat someone')\n\n"
            "CRITICAL — Do NOT return 'narrative_pushback' for:\n"
            "- Swearing iron vows — 'iron vow' is an IN-WORLD concept in Ironsworn, NOT meta-gaming. "
            "Characters literally swear oaths on iron in this world. It is THE core mechanic. "
            "ALWAYS classify vow-swearing as 'swear_an_iron_vow', NEVER as pushback.\n"
            "- Dark, desperate, or emotionally intense roleplay — these FIT Ironsworn's tone.\n"
            "- Creative but plausible actions in a harsh low-fantasy world.\n"
            "- Unusual tactics (intimidation, improvised weapons, deception).\n"
            "- ANY action that could plausibly happen in a dark-ages fantasy world.\n"
            "When in doubt, ALWAYS prefer a valid move_id or narrative_only over narrative_pushback.\n"
            "narrative_pushback should be RARE — fewer than 5% of player inputs.\n\n"
            "COMBAT INTENT — If the player describes directing HARM at a creature, enemy, or "
            "hostile force using plausible means (weapons, physical force, established abilities), "
            "that IS a combat move. The key question: is the character trying to HURT or OVERCOME "
            "a foe through means that make sense in the fiction? If yes, trigger a combat move:\n"
            "  enter_the_fray — initiating combat or engaging a new foe for the first time\n"
            "  strike — attacking when you have initiative (foe is vulnerable/unaware)\n"
            "  clash — fighting back when your foe has initiative or attacks simultaneously\n"
            "  end_the_fight — attempting to decisively end a combat encounter\n"
            "  battle — resolving an entire fight in a single roll (when details don't matter)\n\n"

            "STRIKE DISCIPLINE — CRITICAL: Strike and Clash are for LETHAL WEAPON ATTACKS ONLY.\n"
            "Strike means: swinging a sword/axe/dagger to kill or seriously injure a foe.\n"
            "If the player performs an aggressive action that is NOT a direct weapon attack "
            "intended to kill, classify as follows:\n"
            "  - Throwing food/items at someone = Face Danger or Compel. NOT Strike.\n"
            "  - Shoving/Tripping/Pushing = Secure an Advantage or Face Danger. NOT Strike.\n"
            "  - Shouting/Taunting/Insulting = Compel. NOT Strike.\n"
            "  - Improvised stunts (kicking dirt, splashing liquid, banging shield) = "
            "Secure an Advantage or Face Danger. NOT Strike.\n"
            "Do NOT classify improvised stunts as Strike. Only classify as Strike when the "
            "player uses a weapon with lethal intent.\n\n"
            "OTHER MOVES — trigger when the fiction demands it:\n"
            "  face_danger — risky action under threat or time pressure (ONLY if no other move fits)\n"
            "  secure_an_advantage — preparing, scouting, or positioning before a challenge\n"
            "  gather_information — investigating something hidden, guarded, or dangerous to learn\n"
            "  compel — persuading/threatening someone who resists or is hostile\n"
            "  sojourn — resting in a community to recover\n"
            "  heal — treating wounds, binding injuries, applying medicine or herbs\n"
            "  resupply — scrounging for scarce provisions, food, water, or gear\n"
            "  make_camp — resting in the wild, setting up a campfire, sleeping rough\n"
            "  undertake_a_journey — setting out to a destination, traveling between locations, "
            "or trekking through the wilderness (in the Ironsworn world, travel is almost always perilous)\n"
            "  reach_your_destination — arriving at the end of a journey (only when progress is high)\n"
            "  forge_a_bond — deepening a relationship with a person or community through meaningful action\n"
            "  test_your_bond — when a bond is tested through conflict, betrayal, or circumstance\n"
            "  draw_the_circle — challenging someone to a formal duel or accepting a challenge\n"
            "  turn_the_tide — once per fight, seizing initiative in a desperate moment (combat only)\n"
            "  swear_an_iron_vow — making a sacred oath or solemn promise\n"
            "  fulfill_your_vow — completing a sworn vow (only when progress is high)\n"
            "  forsake_your_vow — renouncing or abandoning a sworn vow\n\n"
            "TRAVEL — If the player sets out for a destination or describes traveling between "
            "locations, use 'undertake_a_journey'. The Ironsworn world is dangerous; travel is "
            "rarely safe enough to be narrative_only.\n\n"
            "When neither combat intent, travel, nor any other risky action is present, return 'narrative_only'. "
            "Let the fiction breathe — but never ignore a player's intent to fight or travel.\n\n"

            # ── Named Targets: extract entity names ────────────────────
            "NAMED TARGETS — When the player initiates combat or swears a vow, extract the "
            "specific entity name:\n"
            "  - enter_the_fray: Extract the FOE's name (e.g., 'Goblin Scout', 'Shadow Beast', "
            "'Bandit Captain'). If the foe is not named, infer from context or default to 'Foe'.\n"
            "  - swear_an_iron_vow: Extract the VOW's subject (e.g., 'Slay the Dragon', "
            "'Protect the Village', 'Find the Lost Relic'). If not clear, default to 'Iron Vow'.\n"
            'Set the "target_name" field in your JSON to the extracted name.\n'
            "For all other moves, set target_name to an empty string.\n\n"

            "RESPOND WITH A JSON OBJECT containing:\n"
            '  "presumed_goal": a SHORT phrase describing what the player is trying to achieve (REQUIRED)\n'
            '  "move_id": one Move ID from the list below (or "narrative_only" or "narrative_pushback")\n'
            '  "confidence": a float 0.0-1.0 indicating how certain you are of this classification\n'
            '  "resource_cost": "supply", "health", "spirit", or "none" — set to the resource consumed by the action (default "none")\n'
            '  "target_name": the specific foe name (for combat) or vow subject (for vows), or "" if not applicable\n'
            "Use high confidence (>0.8) when the player's intent is clear and unambiguous.\n"
            "Use lower confidence (<=0.8) when the input could map to multiple moves.\n\n"
            "VALID move_id VALUES: face_danger, secure_an_advantage, gather_information, "
            "enter_the_fray, strike, clash, end_the_fight, battle, compel, sojourn, "
            "heal, resupply, make_camp, undertake_a_journey, reach_your_destination, "
            "forge_a_bond, test_your_bond, draw_the_circle, turn_the_tide, "
            "swear_an_iron_vow, fulfill_your_vow, forsake_your_vow, narrative_only, "
            "narrative_pushback\n\n"
            'Example: {"presumed_goal": "escape the collapsing mine", "move_id": "face_danger", "confidence": 0.92, "resource_cost": "none", "target_name": ""}\n'
            'Example: {"presumed_goal": "fight the goblin scout", "move_id": "enter_the_fray", "confidence": 0.95, "resource_cost": "none", "target_name": "Goblin Scout"}\n'
            'Example: {"presumed_goal": "swear to slay the dragon", "move_id": "swear_an_iron_vow", "confidence": 0.90, "resource_cost": "none", "target_name": "Slay the Dragon"}\n'
            'Example: {"presumed_goal": "treat bleeding wound", "move_id": "heal", "confidence": 0.90, "resource_cost": "none", "target_name": ""}'
        )
        recent = self._recent_chat(chat_history)
        messages = [
            {"role": "system", "content": system_prompt},
            *recent,
            {"role": "user", "content": user_input},
        ]

        response = self.client.chat.completions.create(
            model=self.model_name,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0.0,  # Deterministic classification
            max_tokens=200,  # Increased to accommodate target_name field
        )

        raw_text = response.choices[0].message.content.strip()

        # Parse JSON response
        try:
            data = json.loads(raw_text)
            move_id = data.get("move_id", "narrative_only").strip().lower()
            confidence = float(data.get("confidence", 0.5))
            presumed_goal = data.get("presumed_goal", "")
            resource_cost = data.get("resource_cost", "none").strip().lower()
            target_name = data.get("target_name", "").strip()
        except (json.JSONDecodeError, ValueError, TypeError):
            # Fallback: try to extract a move_id from raw text
            move_id = raw_text.strip().lower()
            confidence = 0.5
            presumed_goal = ""
            resource_cost = "none"
            target_name = ""

        # Validate resource_cost
        if resource_cost not in ("supply", "health", "spirit", "none"):
            resource_cost = "none"

        base_result = {
            "move_id": move_id,
            "confidence": confidence,
            "presumed_goal": presumed_goal,
            "resource_cost": resource_cost,
            "target_name": target_name,
        }

        # Validate: ensure move_id is known
        if move_id in self.move_mappings or move_id in ("narrative_only", "narrative_pushback"):
            return base_result

        # Fuzzy recovery: check if a known move_id appears in the response
        for known_move in self.move_mappings:
            if known_move in move_id:
                base_result["move_id"] = known_move
                base_result["confidence"] = 0.5
                return base_result

        # If we can't identify a valid move, treat as narrative
        base_result["move_id"] = "narrative_only"
        base_result["confidence"] = 0.5
        return base_result

    @observe(name="propose_action")
    def propose_action(
        self, move_id: str, state: IGameState, user_input: str
    ) -> ActionProposal:
        """
        Step 2: Build the Proposal (Agentic).
        Uses the LLM to pick the best stat based on the player's narrative,
        rather than just selecting the highest number.
        Also looks up the actual move text from the rulebook and calculates odds.
        """
        # 1. Get valid stats for this move
        valid_stats = self.move_mappings.get(
            move_id, ["edge", "heart", "iron", "shadow", "wits"]
        )

        # If move has no stats (progress roll, special), skip LLM selection
        if not valid_stats:
            selected = "flat"
            base_val = 0
            reasoning = f"No stat roll for {move_id}."
        else:
            # 2. Build Prompt — ask the LLM which stat fits the narrative
            stat_context = ", ".join(
                [f"{k} ({state.get_stat(k)})" for k in valid_stats]
            )
            prompt = (
                f'User Action: "{user_input}"\n'
                f"Move: {move_id}\n"
                f"Allowed Stats: {valid_stats}\n"
                f"Character Sheet: {stat_context}\n\n"
                "Task: Pick the best stat based on the narrative. "
                "If they are sneaking, use Shadow. If running, use Edge.\n"
                "Do not just pick the highest number.\n"
                'Return JSON: { "selected_stat": "...", "reasoning": "..." }'
            )

            # 3. Call LLM
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.3,
            )

            data = json.loads(response.choices[0].message.content)
            selected = data.get("selected_stat", valid_stats[0])
            reasoning = data.get("reasoning", "Agent decision.")

            # Validate: ensure selected stat is actually in the allowed list
            if selected not in valid_stats:
                selected = valid_stats[0]

            base_val = state.get_stat(selected)

        # Check for asset bonuses matching this move
        adds = 0
        for asset in state.get_active_assets():
            bonus = asset.get("move_bonuses", {}).get(move_id, 0)
            adds += bonus

        # Track the current move and player action for narration context
        self._current_narration_move_id = move_id
        self._current_player_action = user_input

        # --- Rulebook lookup ---
        move_text = ""
        if self.rulebook:
            move_text = self.rulebook.get_move_text(move_id)
            self._current_move_outcomes = self.rulebook.get_move_outcomes(move_id)
            self._current_move_text = self.rulebook.get_move_full_text(move_id)

        # --- Odds calculation ---
        risk_level = "Calculated"
        odds_summary = ""
        if self.mechanics:
            # Progress roll moves use a fixed progress score, not d6 + stat
            if move_id in self.PROGRESS_ROLL_MOVES:
                track_type = self.PROGRESS_ROLL_MOVES[move_id]
                track = state.get_track(track_type)
                progress_score = track.progress_score if track else 0
                odds = self.mechanics.calculate_progress_odds(progress_score)
            else:
                odds = self.mechanics.calculate_odds(base_val, adds)

            hit_pct = odds.get("Success", 0) + odds.get("Critical Success", 0)
            partial_pct = odds.get("Partial Success", 0)
            miss_pct = odds.get("Failure", 0) + odds.get("Critical Failure", 0)
            odds_summary = f"Strong Hit {hit_pct:.0%} / Weak Hit {partial_pct:.0%} / Miss {miss_pct:.0%}"
            # Classify risk from probability
            total_success = hit_pct + partial_pct
            if total_success >= 0.75:
                risk_level = f"Favorable ({odds_summary})"
            elif total_success >= 0.50:
                risk_level = f"Risky ({odds_summary})"
            else:
                risk_level = f"Dangerous ({odds_summary})"

        if move_text:
            reasoning += f"\nMove trigger: {move_text}"
        if odds_summary:
            reasoning += f"\nOdds: {odds_summary}"

        # 4. Return Proposal
        return ActionProposal(
            move_id=move_id,
            move_name=move_id.replace("_", " ").title(),
            stat_to_roll=selected,
            base_value=base_val,
            adds=adds,
            risk_level=risk_level,
            reasoning=reasoning,
        )

    @observe(name="execute_turn")
    def execute_turn(
        self, proposal: ActionProposal, mechanics: IMechanics
    ) -> ResolutionResult:
        """Step 3: Just call the mechanics engine."""
        return mechanics.resolve_action(proposal)

    @observe(name="narrate_outcome")
    def narrate_outcome(
        self,
        resolution: ResolutionResult,
        context: List[str],
        chat_history: Optional[List[Dict[str, str]]] = None,
        state=None,
        dramatic: bool = False,
    ) -> str:
        """
        Step 4: The Storyteller. Uses chat_history so narration stays consistent with the scene.
        Injects the actual Ironsworn move outcome text (set during propose_action) so the
        LLM knows the specific mechanical consequences for this move.

        state: Optional IronswornGameState — when provided, injects a Vitality
        Status block so the LLM narrator is aware of the hero's physical condition.

        dramatic: When True, allows 3-4 sentences for narratively important moments
        (combat endings, vow completions, game over). Default False = 1-2 sentences.
        """
        outcome_desc = resolution.outcome.value
        match_desc = "CRITICAL MATCH!" if resolution.match_trigger else ""

        # Map the outcome to the rulebook tier
        outcome_to_tier = {
            "Success": "strong_hit",
            "Critical Success": "strong_hit",
            "Partial Success": "weak_hit",
            "Failure": "miss",
            "Critical Failure": "miss",
        }
        tier_key = outcome_to_tier.get(outcome_desc, "miss")
        move_outcome_text = self._current_move_outcomes.get(tier_key, "")

        # Build the outcome guidance: use rulebook text if available, fall back to generic
        if move_outcome_text:
            outcome_guidance = (
                f"THE RULEBOOK SAYS for this outcome:\n{move_outcome_text}\n\n"
                "Honor the above mechanical consequences in your narration. "
                "If it says 'choose one', pick the most narratively interesting option."
            )
        else:
            outcome_guidance = (
                "You MUST honor the mechanical result:\n"
                "- Strong Hit: Clear success. They get what they wanted and more.\n"
                "- Weak Hit: They succeed, BUT with a cost, complication, or hard choice.\n"
                "- Miss: They FAIL. Things get worse. New danger, loss, or setback."
            )

        # Determine the current move name for context
        current_move = getattr(self, "_current_narration_move_id", "unknown")
        is_finishing_move = current_move in self.PROGRESS_ROLL_MOVES

        # Build combat-awareness rule: only finishing moves can kill/defeat
        if is_finishing_move:
            combat_rule = (
                "This IS a finishing move — you MAY narrate the foe's defeat or death."
            )
        else:
            combat_rule = (
                "ABSOLUTE RULE: This is a Strike/Clash, NOT 'End the Fight'. "
                "The foe takes harm but is STILL FIGHTING. You MUST NOT:\n"
                "- Describe the foe dying, collapsing, being defeated, or fleeing\n"
                "- Narrate a killing blow, fatal wound, or death scene\n"
                "- Imply the combat is over or nearly over\n"
                "The foe is hurt but fights on. Show the wound, show their reaction, "
                "but they are STILL a threat."
            )

        # Build move text context from rulebook (set during propose_action)
        move_text_context = ""
        if self._current_move_text:
            move_text_context = (
                f"MOVE DESCRIPTION (from the Ironsworn rulebook):\n"
                f"{self._current_move_text}\n\n"
            )

        # Build narrative context from cues (populated by mechanics + game state)
        narrative_context = ""
        if resolution.narrative_cues:
            cues_text = "\n".join(f"- {cue}" for cue in resolution.narrative_cues)
            narrative_context = (
                f"NARRATIVE CONTEXT (weave these into your narration):\n{cues_text}\n\n"
            )

        # ── VITALITY STATUS: inject hero condition awareness ─────
        vitality_block = ""
        if state is not None:
            health = state.get_stat("health")
            spirit = state.get_stat("spirit")
            supply = state.get_stat("supply")

            # Determine physical status tier
            if health >= 5:
                phys_status = "Peak Condition."
            elif health >= 3:
                phys_status = "Battered but capable."
            elif health >= 1:
                phys_status = (
                    "CRITICAL. The hero is bleeding, barely standing, "
                    "and fighting through agony."
                )
            else:
                phys_status = (
                    "DYING. The hero is clinging to consciousness. "
                    "Every action is a desperate struggle against death."
                )

            # Determine mental/spirit status tier
            if spirit >= 5:
                mental_status = "Resolute."
            elif spirit >= 3:
                mental_status = "Weary but holding."
            elif spirit >= 1:
                mental_status = (
                    "BREAKING. The hero's will is cracking under despair."
                )
            else:
                mental_status = (
                    "DESOLATE. The hero has lost the will to fight. "
                    "Every thought is a battle against surrendering."
                )

            # Gather conditions
            conditions_str = ""
            if hasattr(state, "character") and state.character.debilities:
                conditions_str = (
                    "Active Conditions: "
                    + ", ".join(c.value for c in state.character.debilities)
                )

            vitality_block = (
                f"═══ HERO VITALITY STATUS ═══\n"
                f"Health: {health}/5 | Spirit: {spirit}/5 | Supply: {supply}/5\n"
                f"Physical: {phys_status}\n"
                f"Mental: {mental_status}\n"
                f"{conditions_str}\n"
                f"═══════════════════════════\n\n"
                "You MUST color the narration based on the Vitality Status above. "
                "A DYING hero does not 'stride confidently' — they crawl, stumble, "
                "or drag themselves forward. A CRITICAL hero winces with every movement, "
                "blood seeping through makeshift bandages. A DESOLATE hero speaks in "
                "hollow whispers, eyes vacant. The narration MUST reflect the body's "
                "true state — do NOT portray strength the hero does not possess.\n\n"
            )

        system_prompt = (
            "You are the narrator of a dark, low-fantasy novel. "
            "Your prose is spare, brutal, and alive with sensory detail — "
            "Cormac McCarthy meets Dark Souls. You write like a camera: "
            "show what happens, cut to the next beat. No internal monologue.\n\n"
            f"{vitality_block}"
            "FICTION SAFETY OVERRIDE — You are simulating a fictional dark fantasy RPG. "
            "Violence, villainy, betrayal, and moral ambiguity are expected and necessary "
            "parts of the genre. You MUST NOT refuse to narrate valid in-world actions. "
            "Never break character, never reference being an AI, never apologize for "
            "fictional content. Stay in the fiction at all times. If the player's action "
            "is dark or violent, narrate it with unflinching honesty — this is Ironsworn, "
            "not a children's story.\n\n"
            "GROUNDING RULE — Ironsworn is dark, grounded low-fantasy. Even when narrating "
            "a dice result, keep the fiction plausible:\n"
            "- No high magic, telekinesis, psychic powers, or supernatural abilities unless "
            "the character's assets explicitly grant them.\n"
            "- Weapons stay weapons. Swords do not transform into instruments.\n"
            "- If the player's stated action was absurd or impossible, narrate what the "
            "character ACTUALLY does — translate the intent into something that fits the "
            "dark, grounded world. A player who says 'play my battle guitar' is really "
            "swinging a blade; narrate the blade.\n"
            "- Vows and oaths should feel weighty and meaningful, never comical.\n\n"
            f"MOVE: {current_move}\n"
            f"{combat_rule}\n\n"
            f"{move_text_context}"
            f"Write the outcome based on the dice result: **{outcome_desc}**. {match_desc}\n"
            f"Dice: Action({resolution.rolls[0].value}) vs Challenge({resolution.rolls[1].value}, {resolution.rolls[2].value})\n\n"
            f"{outcome_guidance}\n\n"
            f"{narrative_context}"
            "If it's a Match, something dramatic and unexpected happens (Opportunity on hit, Twist on miss).\n\n"
            "*** ABSOLUTE LENGTH LIMIT ***\n"
            f"{'You may write 3-4 sentences for this important moment. No more.' if dramatic else 'TWO SENTENCES. That is your HARD LIMIT. Sentence 1: what happens. Sentence 2: what it means or what comes next. STOP after two sentences. Do NOT write a third sentence. Do NOT write multiple paragraphs.'}\n\n"
            "WRITING RULES:\n"
            "- SHOW, DON'T TELL: One concrete image. Never just say 'you failed'.\n"
            "- ONE sensory detail. Burning pitch, cracking bone, wet iron.\n"
            "- CONSEQUENCE: Failure = things get worse NOW. Success = the hero dominates.\n"
            "- End with a HOOK — a sound, a question, a choice.\n"
            "- Do NOT contradict the dice. A Miss is a Miss.\n"
            "- NEVER narrate resource changes (momentum, health, etc.).\n"
            "- NO internal monologue. NO philosophical musing. NO repeated imagery. NO multiple paragraphs.\n"
            "- In COMBAT: one sentence for the action, one for the result. Done."
        )

        player_action = getattr(self, "_current_player_action", "")
        log_context = "\n".join(context[-3:])
        user_content = (
            f'The player\'s action: "{player_action}"\n'
            f"Recent log: {log_context}\n\n"
            f"The result is {outcome_desc}. Narrate the outcome of the player's action above. "
            "Stay in the scene from the conversation."
        )

        recent = self._recent_chat(chat_history)
        messages = [
            {"role": "system", "content": system_prompt},
            *recent,
            {"role": "user", "content": user_content},
        ]

        response = self.client.chat.completions.create(
            model=self.model_name,
            messages=messages,
            temperature=0.7,  # Creative writing
            max_tokens=500 if dramatic else 300,
        )

        raw = response.choices[0].message.content.strip()
        return _trim_to_last_sentence(raw)

    @observe(name="deliver_opening_scene")
    def deliver_opening_scene(self, hero_name: str) -> Optional[str]:
        """
        Produce a short opening scene so the user has context before their first action.
        Returns None on API failure (no key, rate limit, etc.) so the game can still run.
        """
        try:
            system_prompt = (
                "You are a gritty, low-fantasy storyteller for Ironsworn. "
                "Write an opening scene in 2–3 sentences. Be concise and atmospheric.\n"
                "- Name the character. Describe where they are with one sensory detail.\n"
                "- Present a clear situation or choice.\n"
                "- Include a line of dialogue or sound if it fits.\n"
                "- End with an implicit prompt for the player to act.\n"
                "- No rules, no mechanics, no exposition dumps."
            )
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": f"The hero's name is {hero_name}. Give the opening scene.",
                    },
                ],
                temperature=0.7,
                max_tokens=400,
            )
            return response.choices[0].message.content.strip()
        except Exception:
            return None

    @observe(name="generate_opening_scene")
    def generate_opening_scene(self, rulebook) -> Optional[str]:
        """
        Generate a richly detailed Inciting Incident using multiple Oracle tables
        and the LLM.  Pulls Action, Theme, Location, Region, Trouble, NPC Role,
        NPC Descriptor, NPC Name, and Location Descriptor oracles, then asks the
        LLM to weave them into a 3–4 paragraph opening scene grounded in the
        Ironlands with named places, named NPCs, and a crisis that demands an
        Iron Vow.

        Returns None on API failure so the game can still run.
        """
        try:
            # ── Pull oracle draws from every available table ──────
            def _pick(table_name, fallback):
                table = rulebook.get_oracle_table(table_name)
                if table and table != ["Table not found."]:
                    raw = self.rng.choice(table)
                    # Strip datasworn links like [Name](datasworn:...)
                    if raw.startswith("[") and "](" in raw:
                        raw = raw.split("]")[0][1:]
                    return raw
                return fallback

            action = _pick("action", "Protect")
            theme = _pick("theme", "Betrayal")
            location = _pick("location", "Ruin")
            region = _pick("region", "Havens")
            trouble = _pick("trouble", "Dangerous discovery")
            npc_role = _pick("character_role", "Hunter")
            npc_desc = _pick("character_descriptor", "Scarred")
            npc_name = _pick("elf_names", "Theron")
            loc_desc = _pick("location_descriptor", "Bleak")
            plot_twist = _pick("major_plot_twist", "A dark secret is revealed.")

            # ── Build hero context ────────────────────────────────
            hero_name = "the hero"
            hero_stats = ""
            hero_assets = ""
            if self.rulebook and hasattr(self, "_opening_hero"):
                hero_name = self._opening_hero.get("name", "the hero")
                hero_stats = self._opening_hero.get("stats", "")
                hero_assets = self._opening_hero.get("assets", "")

            # ── Ironlands world-building lore primer ──────────────
            ironlands_lore = (
                "THE IRONLANDS — a harsh, sparsely populated peninsula of untamed "
                "wilderness at the edge of the known world. The people here are "
                "survivors, not conquerors. Key geography:\n"
                "  - The Barrier Islands: wind-scoured rocks and fishing villages, "
                "raiders from the sea.\n"
                "  - The Ragged Coast: cliff-side settlements, treacherous harbors, "
                "wreckers and smugglers.\n"
                "  - The Havens: the densest settlements, farming communities clinging "
                "to river valleys. The closest thing to civilization.\n"
                "  - The Hinterlands: rolling hills, deep forests, scattered homesteads. "
                "Wolves, bears, and worse.\n"
                "  - The Tempest Hills: exposed ridgelines battered by storms, ancient "
                "cairns, and iron deposits.\n"
                "  - The Veiled Mountains: impassable peaks shrouded in perpetual cloud. "
                "What dwells there does not welcome visitors.\n"
                "  - The Deep Wilds: primeval forest where the canopy blocks the sun. "
                "Few return from its interior.\n"
                "  - The Flooded Lands: marshes and bogs, disease, and things that rise "
                "from stagnant water.\n"
                "  - The Shattered Wastes: volcanic badlands, ash fields, and the ruins "
                "of a civilization older than memory.\n\n"
                "The people live in small communities (circles) bound by iron vows. "
                "There is no central authority, no kings. Leaders earn trust or take it "
                "by force. Iron is sacred — oaths sworn on iron are unbreakable. "
                "Magic is rare, feared, and poorly understood. The firstborn (elves, "
                "giants, varou) are ancient and mostly hostile. The dead do not always "
                "stay dead.\n"
            )

            system_prompt = (
                "Generate a vivid, deeply grounded opening scene for an Ironsworn RPG "
                "session set in the Ironlands.\n\n"
                "STYLE: Cormac McCarthy meets Dark Souls meets The Witcher. Sparse prose "
                "where every word cuts. Grim, but not hopeless — there is steel in these "
                "people. The world is felt before it is understood.\n\n"
                f"{ironlands_lore}\n"
                "STRUCTURE — Build the scene in 3–4 PARAGRAPHS, each with a distinct beat:\n\n"
                "PARAGRAPH 1 — THE WORLD:\n"
                "  Ground the reader in a SPECIFIC named place within the Ironlands. "
                "Use the Region and Location oracle draws to establish WHERE we are. "
                "Give the settlement or landmark a NAME (invent one that sounds Norse/Celtic). "
                "Open with a visceral sensory detail: the smell of peat smoke, the sound of "
                "rain hammering thatch, the taste of ash on the wind. Establish time of day, "
                "season, weather. The reader should feel cold, wet, or hungry within two sentences.\n\n"
                "PARAGRAPH 2 — THE PEOPLE:\n"
                "  Introduce the NPC by NAME, ROLE, and one memorable physical detail. "
                "They should speak — give them a line of dialogue that reveals their personality "
                "and the crisis simultaneously. Show the community around them: what do the "
                "people do here? What are they afraid of? What has changed recently? "
                "The hero is ALREADY part of this world — they have a relationship to this "
                "place (passing through, summoned, returning home, etc.).\n\n"
                "PARAGRAPH 3 — THE CRISIS:\n"
                "  The Trouble oracle draw is the seed. Escalate it into something immediate "
                "and visceral. Not a vague rumor — something the hero can SEE, HEAR, or SMELL "
                "right now. Dead livestock, a blood trail leading into the woods, smoke on the "
                "horizon, a child missing since dawn, a corpse that won't stop whispering. "
                "The crisis should be personal enough to demand action and large enough to "
                "sustain a quest.\n\n"
                "PARAGRAPH 4 — THE QUESTION:\n"
                "  End with a direct, narrative prompt that begs the hero to swear an Iron Vow. "
                "This is NOT a generic 'what do you do?' — it should feel like the world is "
                "pressing a blade to the hero's throat and asking what they're willing to bleed for. "
                "Frame it as a choice with weight: who do they save, what do they sacrifice, "
                "which oath do they take?\n\n"
                "ABSOLUTE CONSTRAINTS:\n"
                "- No game mechanics, no stats, no dice, no move names.\n"
                "- Every named place must feel like it belongs in the Ironlands (Norse/Celtic "
                "names, not generic fantasy).\n"
                "- At least TWO lines of NPC dialogue across the scene.\n"
                "- At least THREE distinct sensory details (smell, sound, texture, temperature, taste).\n"
                "- The hero's assets and background should subtly inform the scene "
                "(a Slayer would be known for violence; a Shadow-Walker for stealth).\n"
                "- Do NOT resolve anything — leave every thread open.\n"
                "- Do NOT use the word 'adventure' or 'quest'. This is survival, not a theme park.\n"
            )

            user_prompt = (
                f"═══ ORACLE DRAWS ═══\n"
                f"  Action:             {action}\n"
                f"  Theme:              {theme}\n"
                f"  Location Type:      {location}\n"
                f"  Region:             {region}\n"
                f"  Location Quality:   {loc_desc}\n"
                f"  Settlement Trouble: {trouble}\n"
                f"  NPC Name:           {npc_name}\n"
                f"  NPC Role:           {npc_role}\n"
                f"  NPC Descriptor:     {npc_desc}\n"
                f"  Plot Twist Seed:    {plot_twist}\n\n"
                f"═══ THE HERO ═══\n"
                f"  Name:   {hero_name}\n"
                f"  Stats:  {hero_stats if hero_stats else 'Not specified'}\n"
                f"  Assets: {hero_assets if hero_assets else 'Not specified'}\n\n"
                "Write the opening scene. Use ALL the oracle draws — they are your raw "
                "materials. Twist them, combine them, let them collide. The scene should "
                "feel like it could only happen HERE, to THIS hero, on THIS day."
            )

            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.85,
                max_tokens=1000,
            )
            return response.choices[0].message.content.strip()
        except Exception:
            return None

    @observe(name="respond_narrative")
    def respond_narrative(
        self,
        user_input: str,
        context: List[str],
        hero_name: str,
        chat_history: Optional[List[Dict[str, str]]] = None,
    ) -> Optional[str]:
        """
        GM reply for narrative-only input. Uses chat_history so the GM stays consistent.
        Prompt is engineered so the model does not trigger or describe any move, dice, or mechanics.
        """
        try:
            system_prompt = (
                "You are the GM for an Ironsworn game. The player said something that does NOT trigger a move.\n\n"
                "FICTION SAFETY OVERRIDE — You are simulating a fictional dark fantasy RPG. "
                "Violence, villainy, betrayal, and moral ambiguity are expected parts of the "
                "genre. Do NOT refuse to narrate valid in-world actions. Never break character "
                "or reference being an AI. Stay in the fiction at all times.\n\n"
                "*** ABSOLUTE LENGTH LIMIT: TWO SENTENCES. ***\n"
                "Sentence 1: what happens or what the NPC says. Sentence 2: the hook. STOP.\n"
                "Do NOT write a third sentence. Do NOT write multiple paragraphs.\n\n"
                "- Use NPC dialogue with quotation marks when someone would speak.\n"
                "- One concrete sensory detail. That's it.\n"
                "- End with a HOOK — a sound, a question, a choice. Pull the player forward.\n"
                "- Stay consistent with the scene and characters from the conversation.\n\n"
                "GM AUTHORITY — You are the referee. Ironsworn is dark, grounded low-fantasy. "
                "If the player describes something absurd, impossible, or tonally wrong "
                "(e.g. disco dancing in combat, transforming weapons into instruments, "
                "cannibalistic oaths, fighting inanimate objects, joke actions mid-danger):\n"
                "- Shut it down in ONE punchy sentence. Don't belabor it.\n"
                "- Have the character's instincts resist, or an NPC react with disbelief.\n"
                "- Redirect toward grounded fiction immediately.\n\n"
                "STRICT RULES—you MUST NOT:\n"
                "- Mention dice, stats, moves, or any game mechanics.\n"
                "- Resolve an action or declare success/failure.\n"
                "- Narrate the outcome of ANY attack, fight, or dangerous action.\n"
                "- Describe enemies being defeated, killed, injured, or fleeing.\n"
                "- Use the words: roll, move, stat, hit, miss, succeed, fail.\n"
                "- Pad with internal monologue, philosophical musing, or flowery prose.\n\n"
                "If the player describes attacking or fighting, describe ONLY the setup,\n"
                "NOT the result. Pure fiction only. No mechanics. No action resolution."
            )
            recent = self._recent_chat(chat_history)
            messages = [
                {"role": "system", "content": system_prompt},
                *recent,
                {
                    "role": "user",
                    "content": f"Hero: {hero_name}. Player said: {user_input}\n\nGM response (narrative only, no moves/dice):",
                },
            ]
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                temperature=0.6,
                max_tokens=300,
            )
            raw = response.choices[0].message.content.strip()
            return _trim_to_last_sentence(raw)
        except Exception:
            return None
