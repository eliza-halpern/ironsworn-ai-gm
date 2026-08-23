# Phase 4: Unknown Systems

**Goal.** Ingest a rulebook that has never been hardcoded, and play it.

This is the end state: a PDF is the only input. Everything before it exists to make this
attempt *measurable* rather than anecdotal.

---

## 4.1 Do the second system early

The strongest recommendation in this roadmap: **hand-author a second system at the end of
[Phase 1](02-phase-1-rule-ir.md), not here.**

A format derived from one game encodes that game's assumptions. The Rule IR draft already carries
several — a momentum-like resource, tick-based progress tracks, exactly three outcome tiers, a
single action die plus two challenge dice. None are universal, and none will look like assumptions
until something else has to fit through them.

Hand-authoring is cheap: no ingestion, no extraction error, just a person writing JSON against the
schema. A day's work that reshapes the format before it sets, versus discovering the same problems
in Phase 3 where they will be indistinguishable from extraction bugs.

Pick for mechanical distance, not popularity:

| Candidate | Stresses |
|---|---|
| A PbtA-style 2d6 game | Two dice, three thresholds (6−/7−9/10+), no action die, no match |
| A Forged-in-the-Dark game | Dice pools, position/effect as a two-axis outcome, clocks not tracks |
| A d20 SRD subset | Target numbers, binary outcomes, deep per-entity stat blocks, no narrative currency |

The 2d6 case is the cheapest and already breaks the resolution profile's assumption of a separate
score-versus-challenge comparison. The dice-pool case breaks it hardest — outcome derives from
counting successes across a variable pool, and position/effect is not a single tier axis at all.
Attempting a Forged-in-the-Dark encoding is the fastest way to learn whether `resolution` needs to
be a pluggable strategy rather than a fixed shape.

Whichever is chosen, the exit test is the same: play it end to end with **zero Python changes**.
Every failure is a place the format assumed Ironsworn.

### Build the schema-driven UI in the same pass

The interface has the same problem the mechanics had, and the same fix. `app.py` currently hardcodes
five stat columns, five-point track maxima, and around forty Ironsworn literals, so a four-stat game
breaks the layout before any rule is consulted. Per [D-021](decisions.md), the sheet panel, move
affordances and choice prompts all generate from `SheetSchema` and the IR.

Pairing that work with the second system is the point: one exercise tests engine and UI genericity
together, and a second ruleset is the only thing that reveals which Ironsworn assumptions are still
hiding in either. Theming stays authored per system rather than extracted — see D-021 for why that
line is drawn there.

---

## 4.2 The real target

A rulebook with no hardcoded implementation, no Datasworn edition, and no golden IR.

The catch is that the measurement apparatus disappears. There is nothing to diff against — that was
the whole point of the Ironsworn control group. So the evaluation changes shape:

| Signal | What it measures |
|---|---|
| Schema validity | Did extraction produce a well-formed IR? Cheap, weak. |
| Playability | Can a 50-turn session run without an engine error? |
| Coverage | What fraction of the book's moves produced nodes? |
| Review burden | Nodes a human had to correct — the headline number |
| Expert judgement | Someone who knows the system plays it and reports what is wrong |

Review burden is the metric to optimise, and it is the one that speaks to the end state. "A 300-page
book, 180 moves extracted, 12 required correction" is a real result. Expert judgement is the only
thing that catches a rule that is confidently wrong, and it does not scale — which is precisely why
review burden is the number worth driving down.

---

## 4.3 What will not survive extraction

An honest list. These are structural limits, not model-quality problems, and knowing them in advance
prevents chasing them with bigger models.

**Cross-referenced mechanics.** A mechanic defined in chapter 2 and used implicitly by every move in
chapter 6. Ironsworn's momentum burn is the canonical example. Move-level chunking cannot see it.
Partially addressable with a global pre-pass ([Phase 3 §3.4](04-phase-3-ingestion.md#34-what-the-score-will-actually-look-like)).

**Rules that exist only in examples.** Many books define an edge case solely by working through it
in a sidebar. Extracting a rule from a narrated example is a qualitatively harder inference than
reading a rules statement.

**GM-adjudicated gaps.** "The GM decides." Not extractable, because there is nothing there to
extract. The correct output is an escape hatch that routes to the human — which is what the paper's
HITL layer is for, and what the `choose` effect op already expresses.

**Assets and abilities that rewrite other moves.** Ironsworn assets that add a stat option to Face
Danger, or let you reroll, are not self-contained rules — they are patches to rules defined
elsewhere. The IR needs a modifier-composition model, and extraction has to recognise that a card's
text targets a move on another page. Likely the hardest category, and it is where a "universal"
engine most often quietly stops being universal.

**Tone and intent.** A book's advice on pacing, safety tools, and what the game is *about* shapes
play and has no mechanical encoding. It belongs in the narrative agent's system prompt, not the IR —
worth extracting, but into a different target.

---

## 4.4 Beyond one book

Once a single PDF works, the natural extensions:

- **Homebrew and supplements** — an overlay IR layered onto a base system. The `house` overlay from
  Phase 1 is already this mechanism; supplements are the same feature with a different author.
- **Community definitions** — the harness is the acceptance test. A contributed system ships with a
  corpus, and regressions are detectable.
- **Cross-system play** — the same character carried between systems. `OutcomeType`'s cross-system
  vocabulary ([`core/architecture.py:13-28`](../../core/architecture.py#L13)) already gestures at
  this, and a schema-driven sheet makes the mapping expressible.

---

## Exit criteria

- [ ] A hand-authored second system plays end to end with zero Python changes.
- [ ] Its escape-hatch count is reported; format gaps it exposed are fixed.
- [ ] A never-hardcoded book is ingested and plays a 50-turn session without engine errors.
- [ ] Review burden reported as nodes-corrected per system.
- [ ] The limits above are confirmed or refuted against a real book.

## The honest end state

"Agentically reconstruct any RPG from a PDF" will most likely land as: **the pipeline produces a
playable system for structurally conventional books, with a review pass measured in tens of
corrections rather than hundreds, and a documented set of mechanic classes it cannot reach.**

That is a genuinely useful tool and a defensible result. The measurement infrastructure built in
Phases 0–2 is what makes the difference between claiming it and demonstrating it — and it is the
part that survives whatever the extraction accuracy turns out to be.
