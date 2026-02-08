import os
from typing import List, Optional, Dict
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
        self.rulebook = rulebook    # IRulebook — for move text and outcomes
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
            "endure_harm", "endure_stress", "face_death", "face_desolation",
            "companion_endure_harm", "out_of_supply", "face_a_setback",
        }

        # Non-roll moves: resolved without dice (pure logic or table lookup)
        self.NO_ROLL_MOVES = {
            "out_of_supply", "face_a_setback", "pay_the_price",
            "advance", "aid_your_ally", "reach_a_milestone", "forsake_your_vow",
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
    ) -> str:
        """
        Step 1: Classify the user's input into a Move ID.
        """
        system_prompt = (
            "You are an expert Referee for the Ironsworn RPG. "
            "Classify the player's input as EITHER a canonical Move ID OR 'narrative_only'.\n\n"
            "CRITICAL RULE — Ironsworn only triggers a move when there is genuine RISK, UNCERTAINTY, or OPPOSITION.\n"
            "Return 'narrative_only' for:\n"
            "- Talking, asking questions, greeting, or conversing with NPCs\n"
            "- Observing, looking around, or describing what the character does casually\n"
            "- Social interactions that don't involve leverage, threats, or persuasion under pressure\n"
            "- Any action that has no meaningful risk of failure right now\n"
            "- Asking NPCs for information when they are willing to share freely\n\n"
            "Only trigger a Move when the fiction demands a risky or uncertain action:\n"
            "  face_danger — risky action under threat or time pressure\n"
            "  secure_an_advantage — preparing or positioning before a challenge\n"
            "  gather_information — investigating something hidden, guarded, or dangerous to learn\n"
            "  enter_the_fray — initiating combat or engaging a new foe\n"
            "  strike — attacking when you have initiative (foe is vulnerable/unaware)\n"
            "  clash — fighting back when your foe has initiative\n"
            "  end_the_fight — attempting to decisively end a combat encounter\n"
            "  battle — resolving an entire fight in a single roll (when details don't matter)\n"
            "  compel — persuading/threatening someone who resists or is hostile\n"
            "  sojourn — resting in a community to recover\n"
            "  heal — treating serious wounds\n"
            "  resupply — scrounging for scarce provisions\n"
            "  make_camp — resting in the wild\n"
            "  undertake_a_journey — traveling through dangerous or unknown territory\n"
            "  reach_your_destination — arriving at the end of a journey (only when progress is high)\n"
            "  forge_a_bond — deepening a relationship with a person or community\n"
            "  test_your_bond — when a bond is tested through conflict, betrayal, or circumstance\n"
            "  draw_the_circle — challenging someone to a formal duel or accepting a challenge\n"
            "  turn_the_tide — once per fight, seizing initiative in a desperate moment (combat only)\n"
            "  swear_an_iron_vow — making a sacred oath\n"
            "  fulfill_your_vow — completing a sworn vow (only when progress is high)\n"
            "  forsake_your_vow — renouncing or abandoning a sworn vow\n\n"
            "When in doubt, prefer 'narrative_only'. Let the fiction breathe.\n\n"
            "RESPOND WITH EXACTLY ONE MOVE ID FROM THE LIST ABOVE, OR 'narrative_only'.\n"
            "Do NOT write a story, sentence, or explanation. Output a single token like: strike\n"
            "VALID OUTPUTS: face_danger, secure_an_advantage, gather_information, "
            "enter_the_fray, strike, clash, end_the_fight, battle, compel, sojourn, "
            "heal, resupply, make_camp, undertake_a_journey, reach_your_destination, "
            "forge_a_bond, test_your_bond, draw_the_circle, turn_the_tide, "
            "swear_an_iron_vow, fulfill_your_vow, forsake_your_vow, narrative_only"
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
            temperature=0.0,  # Deterministic classification
            max_tokens=20,    # Prevent narrative generation — move IDs are short
        )

        raw = response.choices[0].message.content.strip().lower()

        # Validate: if the LLM returned something other than a known move_id,
        # extract any known move_id from the response, or fall back to narrative_only.
        if raw in self.move_mappings or raw == "narrative_only":
            return raw

        # Fuzzy recovery: check if a known move_id appears in the response
        for known_move in self.move_mappings:
            if known_move in raw:
                return known_move

        # If we can't identify a valid move, treat as narrative
        return "narrative_only"

    @observe(name="propose_action")
    def propose_action(self, move_id: str, state: IGameState) -> ActionProposal:
        """
        Step 2: Build the Proposal.
        In Phase 1, we use Python logic to pick the best stat (the "Expert System" approach).
        Also looks up the actual move text from the rulebook and calculates odds.
        """
        possible_stats = self.move_mappings.get(move_id, [])

        # Default Logic: Pick the highest valid stat for the move
        # In a real game, the user would choose, but for this Agent we auto-optimize.
        best_stat = "edge"
        best_val = -1

        for stat_name in possible_stats:
            val = state.get_stat(stat_name)
            if val > best_val:
                best_val = val
                best_stat = stat_name

        # If move has no stats (or special case), default to 0
        if not possible_stats:
            best_val = 0
            best_stat = "flat"

        # Check for asset bonuses matching this move
        adds = 0
        for asset in state.get_active_assets():
            bonus = asset.get("move_bonuses", {}).get(move_id, 0)
            adds += bonus

        # Track the current move for narration context
        self._current_narration_move_id = move_id

        # --- Rulebook lookup ---
        move_text = ""
        if self.rulebook:
            move_text = self.rulebook.get_move_text(move_id)
            self._current_move_outcomes = self.rulebook.get_move_outcomes(move_id)
            self._current_move_text = self.rulebook.get_move_full_text(move_id)

        # --- Odds calculation ---
        risk_level = "Standard"
        odds_summary = ""
        if self.mechanics:
            # Progress roll moves use a fixed progress score, not d6 + stat
            if move_id in self.PROGRESS_ROLL_MOVES:
                track_type = self.PROGRESS_ROLL_MOVES[move_id]
                track = state.get_track(track_type)
                progress_score = track.progress_score if track else 0
                odds = self.mechanics.calculate_progress_odds(progress_score)
            else:
                odds = self.mechanics.calculate_odds(best_val, adds)

            hit_pct = odds.get("Success", 0) + odds.get("Critical Success", 0)
            partial_pct = odds.get("Partial Success", 0)
            miss_pct = odds.get("Failure", 0) + odds.get("Critical Failure", 0)
            odds_summary = (
                f"Strong Hit {hit_pct:.0%} / Weak Hit {partial_pct:.0%} / Miss {miss_pct:.0%}"
            )
            # Classify risk from probability
            total_success = hit_pct + partial_pct
            if total_success >= 0.75:
                risk_level = f"Favorable ({odds_summary})"
            elif total_success >= 0.50:
                risk_level = f"Risky ({odds_summary})"
            else:
                risk_level = f"Dangerous ({odds_summary})"

        reasoning = f"Auto-selected highest stat ({best_stat}) for {move_id}."
        if move_text:
            reasoning += f"\nMove trigger: {move_text}"
        if odds_summary:
            reasoning += f"\nOdds: {odds_summary}"

        return ActionProposal(
            move_id=move_id,
            move_name=move_id.replace("_", " ").title(),
            stat_to_roll=best_stat,
            base_value=best_val,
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
        current_move = getattr(self, '_current_narration_move_id', 'unknown')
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
            "You are a gritty, low-fantasy storyteller for Ironsworn.\n\n"
            f"MOVE: {current_move}\n"
            f"{combat_rule}\n\n"
            f"{move_text_context}"
            f"THE DICE HAVE SPOKEN — the result is: **{outcome_desc}**. {match_desc}\n"
            f"Dice: Action({resolution.rolls[0].value}) vs Challenge({resolution.rolls[1].value}, {resolution.rolls[2].value})\n\n"
            f"{outcome_guidance}\n\n"
            f"{narrative_context}"
            "If it's a Match, something dramatic and unexpected happens (Opportunity on hit, Twist on miss).\n\n"
            "WRITING RULES:\n"
            "- 2–4 sentences MAX. Short and punchy, not a wall of text.\n"
            "- Include NPC dialogue where appropriate — use quotation marks.\n"
            "- Show, don't tell. Concrete sensory details, not summaries.\n"
            "- Stay consistent with the scene and characters from the conversation.\n"
            "- Do NOT contradict the dice. A Miss is a Miss — no hidden successes.\n"
            "- NEVER narrate resource changes (momentum, health, etc.) "
            "that aren't in the mechanical result — the code handles that."
        )

        log_context = "\n".join(context[-3:])
        user_content = (
            f"Recent log: {log_context}\n\n"
            f"The result is {outcome_desc}. Narrate what happens next. "
            "Stay in the scene from the conversation above."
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
