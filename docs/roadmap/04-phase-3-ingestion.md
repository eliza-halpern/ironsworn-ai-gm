# Phase 3: Ingestion

**Goal.** Read a rulebook PDF and emit a Rule IR that plays correctly — measured, not asserted.

**Why it is last.** It is the only phase whose output can be *scored*, and it can only be scored
because Phases 0–2 built the golden IR, the corpus, and the comparator. Built first, it would
produce JSON nobody could evaluate.

---

## 3.1 Pipeline

Four stages, each independently testable.

```
ironsworn.pdf
   │
   ├─ 1. Layout      Marker / Surya  → structured Markdown + block geometry
   ├─ 2. Chunking    layout-aware    → semantic units, tables intact
   ├─ 3. Extraction  LLM + schema    → Rule IR nodes with provenance
   └─ 4. Validation  Pydantic + harness → scored against golden
```

### Stage 1 — Layout

RPG books are hostile to naive OCR: multi-column spreads, decorative borders, sidebars interrupting
body text, tables spanning pages. Marker's Surya model establishes reading order rather than
scanning left-to-right, which is what keeps a "Gravity on Mars" sidebar from being spliced into the
middle of Vehicle Combat.

Marker's `--use_llm` mode is worth enabling specifically for tables: it merges rows split across a
page break and repairs cells containing dice ranges. Those are exactly the structures the extractor
depends on — a Pay the Price table torn in half at page 71 is unrecoverable downstream.

Output should be cached as an artefact and committed. Stage 1 is slow and GPU-bound (this machine
has a 3090, which is comfortable for Surya), and stages 2–4 will be re-run hundreds of times against
the same layout output.

### Stage 2 — Layout-aware chunking

Fixed-size token chunking destroys the thing being extracted. Splitting a weapon table between the
name column and the damage column yields two chunks, neither of which is a rule.

Chunk on the structural boundaries Marker provides, with three unit types:

| Unit | Boundary | Used for |
|---|---|---|
| Move | Heading through the next same-level heading | One move → one IR node |
| Table | Whole table, never split | Oracles, consequence tables |
| Section | Page-level | Cross-cutting queries |

The move-level unit is the important one, and Ironsworn is unusually cooperative here: every move
is a heading followed by trigger, outcome tiers, and commentary, in that order. Books that do not
follow this shape are the real test — noted in [Phase 4](06-phase-4-unknown-systems.md).

### Stage 3 — Extraction

Constrained generation into the Rule IR schema, one chunk at a time, using structured output so the
model cannot emit invalid shapes. Pydantic validates on the way in.

Two things matter more than model choice:

**Provenance is mandatory.** Every node carries `{page, span, confidence, method}`. Without it,
stage 4 can say a rule is wrong but not where it came from, the review UI has nothing to link to,
and errors cannot be triaged into "misread the page" versus "read it right, encoded it wrong."

**Extract text and behaviour separately.** Trigger prose and outcome prose are transcription — near
100% achievable. Effect ops are interpretation — turning *"suffer -1 momentum, or Endure Harm"* into
a `choose` with two branches. These have different error rates and different failure modes, and
collapsing them into one pass hides which half is failing. Two passes over the same chunk, scored
separately.

Worth being clear-eyed: the second pass is the hard one and it is the whole project. Datasworn
already gives you pass one for Ironsworn.

### Stage 4 — Validation and scoring

Run the [Phase 2 harness](03-phase-2-equivalence-harness.md). Structural diff for triage,
behavioural replay for the verdict.

Extraction is the first time the harness sees a candidate it did not produce, so expect a period
where harness bugs and extraction bugs are hard to tell apart. The mutation testing from Phase 2
§2.3 is what buys the confidence to attribute failures correctly.

---

## 3.2 Human review

Full auto-extraction of a rulebook should not be trusted, and the goal is not to eliminate the human
— it is to make review cheap and to *measure* how much was needed.

A review UI showing, per node: the extracted IR, the source span rendered from the PDF, the
confidence, and accept / edit / reject. Sort by confidence ascending so attention goes where it pays.

The metric that matters for the end state is **nodes reviewed per system**. If a 300-page book needs
5 corrections it is a finished product; if it needs 300 it is a transcription tool with extra steps.
Track it across systems, because it is the honest measure of progress toward "a PDF is the only
input."

---

## 3.3 The Architect module — character sheets

The paper's vision-based sheet extraction, and a genuinely separable sub-project: an image of a
filled character sheet → a `Character` instance conforming to the system's `sheet` schema.

Vision beats OCR here because sheet layout *is* semantics — a number in a small box at the top is a
level, the same number in a row of five is a stat. That inference needs spatial context.

This is lower-risk than rule extraction: the target schema is small and already defined by the
system's IR, the output is trivially validated against declared ranges, and errors are visible to the
user immediately. Good candidate to build in parallel while rule extraction is still unreliable.

---

## 3.4 What the score will actually look like

A realistic expectation, so a mediocre first number is not mistaken for failure:

- **Trigger and outcome text** — 95%+. Transcription.
- **Stat options** — 90%+. Explicit and formulaic in most books.
- **Simple effects** (`adjust`, `add_condition`) — 80%+. Usually a literal sentence.
- **Choices** (`choose`) — 60–75%. Requires recognising a bulleted list as exclusive options.
- **Chained moves** (`invoke_move`) — 50–70%. Requires resolving "Pay the Price" as a reference to
  another move rather than as prose.
- **Cross-cutting mechanics** — low. Momentum burn is described in a chapter three sections away from
  any move that uses it. Nothing in a move-level chunking strategy will find it.

That last category is the interesting failure, and it is structural rather than a matter of model
quality. Ironsworn's momentum burn (SRD:201) is defined in "The Basics" and referenced implicitly by
every action roll thereafter. A move-chunked extractor cannot see it.

Two mitigations, both worth trying: a global pass over the rules chapters that extracts
system-level mechanics before the move pass runs, and a gap report that flags IR features present in
the schema but never populated — "no resolution profile references momentum, yet momentum is defined
as a resource" is a strong signal that a mechanic was missed.

---

## Exit criteria

- [ ] `python -m ingest ironsworn.pdf --out extracted.ruleir.json` runs end to end.
- [ ] ≥95% behavioural agreement against the golden IR over the 3,000-turn corpus.
- [ ] Every node carries provenance resolving to a page and span.
- [ ] Review UI operational; nodes-reviewed count reported.
- [ ] Text-pass and behaviour-pass accuracy reported separately.
- [ ] A written list of what the pipeline missed and why.

## Note on Ironsworn as the test case

Ironsworn is the easiest possible book: clean structure, consistent move format, a machine-readable
edition to sanity-check against, and a CC-licensed SRD. The score achieved here is an **upper
bound**, not a typical result. Treat 95% on Ironsworn as the threshold for attempting a second
system, not as evidence the problem is solved.
