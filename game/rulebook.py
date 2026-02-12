import json
import os
from typing import List, Dict, Tuple
from core.architecture import IRulebook

# Default data path relative to this file's location
_DEFAULT_DATA_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "data", "ironsworn.json"
)


class IronswornRulebook(IRulebook):
    def __init__(self, filepath=None):
        if filepath is None:
            filepath = _DEFAULT_DATA_PATH
        # CHANGED: Default filename to 'ironsworn.json'
        self.filepath = filepath
        self.data = self._load_data()

        self.moves_index = self._build_move_index()
        self.outcomes_index: Dict[str, Dict[str, str]] = self._build_outcomes_index()
        self.full_text_index: Dict[str, str] = self._build_full_text_index()
        self.oracles_index = self._build_oracle_index()

    def _load_data(self):
        if not os.path.exists(self.filepath):
            print(f"⚠️  WARNING: {self.filepath} not found.")
            print("   Please download 'ironsworn.json' from the Datasworn repo")
            print("   and place it in this folder.")
            return {}

        with open(self.filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
            # DataSworn 1.x wraps the content in a root object.
            # We want the content inside the 'moves' and 'oracles' keys.
            return data

    def _build_move_index(self) -> Dict[str, str]:
        """
        Flattens the complex Datasworn JSON into a simple
        {'move_name': 'move_text'} dictionary.
        Supports classic Ironsworn ruleset: top-level "moves" with categories
        whose "contents" hold moves; move text is in trigger.text.
        """
        index = {}
        if not self.data:
            return index

        try:
            # Classic ruleset: data["moves"] = { "adventure": {...}, "suffer": {...}, ... }
            categories = self.data.get("moves", {})

            for cat_key, category in categories.items():
                # Each category has "contents" with move_id -> move_data
                for move_key, move_data in category.get("contents", {}).items():
                    # Move text lives in trigger.text (not top-level "text")
                    trigger = move_data.get("trigger") or {}
                    move_text = trigger.get("text", "No text available.")
                    index[move_key] = move_text
                    name = move_data.get("name", "")
                    if name:
                        index[name.lower().replace(" ", "_")] = move_text

        except Exception as e:
            print(f"❌ Error indexing moves: {e}")

        return index

    def _build_outcomes_index(self) -> Dict[str, Dict[str, str]]:
        """
        Builds a {'move_key': {'strong_hit': '...', 'weak_hit': '...', 'miss': '...'}}
        index from the Datasworn 'outcomes' field on each move.
        """
        index: Dict[str, Dict[str, str]] = {}
        if not self.data:
            return index
        try:
            categories = self.data.get("moves", {})
            for cat_key, category in categories.items():
                for move_key, move_data in category.get("contents", {}).items():
                    outcomes_raw = move_data.get("outcomes") or {}
                    outcomes = {}
                    for tier in ("strong_hit", "weak_hit", "miss"):
                        tier_data = outcomes_raw.get(tier) or {}
                        outcomes[tier] = tier_data.get("text", "")
                    index[move_key] = outcomes
                    name = move_data.get("name", "")
                    if name:
                        index[name.lower().replace(" ", "_")] = outcomes
        except Exception as e:
            print(f"❌ Error indexing outcomes: {e}")
        return index

    def _build_full_text_index(self) -> Dict[str, str]:
        """
        Builds a {'move_key': 'full_text'} index from the Datasworn 'text' field.
        """
        index: Dict[str, str] = {}
        if not self.data:
            return index
        try:
            categories = self.data.get("moves", {})
            for cat_key, category in categories.items():
                for move_key, move_data in category.get("contents", {}).items():
                    full_text = move_data.get("text", "")
                    index[move_key] = full_text
                    name = move_data.get("name", "")
                    if name:
                        index[name.lower().replace(" ", "_")] = full_text
        except Exception as e:
            print(f"❌ Error indexing full text: {e}")
        return index

    def _build_oracle_index(self) -> Dict[str, List[str]]:
        """
        Flattens Oracle tables into simple lists of strings.
        Supports classic Ironsworn ruleset: top-level "oracles" with collections
        whose "contents" hold tables; each table has "rows" with "text".
        """
        index = {}
        if not self.data:
            return index

        try:
            # Classic ruleset: data["oracles"] = { "action_and_theme": {...}, ... }
            oracles = self.data.get("oracles", {})

            for oracle_coll in oracles.values():
                # Each collection has "contents" with table_id -> table_data
                for table_key, table_data in oracle_coll.get("contents", {}).items():
                    options = []
                    for row in table_data.get("rows", []):
                        options.append(row.get("text", ""))

                    index[table_key] = options
                    name = table_data.get("name", "")
                    if name:
                        index[name.lower().replace(" ", "_")] = options

        except Exception as e:
            print(f"❌ Error indexing oracles: {e}")

        return index

    # --- THE INTERFACE IMPLEMENTATION ---

    def get_move_text(self, move_id: str) -> str:
        """Returns the trigger text of a move, or a placeholder if missing."""
        key = move_id.lower().replace(" ", "_")
        return self.moves_index.get(key, f"Move '{move_id}' not found in Datasworn.")

    def get_move_full_text(self, move_id: str) -> str:
        """Returns the full text of a move (trigger + outcomes), or a placeholder."""
        key = move_id.lower().replace(" ", "_")
        return self.full_text_index.get(key, f"Move '{move_id}' not found in Datasworn.")

    def get_move_outcomes(self, move_id: str) -> Dict[str, str]:
        """
        Returns structured outcome text for a move:
        {'strong_hit': '...', 'weak_hit': '...', 'miss': '...'}.
        """
        key = move_id.lower().replace(" ", "_")
        return self.outcomes_index.get(key, {
            "strong_hit": "Strong hit.",
            "weak_hit": "Weak hit.",
            "miss": "Miss.",
        })

    def get_oracle_table(self, table_name: str) -> List[str]:
        """Returns the list of outcomes for a table."""
        key = table_name.lower().replace(" ", "_")
        return self.oracles_index.get(key, ["Table not found."])

    def search_rules(self, query: str) -> List[str]:
        """
        Phase 1 Search: Simple keyword matching in move names.
        """
        query = query.lower()
        results = []
        for name in self.moves_index.keys():
            if query in name:
                results.append(name)
        return list(set(results))[:5]  # Limit to 5 hits

    # --- Structured data extraction (used by mechanics/main instead of hardcoding) ---

    def get_pay_the_price_table(self) -> List[Tuple[int, int, str]]:
        """
        Returns the Pay the Price d100 table from ironsworn.json as
        [(min_roll, max_roll, text), ...].
        Falls back to a minimal default if the JSON doesn't have it.
        """
        try:
            ptp = (
                self.data
                .get("moves", {})
                .get("fate", {})
                .get("contents", {})
                .get("pay_the_price", {})
                .get("oracles", {})
                .get("pay_the_price", {})
                .get("rows", [])
            )
            table = []
            for row in ptp:
                roll = row.get("roll", {})
                lo = roll.get("min", 0)
                hi = roll.get("max", 0)
                text = row.get("text", "")
                table.append((lo, hi, text))
            if table:
                return table
        except Exception:
            pass
        # Fallback — should never be needed if ironsworn.json is present
        return [(1, 100, "The current situation worsens.")]

    def get_oracle_likelihoods(self) -> Dict[str, int]:
        """
        Returns the Ask the Oracle likelihood thresholds from ironsworn.json as
        {"almost_certain": 90, "likely": 75, ...}.
        The threshold is the roll value at or below which the answer is "yes".
        Falls back to hardcoded defaults if JSON doesn't have them.
        """
        try:
            oracle_tables = (
                self.data
                .get("moves", {})
                .get("fate", {})
                .get("contents", {})
                .get("ask_the_oracle", {})
                .get("oracles", {})
            )
            likelihoods = {}
            for key, table_data in oracle_tables.items():
                rows = table_data.get("rows", [])
                # Find the "Yes" row and use its min-1 as the threshold
                # (or equivalently, the max of the "No" row)
                for row in rows:
                    if row.get("text", "").strip().lower() == "yes":
                        roll = row.get("roll", {})
                        # "Yes" range starts at min, so threshold = 100 - (min - 1)
                        # e.g. almost_certain: Yes [11-100] → threshold = 100 - 10 = 90
                        min_val = roll.get("min", 51)
                        likelihoods[key] = 100 - (min_val - 1)
                        break
            if likelihoods:
                return likelihoods
        except Exception:
            pass
        # Fallback
        return {
            "almost_certain": 90,
            "likely": 75,
            "fifty_fifty": 50,
            "unlikely": 25,
            "small_chance": 10,
        }
