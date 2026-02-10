import os
import json
import random
from typing import Any, List, Optional, Dict
from langfuse.openai import OpenAI
from langfuse import observe

# Import our Architecture
from core_architecture import (
    IGameMaster,
    IRulebook,
    IMechanics,
    IGameState,
    ActionProposal,
    ResolutionResult,
)

# Max conversation turns to include in API context (avoid token overflow)
MAX_CHAT_MESSAGES = 20


class IronswornGMAgent(IGameMaster):
    def __init__(self, model_name="gpt-4o", rulebook=None, mechanics=None):
        self.client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        self.model_name = model_name
        self.rulebook = rulebook  # IRulebook — for move text and outcomes
        self.mechanics = mechanics  # IMechanics — for calculate_odds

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
        Returns dict: {"move_id": str, "confidence": float}
        """
        system_prompt = (
            "You are an expert Referee for the Ironsworn RPG. "
            "Classify the player's input as EITHER a canonical Move ID OR 'narrative_only'.\n\n"
            "IRONSWORN PHILOSOPHY — The fiction comes first. Players describe what their "
            "character does, and you determine whether the narrative demands a move. "
            "Most social, exploratory, and low-stakes actions are 'narrative_only'. "
            "Moves trigger ONLY when there is genuine RISK, UNCERTAINTY, or OPPOSITION.\n\n"
            "Return 'narrative_only' for:\n"
            "- Talking, asking questions, greeting, or conversing with NPCs\n"
            "- Observing, looking around, or describing what the character does casually\n"
            "- Social interactions that don't involve leverage, threats, or persuasion under pressure\n"
            "- Any action that has no meaningful risk of failure right now\n"
            "- Asking NPCs for information when they are willing to share freely\n"
            "- Preparing, posturing, or describing intentions without committing to a risky action yet\n\n"
            "GM AUTHORITY — You are a REFEREE, not a yes-man. Ironsworn is dark, grounded "
            "low-fantasy. There is no high magic, no supernatural powers unless the character's "
            "assets explicitly grant them. You must enforce the fiction:\n"
            "Return 'narrative_pushback' for:\n"
            "- Physically impossible or nonsensical actions (eating a person, fighting water, "
            "turning a sword into a guitar, flying without wings)\n"
            "- Meta-gaming or out-of-world references (talking about dice, stats, game mechanics, "
            "or real-world concepts like 'I eat my momentum', 'I fail all my rolls')\n"
            "- Anachronisms that break the dark-ages tone (modern technology, drugs, memes)\n"
            "- Joke, trivial, or grotesque Iron Vows ('vow to eat someone', 'vow to have babies')\n"
            "Do NOT return 'narrative_pushback' for:\n"
            "- Dark, desperate, or emotionally intense roleplay (fighting madness, clinging to "
            "sanity, confronting despair) — these FIT Ironsworn's tone. Classify them normally.\n"
            "- Creative but plausible actions in a harsh low-fantasy world.\n"
            "- Unusual tactics that could work (intimidation, improvised weapons, deception).\n"
            "When in doubt between narrative_only and narrative_pushback, prefer narrative_only.\n\n"
            "COMBAT INTENT — If the player describes directing HARM at a creature, enemy, or "
            "hostile force using plausible means (weapons, physical force, established abilities), "
            "that IS a combat move. The key question: is the character trying to HURT or OVERCOME "
            "a foe through means that make sense in the fiction? If yes, trigger a combat move:\n"
            "  enter_the_fray — initiating combat or engaging a new foe for the first time\n"
            "  strike — attacking when you have initiative (foe is vulnerable/unaware)\n"
            "  clash — fighting back when your foe has initiative or attacks simultaneously\n"
            "  end_the_fight — attempting to decisively end a combat encounter\n"
            "  battle — resolving an entire fight in a single roll (when details don't matter)\n\n"
            "OTHER MOVES — trigger when the fiction demands it:\n"
            "  face_danger — risky action under threat or time pressure\n"
            "  secure_an_advantage — preparing or positioning before a challenge\n"
            "  gather_information — investigating something hidden, guarded, or dangerous to learn\n"
            "  compel — persuading/threatening someone who resists or is hostile\n"
            "  sojourn — resting in a community to recover\n"
            "  heal — treating serious wounds\n"
            "  resupply — scrounging for scarce provisions\n"
            "  make_camp — resting in the wild\n"
            "  undertake_a_journey — setting out to a destination, traveling between locations, "
            "or trekking through the wilderness (in the Ironsworn world, travel is almost always perilous)\n"
            "  reach_your_destination — arriving at the end of a journey (only when progress is high)\n"
            "  forge_a_bond — deepening a relationship with a person or community\n"
            "  test_your_bond — when a bond is tested through conflict, betrayal, or circumstance\n"
            "  draw_the_circle — challenging someone to a formal duel or accepting a challenge\n"
            "  turn_the_tide — once per fight, seizing initiative in a desperate moment (combat only)\n"
            "  swear_an_iron_vow — making a sacred oath\n"
            "  fulfill_your_vow — completing a sworn vow (only when progress is high)\n"
            "  forsake_your_vow — renouncing or abandoning a sworn vow\n\n"
            "TRAVEL — If the player sets out for a destination or describes traveling between "
            "locations, use 'undertake_a_journey'. The Ironsworn world is dangerous; travel is "
            "rarely safe enough to be narrative_only.\n\n"
            "When neither combat intent, travel, nor any other risky action is present, return 'narrative_only'. "
            "Let the fiction breathe — but never ignore a player's intent to fight or travel.\n\n"
            "RESPOND WITH A JSON OBJECT containing:\n"
            '  "move_id": one Move ID from the list below (or "narrative_only" or "narrative_pushback")\n'
            '  "confidence": a float 0.0-1.0 indicating how certain you are of this classification\n'
            "Use high confidence (>0.8) when the player's intent is clear and unambiguous.\n"
            "Use lower confidence (<=0.8) when the input could map to multiple moves.\n\n"
            "VALID move_id VALUES: face_danger, secure_an_advantage, gather_information, "
            "enter_the_fray, strike, clash, end_the_fight, battle, compel, sojourn, "
            "heal, resupply, make_camp, undertake_a_journey, reach_your_destination, "
            "forge_a_bond, test_your_bond, draw_the_circle, turn_the_tide, "
            "swear_an_iron_vow, fulfill_your_vow, forsake_your_vow, narrative_only, "
            "narrative_pushback\n\n"
            'Example: {"move_id": "strike", "confidence": 0.95}'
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
            max_tokens=60,
        )

        raw_text = response.choices[0].message.content.strip()

        # Parse JSON response
        try:
            data = json.loads(raw_text)
            move_id = data.get("move_id", "narrative_only").strip().lower()
            confidence = float(data.get("confidence", 0.5))
        except (json.JSONDecodeError, ValueError, TypeError):
            # Fallback: try to extract a move_id from raw text
            move_id = raw_text.strip().lower()
            confidence = 0.5

        # Validate: ensure move_id is known
        if move_id in self.move_mappings or move_id in ("narrative_only", "narrative_pushback"):
            return {"move_id": move_id, "confidence": confidence}

        # Fuzzy recovery: check if a known move_id appears in the response
        for known_move in self.move_mappings:
            if known_move in move_id:
                return {"move_id": known_move, "confidence": 0.5}

        # If we can't identify a valid move, treat as narrative
        return {"move_id": "narrative_only", "confidence": 0.5}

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
    ) -> str:
        """
        Step 4: The Storyteller. Uses chat_history so narration stays consistent with the scene.
        Injects the actual Ironsworn move outcome text (set during propose_action) so the
        LLM knows the specific mechanical consequences for this move.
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

        system_prompt = (
            "You are the narrator of a dark, low-fantasy novel. "
            "Your prose is spare, brutal, and alive with sensory detail — "
            "Cormac McCarthy meets Dark Souls.\n\n"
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
            "WRITING RULES:\n"
            "- SHOW, DON'T TELL: Describe the blade snapping, the tendon tearing, "
            "the torch guttering in the wind — never just say 'you failed' or 'you succeeded'.\n"
            "- SENSORY DETAIL: Every response must include at least one concrete "
            "smell, sound, or texture. Burning pitch, cracking bone, wet iron.\n"
            "- CONSEQUENCE: If this is a Failure, the situation gets worse IMMEDIATELY — "
            "a new threat appears, a wound opens, an ally screams. "
            "If this is a Success, the hero DOMINATES — the strike lands clean, "
            "the lock yields, the enemy staggers.\n"
            "- BREVITY: 3–4 sentences MAX. Every word earns its place. No padding.\n"
            "- Stay consistent with the scene and characters from the conversation.\n"
            "- Do NOT contradict the dice. A Miss is a Miss — no hidden successes.\n"
            "- NEVER narrate resource changes (momentum, health, etc.) "
            "that aren't in the mechanical result — the code handles that."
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
        )

        return response.choices[0].message.content.strip()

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
            )
            return response.choices[0].message.content.strip()
        except Exception:
            return None

    @observe(name="generate_opening_scene")
    def generate_opening_scene(self, rulebook) -> Optional[str]:
        """
        Generate a unique Inciting Incident using Oracle tables and the LLM.
        Pulls random Action, Theme, and Location oracle results, then asks the
        LLM to weave them into a 2-paragraph opening scene that demands an Iron Vow.
        Returns None on API failure so the game can still run.
        """
        try:
            # Fetch oracle tables
            theme_table = rulebook.get_oracle_table("theme")
            action_table = rulebook.get_oracle_table("action")
            location_table = rulebook.get_oracle_table("location")

            # Pick a random result from each (fall back to defaults if table missing)
            theme = (
                random.choice(theme_table)
                if theme_table != ["Table not found."]
                else "Betrayal"
            )
            action = (
                random.choice(action_table)
                if action_table != ["Table not found."]
                else "Find"
            )
            location = (
                random.choice(location_table)
                if location_table != ["Table not found."]
                else "Dark Forest"
            )

            # Build hero context from stored references
            hero_name = "the hero"
            hero_stats = ""
            if self.rulebook and hasattr(self, "_opening_hero"):
                hero_name = self._opening_hero.get("name", "the hero")
                hero_stats = self._opening_hero.get("stats", "")

            system_prompt = (
                "Generate a gritty, atmospheric opening scene for an Ironsworn RPG session.\n\n"
                "STYLE: Cormac McCarthy meets Dark Souls. Sparse prose. No mercy. "
                "Every sentence earns its place.\n\n"
                "STRUCTURE REQUIREMENTS:\n"
                "- Start IN MEDIA RES — the hero is already in the middle of something going wrong.\n"
                "- Establish sensory details in the first line: smell, temperature, texture. "
                "The reader should feel the world before they understand it.\n"
                "- Present an immediate, concrete problem that DEMANDS an Iron Vow. "
                "Someone is dying, something is stolen, a village is burning — make it visceral.\n"
                "- End with a direct question to the hero: what do they swear to do?\n\n"
                "CONSTRAINTS:\n"
                "- Exactly 2 paragraphs. No more.\n"
                "- No game mechanics, no stats, no dice references.\n"
                "- Use at least one line of dialogue (NPC, dying words, a whisper, etc.).\n"
                "- Do NOT resolve the situation — leave it open for the player.\n"
            )

            user_prompt = (
                f"Oracle Draws:\n"
                f"  Action: {action}\n"
                f"  Theme: {theme}\n"
                f"  Location: {location}\n\n"
                f"Hero: {hero_name}\n"
                f"{f'Stats: {hero_stats}' if hero_stats else ''}\n\n"
                "Write the opening scene."
            )

            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.8,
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
                "Respond in 1–3 sentences. Stay in the fiction.\n"
                "- Use NPC dialogue with quotation marks when someone would speak.\n"
                "- Describe what the character sees, hears, or feels — concrete details.\n"
                "- Stay consistent with the scene and characters from the conversation.\n\n"
                "GM AUTHORITY — You are the referee. Ironsworn is dark, grounded low-fantasy. "
                "If the player describes something absurd, impossible, or tonally wrong "
                "(e.g. disco dancing in combat, transforming weapons into instruments, "
                "cannibalistic oaths, fighting inanimate objects, joke actions mid-danger):\n"
                "- Do NOT narrate the absurd thing as happening or succeeding.\n"
                "- Instead, have the WORLD RESIST: the character hesitates, an NPC reacts with "
                "horror or confusion, the environment doesn't cooperate, or the character's "
                "instincts pull them back to reality.\n"
                "- Gently redirect toward grounded fiction that fits the dark, low-fantasy tone.\n"
                "- Example: If the player says 'turn my sword into a guitar', describe the blade "
                "humming with strange energy but remaining steel — don't conjure a guitar.\n\n"
                "STRICT RULES—you MUST NOT:\n"
                "- Mention dice, stats, moves, or any game mechanics.\n"
                "- Resolve an action or declare success/failure.\n"
                "- Narrate the outcome of ANY attack, fight, or dangerous action.\n"
                "- Describe enemies being defeated, killed, injured, or fleeing.\n"
                "- Describe the character dealing damage, landing blows, or winning.\n"
                "- Use the words: roll, move, stat, hit, miss, succeed, fail.\n\n"
                "If the player describes attacking or fighting, describe ONLY the setup,\n"
                "NOT the result. The dice decide what happens — never narrate outcomes.\n"
                "Pure fiction only. No mechanics. No action resolution."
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
            )
            return response.choices[0].message.content.strip()
        except Exception:
            return None
