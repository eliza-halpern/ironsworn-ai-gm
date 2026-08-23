# Phase 1: The Rule IR

**Goal.** A declarative format that can hold a complete RPG system, plus Ironsworn authored into it
from the rulebook.

**IR stands for Intermediate Representation**, borrowed from compilers. A compiler does not
translate source straight to machine code — it goes source → IR → target, because the middle form is
where analysis, transformation and comparison are tractable. The same shape applies here:

```
rulebook (human-readable)  →  Rule IR  →  playable engine (executable)
```

The middle position is the whole point. A PDF cannot be diffed against a Python function, but two
Rule IRs can be diffed against each other — which is precisely the experiment. The IR exists so that
a human reading the book and a pipeline reading the book have the same thing to aim at.

**Why this is the linchpin.** The differential test compares "what the pipeline extracted" against
"what we hardcoded." Those two things have to be the same *kind* of thing. The pipeline emits data;
the hardcoded engine holds control flow. This phase gives both sides a shared representation.

That representation is also the ingestion target. Everything in Phase 3 aims at this schema, and
every accuracy number Phase 3 reports is measured against an instance of it.

---

## 1.1 Design constraints

The format has four jobs, and they pull against each other:

| Job | Implication |
|---|---|
| **Executable** — drives a generic engine | Effects must be a closed, interpretable op set |
| **Diffable** — comparable field by field | Canonical ordering, no free-form code, stable ids |
| **Extractable** — an LLM can fill it from book prose | Structure must mirror how rulebooks present rules |
| **Safe** — hosts LLM-authored content | No `eval`. Sandboxed expressions only |

"Extractable" is the constraint most easily lost. It is tempting to design the schema around how
the current Python is organised — but the extractor reads a *book*, and books present rules as
*trigger → roll → outcome tiers → consequences*. The schema mirrors the book, not `graph.py`.

The safety constraint is where the paper's sandbox belongs. Expressions are evaluated with
`simpleeval` over an AST whitelist, with dice functions registered as callables. This is a Phase 1
dependency, not a later nicety: the resolution schema cannot be data without an evaluator.

---

## 1.2 Layering: how the oracle gets decontaminated

Finding 3.3 in [00-current-state.md](00-current-state.md#33-the-oracle-is-contaminated-with-house-rules):
the engine departs from the book in six known places. Diffed as-is, a correct extraction fails on
every one.

The IR is therefore split into three files, composed at load:

```
ironsworn.canonical.ruleir.json   ← the book. The ONLY thing Phase 3 diffs against.
ironsworn.house.ruleir.json       ← PtP re-weighting, combat remap, mercy bounce.
ironsworn.guards.ruleir.json      ← vow cap, prep cap, tactical cooldown, clarify breakout.
```

The distinction is not stylistic:

- **canonical** — a claim about what the rulebook says. Falsifiable against the PDF. Scored.
- **house** — a deliberate deviation for table feel. Real rules, just not *these* rules. Never scored.
- **guards** — not game rules at all. Agent behaviour: anti-cheese, anti-loop, pacing. These exist
  because an LLM player will spam `secure_an_advantage` forever, which is a property of the agent,
  not of Ironsworn. They travel with the engine and apply to *every* system, so they do not belong
  in a system definition at all — `guards` is a separate concept that happens to share the effect
  vocabulary.

An extractor is never asked to produce `house` or `guards`. Phase 3 scores canonical only.

Splitting these also answers a question the current code cannot: *what does this engine actually
claim Ironsworn says?* Right now that is unanswerable without reading 800 lines of Python.

---

## 1.3 Schema draft

Illustrative, not final. The shape matters more than the spelling.

### System header

```json
{
  "ir_version": "0.1",
  "system": {
    "id": "ironsworn",
    "name": "Ironsworn",
    "layer": "canonical",
    "source": { "title": "Ironsworn Rulebook", "edition": "2018", "license": "CC BY-NC-SA 4.0" }
  }
}
```

### Sheet — the character schema as data

Replaces the hardcoded `IronswornCharacter` ([`core/models.py:101-144`](../../core/models.py#L101))
and the `0..5` / `-6..10` clamps scattered through
[`game/state.py:171-192`](../../game/state.py#L171).

```json
"sheet": {
  "stats": [
    { "id": "edge",   "name": "Edge",   "min": 0, "max": 5, "default": 1,
      "domain": "Quickness, prowess at range" },
    { "id": "heart",  "name": "Heart",  "min": 0, "max": 5, "default": 1 },
    { "id": "iron",   "name": "Iron",   "min": 0, "max": 5, "default": 1 },
    { "id": "shadow", "name": "Shadow", "min": 0, "max": 5, "default": 1 },
    { "id": "wits",   "name": "Wits",   "min": 0, "max": 5, "default": 1 }
  ],
  "resources": [
    { "id": "health",   "min": 0, "max": 5,  "default": 5 },
    { "id": "spirit",   "min": 0, "max": 5,  "default": 5 },
    { "id": "supply",   "min": 0, "max": 5,  "default": 5 },
    { "id": "momentum", "min": -6, "max": 10, "default": 2, "reset": 2,
      "max_expr": "10 - count(conditions)" }
  ],
  "conditions": [
    { "id": "wounded",  "escalates_to": "maimed",    "on_resource_zero": "health" },
    { "id": "shaken",   "escalates_to": "corrupted", "on_resource_zero": "spirit" },
    { "id": "unprepared", "on_resource_zero": "supply" }
  ],
  "tracks": {
    "boxes": 10, "ticks_per_box": 4,
    "ranks": [
      { "id": "troublesome", "ticks_per_mark": 12, "xp": 1 },
      { "id": "dangerous",   "ticks_per_mark": 8,  "xp": 2 },
      { "id": "formidable",  "ticks_per_mark": 4,  "xp": 3 },
      { "id": "extreme",     "ticks_per_mark": 2,  "xp": 4 },
      { "id": "epic",        "ticks_per_mark": 1,  "xp": 5 }
    ]
  }
}
```

`momentum.max_expr` is the data form of `effective_momentum_max`
([`state.py:89-91`](../../game/state.py#L89)) — a sandboxed expression, not Python.

### Resolution profiles — dice as data

Replaces the hardcoded `1d6 + stat + adds` vs `2d10` in
[`mechanics.py:60-160`](../../game/mechanics.py#L60).

```json
"resolution": [
  {
    "id": "action_roll",
    "score": "min(10, 1d6 + $stat + $adds)",
    "challenge": [ "1d10", "1d10" ],
    "tiers": [
      { "id": "strong_hit", "when": "score > c[0] and score > c[1]" },
      { "id": "weak_hit",   "when": "score > c[0] or  score > c[1]" },
      { "id": "miss",       "when": "true" }
    ],
    "modifiers": [
      { "id": "match", "when": "c[0] == c[1]",
        "promotes": { "strong_hit": "opportunity", "miss": "complication" } }
    ]
  },
  {
    "id": "progress_roll",
    "score": "$track.boxes",
    "challenge": [ "1d10", "1d10" ],
    "tiers": "@action_roll.tiers",
    "modifiers": "@action_roll.modifiers"
  }
]
```

Tiers are evaluated in order, first match wins — so `"when": "true"` is the fallthrough. The
`promotes` map is how Ironsworn's Match becomes data instead of the branch at
[`mechanics.py:107-115`](../../game/mechanics.py#L107).

Note this generalises cleanly to other systems: a PbtA 2d6 game is one profile with three
thresholds; a d20 game is one profile with a target-number comparison; a dice-pool game counts
successes. None require engine changes.

### Effects — a closed op vocabulary

This is the heart, and the part that must stay small. Nine ops cover everything currently in
`trigger_suffer_move`, `handle_progress_effects`, and `apply_pay_the_price`:

| Op | Meaning | Replaces |
|---|---|---|
| `adjust` | resource ± value | `state.update_resource` |
| `set` | resource = value | momentum reset |
| `add_condition` / `remove_condition` | conditions | `check_and_apply_conditions` |
| `mark_progress` / `clear_progress` | track ticks | `handle_progress_effects` |
| `roll_table` | oracle / consequence table | `resolve_pay_the_price` |
| `invoke_move` | chain into another move | suffer chains |
| `choose` | player picks from options — **HITL interrupt** | `interrupt()` |
| `grant_option` | fleeting bonus to a later move | Turn the Tide, Secure an Advantage |

`choose` is the one to get right. It is the data form of the paper's central HITL example — *"suffer
−1 momentum, −1 health, or −1 supply?"* — and it maps onto LangGraph's `interrupt()` at
[`graph.py:1571`](../../agent/graph.py#L1571). Making it an effect op rather than engine code means
an extracted system gets human-in-the-loop prompts for free, wherever its book offers a choice.

`grant_option` covers the paper's "fleeting bonus" problem: Secure an Advantage's *+1 to your next
move* currently lives as `state._turn_the_tide_bonus`, a private attribute poked at
[`graph.py:1540-1545`](../../agent/graph.py#L1540). As data it becomes a scoped, expiring modifier.

### Moves

```json
"moves": [
  {
    "id": "face_danger",
    "name": "Face Danger",
    "category": "adventure",
    "trigger": {
      "text": "When you attempt something risky or react to an imminent threat…",
      "stats": ["edge", "heart", "iron", "shadow", "wits"],
      "stat_guidance": {
        "edge": "speed, agility, precision",
        "heart": "charm, loyalty, courage",
        "iron": "aggressive action, strength",
        "shadow": "deception, stealth",
        "wits": "expertise, observation"
      }
    },
    "resolution": "action_roll",
    "outcomes": {
      "strong_hit": {
        "text": "You are successful. Take +1 momentum.",
        "effects": [ { "op": "adjust", "target": "momentum", "value": 1 } ]
      },
      "weak_hit": {
        "text": "You succeed, but face a troublesome cost.",
        "effects": [
          { "op": "choose", "prompt": "Choose your cost", "options": [
            { "label": "-1 momentum", "effects": [ { "op": "adjust", "target": "momentum", "value": -1 } ] },
            { "label": "-1 health",   "effects": [ { "op": "invoke_move", "move": "endure_harm", "args": { "value": 1 } } ] },
            { "label": "-1 spirit",   "effects": [ { "op": "invoke_move", "move": "endure_stress", "args": { "value": 1 } } ] },
            { "label": "-1 supply",   "effects": [ { "op": "adjust", "target": "supply", "value": -1 } ] }
          ] }
        ]
      },
      "miss": {
        "text": "You fail, or your progress is undermined. Pay the Price.",
        "effects": [ { "op": "invoke_move", "move": "pay_the_price" } ]
      }
    },
    "provenance": { "page": 68, "span": [128, 964], "confidence": 1.0, "method": "hand" }
  }
]
```

Two things to notice. The weak-hit `choose` is a *rule from the book* that the current engine does
not implement as a choice at all. And `provenance` is on every node from the start — hand-authored
nodes carry `"method": "hand"`, extracted nodes carry page and character span. Phase 3's review UI
and its error attribution both depend on this field existing before there is anything to attribute.

---

## 1.4 The port

Order matters — each step is checkable against the suite before the next begins.

| Step | Work | Checked by |
|---|---|---|
| 1 | `simpleeval` + dice DSL evaluator | New unit tests; `1d6`, `3d6L1`, `2d10`, `min()/max()` |
| 2 | Sheet schema + generic `Character`/`GameState` over it | `test_models.py`, `test_core_architecture.py` |
| 3 | Resolution profiles + generic mechanics | `test_mechanics.py` — including exact-odds parity |
| 4 | Effect interpreter (9 ops) | New tests per op |
| 5 | Move definitions for all 35 moves | `test_all_moves.py`, `test_rulebook.py` |
| 6 | House + guards overlays | `test_new_features.py` |
| 7 | Apply the audit's Class A–C fixes as IR edits | Harness diff, one correction at a time |

Step 7 is the payoff for the ordering. Each of the 18 corrections in
[rules-conformance-audit.md](rules-conformance-audit.md) is applied as a single IR change, and the
harness reports precisely which turns of the 3,000-turn corpus it moves. A fix to Face Danger's
strong-hit momentum that changes 400 turns is expected; one that changes 3 means the encoding is
wrong. This is not achievable by editing `graph.py`.

The generic engine implements the *same* `IGameState` / `IMechanics` / `IRulebook` ABCs. That is
what the interface layer in [`core/architecture.py`](../../core/architecture.py) was built for, and
it means `graph.py` and `app.py` need no changes to run on IR — they talk to interfaces, not
implementations.

**The hardcoded engine is retired, not preserved.** It was the source material the IR was drafted
from, and once the IR is authored and checked against the SRD that job is finished — see
[D-022](decisions.md). It is *not* needed for Phase 2, which diffs two IRs rather than two
implementations. It survives only until `app.py` is cut over to `agent/turn.py`, and then the rule
logic in `gm.py`, `graph.py`, `mechanics.py` and `core/models.py` is deleted.

This phase is also where the rule corrections land. The port is not a transcription of today's
Python — it is an encoding of [what the book actually says](rules-conformance-audit.md), verified
move by move against the SRD, with each node's `provenance` carrying its SRD line reference. Where
the two disagree, the book wins and the divergence is recorded.

Step 3 has a free, high-signal check worth calling out: `calculate_odds` is an exact enumeration
over all 600 combinations, so the IR-driven engine must reproduce its output *exactly*, for every
(stat, adds) pair, with no statistical tolerance. If the resolution profile is even slightly wrong,
this catches it immediately and points at which tier boundary drifted.

---

## Exit criteria

- [ ] `ironsworn.canonical.ruleir.json` validates against the published JSON Schema.
- [ ] The generic engine passes the full existing test suite, unmodified, driven by the IR.
- [ ] `calculate_odds` output is identical between engines for all (stat 0–5) × (adds 0–5).
- [ ] House and guard behaviour lives in overlays; the canonical layer contains no deviation.
- [ ] Every canonical node carries provenance.
- [ ] A one-page "what this engine claims Ironsworn says" report generates from the canonical IR.
- [ ] Every Class A–C finding in the audit is fixed, with an SRD citation in its provenance.
- [ ] The old Python rule logic is deleted once Phase 2 calibration passes.

## Risks

**The IR cannot express something.** Likely candidates: `battle`'s single-roll fight resolution,
delve site mechanics, asset ability text that modifies other moves' resolution. Mitigation: allow
a typed `escape_hatch` node naming a Python handler, and *count them*. The count is the honest
measure of how far the format actually reaches — a system with 3 escape hatches is a strong result;
one with 20 means the format is wrong. Extracted systems may not use escape hatches at all.

**Over-fitting to Ironsworn.** A format derived from one system will encode its assumptions —
momentum-like resources, tick-based tracks, exactly-three outcome tiers. The mitigation is in
[Phase 4](06-phase-4-unknown-systems.md): hand-author a second, mechanically dissimilar system
early, before the format sets. Doing this at the *end* of Phase 1 rather than after Phase 3 is
strongly recommended — it is cheap, and it is the only thing that will surface the assumptions.
