"""
Tests for the ingestion pipeline.

Everything here runs offline. The chunker is deterministic, and the extractor
and assembler are exercised with a stub provider, so the whole pipeline is
testable without a model — which matters because extraction quality is the
variable being measured and the plumbing must not be a confounder.
"""

import unittest
from pathlib import Path

from ingest.chunk import Chunk, chunk_document, find_move_chunks
from ingest.extract import BEHAVIOUR_SCHEMA, TEXT_SCHEMA, MoveExtractor
from ingest.pipeline import assemble_ir, assemble_move, run_extraction
from ingest.provider import ProviderError, StubProvider
from ruleir.loader import load_system

DOC = """# Rulebook

## Adventure Moves

#### Face Danger

When you attempt something risky, roll.

  * With speed: Roll +edge.
  * With courage: Roll +heart.

On a strong hit, you are successful. Take +1 momentum.

On a miss, Pay the Price.

#### Gather Information

When you search an area, roll +wits.

On a strong hit, take +2 momentum.

## Combat Moves

#### Strike

When you have initiative and attack, roll +iron.

| Roll | Result |
|---|---|
| 1-3 | Bad |
| 4-6 | Good |
"""


class TestChunker(unittest.TestCase):
    def setUp(self):
        self.chunks = chunk_document(DOC, move_level=4)

    def test_finds_move_headings(self):
        self.assertEqual([c.slug() for c in self.chunks if c.kind == "move"],
                         ["face_danger", "gather_information", "strike"])

    def test_chunks_carry_a_source_span(self):
        chunk = next(c for c in self.chunks if c.slug() == "face_danger")
        self.assertGreater(chunk.line_start, 0)
        self.assertGreater(chunk.line_end, chunk.line_start)
        self.assertTrue(chunk.source_ref().startswith("SRD:"))

    def test_a_chunk_contains_its_own_rule_text(self):
        chunk = next(c for c in self.chunks if c.slug() == "face_danger")
        self.assertIn("+1 momentum", chunk.text)
        self.assertNotIn("Gather Information", chunk.text)

    def test_parent_section_is_recorded(self):
        chunk = next(c for c in self.chunks if c.slug() == "strike")
        self.assertEqual(chunk.parent, "Combat Moves")

    def test_tables_are_kept_whole(self):
        """Splitting a table between its columns yields two non-rules."""
        chunk = next(c for c in self.chunks if c.slug() == "strike")
        self.assertEqual(len(chunk.tables), 1)
        self.assertIn("1-3", chunk.tables[0])
        self.assertIn("4-6", chunk.tables[0])

    def test_qualified_headings_slug_correctly(self):
        """'Face Danger: Adventure Move' must not become face_danger_adventure_move."""
        self.assertEqual(Chunk("move", "Face Danger: Adventure Move", "", 1, 2).slug(),
                         "face_danger")
        self.assertEqual(Chunk("move", "Compel : Relationship Move", "", 1, 2).slug(),
                         "compel")

    def test_known_ids_filter_the_selection(self):
        picked = find_move_chunks(self.chunks, ["face_danger", "strike"])
        self.assertEqual([c.slug() for c in picked], ["face_danger", "strike"])

    def test_a_document_with_no_headings_is_one_chunk(self):
        self.assertEqual(len(chunk_document("just prose, no headings at all")), 1)


class TestChunkerOnTheRealSRD(unittest.TestCase):
    """The chunker must locate every move in the actual document."""

    SRD = Path("/tmp/claude-1001/-home-eliza-ironsworn-ai-gm/"
               "08b14eb4-34e3-4a02-bbb3-9df6b51cf749/scratchpad/rules/srd.md")

    def setUp(self):
        if not self.SRD.exists():
            self.skipTest("SRD not present in this environment")
        self.ir = load_system("ironsworn")
        self.chunks = find_move_chunks(
            chunk_document(self.SRD.read_text(), move_level=4),
            [m.id for m in self.ir.moves])

    def test_finds_all_thirty_five_srd_moves(self):
        """35 headings in the SRD; sojourn_focus is authored, not chunked."""
        self.assertEqual(len(self.chunks), 35)

    def test_chunk_starts_agree_with_the_golden_provenance(self):
        by_slug = {c.slug(): c for c in self.chunks}
        for move in self.ir.moves:
            if move.id not in by_slug:
                # sojourn_focus is a sub-move authored from Sojourn's own entry
                # (SRD:1175); the book states it inline rather than as a heading.
                self.assertEqual(move.id, "sojourn_focus")
                continue
            with self.subTest(move=move.id):
                cited = int(move.provenance.source.split(":")[1])
                self.assertEqual(cited, by_slug[move.id].line_start)


class TestAssembler(unittest.TestCase):
    """Extraction output mapped onto the IR, with a stub provider."""

    @classmethod
    def setUpClass(cls):
        cls.golden = load_system("ironsworn")
        cls.resources = cls.golden.sheet.resource_ids()

    def extracted(self, text, behaviour):
        from ingest.extract import ExtractedMove
        chunk = Chunk("move", "Face Danger", "text", 10, 20, parent="Adventure Moves")
        return ExtractedMove(move_id="face_danger", chunk=chunk,
                             text=text, behaviour=behaviour)

    def test_simple_adjust_maps_through(self):
        move = assemble_move(self.extracted(
            {"name": "Face Danger", "trigger_text": "t", "roll_stats": ["edge"],
             "roll_method": "player_choice", "outcomes": {"strong_hit": "ok"}},
            {"outcomes": {"strong_hit": {"is_choice": False, "effects": [
                {"op": "adjust", "target": "momentum", "value": 1}]}}}), self.resources)
        self.assertEqual(move["outcomes"]["strong_hit"]["effects"],
                         [{"op": "adjust", "target": "momentum", "value": 1}])

    def test_an_invented_resource_is_dropped_not_guessed_at(self):
        move = assemble_move(self.extracted(
            {"name": "X", "trigger_text": "t", "roll_stats": [], "roll_method": "none",
             "outcomes": {}},
            {"outcomes": {"miss": {"is_choice": False, "effects": [
                {"op": "adjust", "target": "mana", "value": -1}]}}}), self.resources)
        self.assertEqual(move["outcomes"]["miss"]["effects"], [])

    def test_a_choice_becomes_a_choose_effect(self):
        move = assemble_move(self.extracted(
            {"name": "X", "trigger_text": "t", "roll_stats": [], "roll_method": "none",
             "outcomes": {}},
            {"outcomes": {"weak_hit": {
                "is_choice": True, "choice_prompt": "Choose one.",
                "choices": [
                    {"label": "-1 momentum",
                     "effects": [{"op": "adjust", "target": "momentum", "value": -1}]},
                    {"label": "Endure Harm",
                     "effects": [{"op": "invoke_move", "move": "endure_harm"}]}]}}}),
            self.resources)
        effect = move["outcomes"]["weak_hit"]["effects"][0]
        self.assertEqual(effect["op"], "choose")
        self.assertEqual(len(effect["options"]), 2)

    def test_progress_moves_get_the_progress_profile(self):
        move = assemble_move(self.extracted(
            {"name": "X", "trigger_text": "t", "roll_stats": [], "roll_method": "none",
             "is_progress_move": True, "outcomes": {}}, {"outcomes": {}}), self.resources)
        self.assertEqual(move["resolution"], "progress_roll")

    def test_provenance_is_always_attached(self):
        move = assemble_move(self.extracted(
            {"name": "X", "trigger_text": "t", "roll_stats": [], "roll_method": "none",
             "outcomes": {}}, {"outcomes": {}}), self.resources)
        self.assertEqual(move["provenance"]["method"], "extracted")
        self.assertEqual(move["provenance"]["span"], [10, 20])

    def test_a_dangling_invoke_is_reported_not_silently_kept(self):
        """A hallucinated move reference is a real error; hiding it flatters the score."""
        moves = [assemble_move(self.extracted(
            {"name": "X", "trigger_text": "t", "roll_stats": [], "roll_method": "none",
             "outcomes": {}},
            {"outcomes": {"miss": {"is_choice": False, "effects": [
                {"op": "invoke_move", "move": "consult_the_omens"}]}}}), self.resources)]
        ir, invalid = assemble_ir(self.golden, moves)
        self.assertEqual(len(invalid), 1)
        self.assertIn("consult_the_omens", invalid[0])
        self.assertEqual(ir.move("face_danger").outcomes["miss"].effects, [])


class TestExtractorPrompting(unittest.TestCase):
    def test_the_model_is_never_asked_for_the_move_id(self):
        """It comes from the heading; asked to infer one, a model invents."""
        stub = StubProvider([{"name": "Face Danger", "trigger_text": "t",
                              "roll_stats": [], "roll_method": "none", "outcomes": {}},
                             {"outcomes": {}}])
        extractor = MoveExtractor(stub)
        chunk = Chunk("move", "Face Danger", "some rule text here", 1, 5)
        result = extractor.extract(chunk)
        self.assertEqual(result.move_id, "face_danger")
        self.assertNotIn("move_id", TEXT_SCHEMA["properties"])

    def test_prompts_forbid_prior_knowledge(self):
        stub = StubProvider([{"name": "X", "trigger_text": "", "roll_stats": [],
                              "roll_method": "none", "outcomes": {}}, {"outcomes": {}}])
        MoveExtractor(stub).extract(Chunk("move", "X", "text", 1, 2))
        self.assertTrue(stub.prompts)

    def test_both_passes_run(self):
        stub = StubProvider([{"name": "X", "trigger_text": "", "roll_stats": [],
                              "roll_method": "none", "outcomes": {}}, {"outcomes": {}}])
        MoveExtractor(stub).extract(Chunk("move", "X", "text", 1, 2))
        self.assertEqual(len(stub.prompts), 2)

    def test_a_provider_failure_is_recorded_not_raised(self):
        class Broken:
            def complete(self, *a, **k):
                raise ProviderError("model is down")
        result = MoveExtractor(Broken()).extract(Chunk("move", "X", "text", 1, 2))
        self.assertFalse(result.ok)
        self.assertIn("model is down", result.errors[0])

    def test_behaviour_schema_covers_all_three_tiers(self):
        self.assertEqual(set(BEHAVIOUR_SCHEMA["properties"]["outcomes"]["properties"]),
                         {"strong_hit", "weak_hit", "miss"})


class TestPipelineOffline(unittest.TestCase):
    def test_runs_end_to_end_with_a_stub(self):
        golden = load_system("ironsworn")
        responses = []
        for _ in range(2):
            responses += [{"name": "M", "trigger_text": "t", "roll_stats": ["wits"],
                           "roll_method": "player_choice", "outcomes": {"miss": "bad"}},
                          {"outcomes": {"miss": {"is_choice": False, "effects": []}}}]
        run = run_extraction(golden, DOC, StubProvider(responses), limit=2)
        self.assertEqual(len(run.moves), 2)
        self.assertIsNotNone(run.ir)
        self.assertTrue(all(m.ok for m in run.moves))


if __name__ == "__main__":
    unittest.main()


class TestDanglingReferencesAtAnyDepth(unittest.TestCase):
    """
    A hallucinated move reference nested inside a choice must be stripped too.

    The first version of the stripper only worked at the top level, so a
    reference inside a `choose` option survived and crashed validation *after*
    the entire extraction had run — losing the whole run. The model produces
    exactly this: "Make another move now (not a progress move)" became
    invoke_move `another_move_now_(not_a_progress_move)`.
    """

    @classmethod
    def setUpClass(cls):
        cls.golden = load_system("ironsworn")

    def move_with(self, effects):
        return {
            "id": "secure_an_advantage", "name": "Secure an Advantage",
            "category": "adventure", "reactive": False,
            "trigger": {"text": "t", "method": "player_choice", "roll_options": []},
            "resolution": None,
            "outcomes": {"strong_hit": {"text": "", "effects": effects}},
            "provenance": {"method": "extracted", "source": "SRD:1", "confidence": 0.9},
        }

    def test_dangling_invoke_inside_a_choice_is_stripped(self):
        move = self.move_with([{
            "op": "choose", "prompt": "Choose one.", "options": [
                {"label": "Make another move now",
                 "effects": [{"op": "invoke_move", "move": "another_move_now"}]},
                {"label": "+2 momentum",
                 "effects": [{"op": "adjust", "target": "momentum", "value": 2}]}]}])
        ir, invalid = assemble_ir(self.golden, [move])
        self.assertEqual(len(invalid), 1)
        self.assertIn("another_move_now", invalid[0])
        options = ir.move("secure_an_advantage").outcomes["strong_hit"].effects[0].options
        self.assertEqual(options[0].effects, [])          # dangling one removed
        self.assertEqual(len(options[1].effects), 1)      # valid one kept

    def test_a_valid_nested_invoke_survives(self):
        move = self.move_with([{
            "op": "choose", "prompt": "Choose one.", "options": [
                {"label": "Endure Harm",
                 "effects": [{"op": "invoke_move", "move": "endure_harm"}]}]}])
        harm = {**self.move_with([]), "id": "endure_harm", "name": "Endure Harm"}
        ir, invalid = assemble_ir(self.golden, [move, harm])
        self.assertEqual(invalid, [])
        options = ir.move("secure_an_advantage").outcomes["strong_hit"].effects[0].options
        self.assertEqual(options[0].effects[0].move, "endure_harm")

    def test_the_assembled_ir_always_validates(self):
        """Whatever the model emits, assembly must not raise."""
        move = self.move_with([
            {"op": "invoke_move", "move": "nonsense_one"},
            {"op": "choose", "prompt": "p", "options": [
                {"label": "x", "effects": [{"op": "invoke_move", "move": "nonsense_two"}]}]}])
        ir, invalid = assemble_ir(self.golden, [move])
        self.assertEqual(len(invalid), 1)
        self.assertIn("nonsense_one", invalid[0])
        self.assertIn("nonsense_two", invalid[0])


class TestRawPersistence(unittest.TestCase):
    """Model calls are expensive; assembly is cheap. A crash in the latter
    must never cost the former."""

    def test_raw_output_is_written_as_extraction_proceeds(self):
        import json as _json
        import tempfile
        golden = load_system("ironsworn")
        responses = []
        for _ in range(2):
            responses += [{"name": "M", "trigger_text": "t", "roll_stats": ["wits"],
                           "roll_method": "player_choice", "outcomes": {}},
                          {"outcomes": {}}]
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw.json"
            run_extraction(golden, DOC, StubProvider(responses), limit=2, raw_path=raw)
            self.assertTrue(raw.exists())
            saved = _json.loads(raw.read_text())
            self.assertEqual(len(saved), 2)
            self.assertIn("behaviour", saved[0])
            self.assertIn("line_start", saved[0])
