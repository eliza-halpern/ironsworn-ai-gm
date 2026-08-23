# Phase 0: Make the Oracle Replayable

**Goal.** Two engines can be run over identical inputs and produce byte-identical transcripts.

**Why first.** Every later phase compares two implementations. A comparison between two
nondeterministic systems measures nothing. Today the engine reseeds itself from the OS on every
roll and re-asks an LLM on every turn — running it twice gives two different games.

**Size.** Small. Days, not weeks. Nothing here is architectural; it is the groundwork that makes
the architecture testable.

---

## 0.1 Resolve the test/code disagreement

Five tests fail. They are not flaky — they encode a claim the code has abandoned.

**Stale patch target (1 test).** `tests/test_all_moves.py:481` patches `phase1_graph.trigger_suffer_move`;
the module is `agent.graph` since `27e42d7`. Four other test files carry `phase1_*` in docstrings
(`test_logger.py:2`, `test_mechanics.py:2`, `test_models.py:2`, `test_rulebook.py:2`). Mechanical fix.

**Harm-on-miss (4 tests).** `HARM_ON_MISS` / `STRESS_ON_MISS` are empty
([`graph.py:37-38`](../../agent/graph.py#L37)), so `add_miss_consequences` does nothing, but the
tests assert `strike`/`clash`/`battle` deal −2 health and `compel` deals −1 spirit on a miss.

This one is a **decision, not a fix**, and it is the first entry in the golden IR. Ironsworn's
own rules say a miss on Strike means you *"Pay the Price"* — harm is not automatic, it is one
outcome among many on the d100 table. The current code is arguably right and the tests are
vestigial; harm now arrives through `apply_pay_the_price` instead.

Recommended: **delete the four tests, delete the empty dicts and the dead `add_miss_consequences`
path, and record the decision.** Then, in Phase 1, `strike`'s miss branch encodes
`invoke_move: pay_the_price` — which is what the book says and what the code does.

Whatever is chosen, write it down. Phase 3 will score an extractor against this decision, and a
disagreement discovered then will look like an extraction bug rather than an unresolved question.

The book settles it: a miss on Strike says *Pay the Price* (SRD:1377), and harm is one outcome on
that table among many. The empty dicts are right and the tests are vestigial. This is the first
entry in [rules-conformance-audit.md](rules-conformance-audit.md), which now covers 24 further
divergences found by reading the SRD against the code — several considerably larger than this one.

> Every such judgement call gets an entry in `docs/roadmap/decisions.md`: what the book says, what
> the engine does, which one the golden IR encodes, and why. This file is the audit trail for the
> ground truth — without it, Phase 3's score is unfalsifiable.

## 0.2 Inject the RNG

Fourteen call sites draw from the module-global `random`
(`mechanics.py:74,75,76,174,175,327,345`; `graph.py:219,825,1006,1013,1014,1739,1826`; `gm.py:799`).

Thread a `random.Random` instance through instead:

```python
class IronswornMechanics(IMechanics):
    def __init__(self, rulebook=None, rng: random.Random | None = None):
        self._rng = rng or random.Random()
```

`build_turn_graph` takes the same instance so `graph.py`'s oracle draws and the combat remap share
one stream. `IMechanics` gains no new abstract method — the seam is constructor-only, so the ABC
stays system-neutral.

Note that `calculate_odds` and `calculate_progress_odds` are already exact enumerations with no RNG
at all. They are deterministic today and become a zero-cost equivalence check in Phase 2.

**Also worth fixing while here:** the combat remap at [`graph.py:216-219`](../../agent/graph.py#L216)
consumes a second random draw *after* the first roll has already been narrated and pushed to
`_pending_oracle_events`. Even seeded, this makes the transcript self-contradictory. Move the remap
before narration, or drop it into the house overlay in Phase 1.

## 0.3 Record and replay LLM decisions

Dice are not the only nondeterminism. `perceive_intent`, `propose_action`, `narrate_outcome`, and
the Pay-the-Price flavour call at [`graph.py:185-204`](../../agent/graph.py#L185) all hit the API.

Add a decision-tape layer with three modes:

| Mode | Behaviour |
|---|---|
| `live` | Call the API. Current behaviour. |
| `record` | Call the API, append `(call_site, prompt_hash, response)` to a JSONL tape. |
| `replay` | Serve from the tape by `prompt_hash`; raise on a miss. |

The tape belongs at the `gm.client` boundary rather than inside each method, so the flavour call in
`graph.py` — which reaches through `gm.client` directly — is captured too.

This buys two things. Phase 2 can replay a fixed corpus through both engines with the classifier
pinned, isolating *mechanical* divergence from *classification* variance. And the existing
`scripts/simulate_game.py` becomes a corpus generator: run it once in `record` mode, replay it
forever for free.

## 0.4 Pin dependencies and add CI

`requirements.txt` is seven unpinned names. A fresh install today resolves `openai` 3.3.1,
`langgraph` 1.2.11, `pydantic` 2.13.4 — none of which existed when this was written. The suite
passes on them, which is luck worth locking in before it runs out.

Pin exact versions, split `requirements-dev.txt` (pytest, ruff), and add a GitHub Actions workflow
running the suite on push. A green baseline is a precondition for trusting any later comparison.

## 0.5 Golden transcript corpus

With 0.2 and 0.3 in place, generate the corpus Phase 2 will replay:

```bash
python -m scripts.simulate_game --turns 200 --seed 1..N --record tapes/
```

`simulate_game.py` already rotates four "hard-domination" archetypes
([`simulate_game.py:44-60`](../../scripts/simulate_game.py#L44)) to exercise the full move set
rather than collapsing into `narrative_only` — it is already built for coverage. Target ~3,000
turns across ~15 seeds, and check coverage: every one of the 35 moves in `move_mappings` should
appear, plus every suffer chain, every progress-roll move, and at least one `face_death`.

Moves the corpus never reaches are moves Phase 3 cannot score. Record the coverage gaps.

---

## Exit criteria

- [ ] Suite green: 329+ pass, 0 fail. CI enforcing it.
- [ ] `decisions.md` records the harm-on-miss ruling and any others surfaced.
- [ ] `--seed N` replays a 200-turn game twice, byte-identical.
- [ ] Replay mode reproduces a recorded session with zero API calls.
- [ ] ~3,000-turn corpus committed, with a move-coverage report.

## Scope note: what changes and what holds still

Refactoring is in scope everywhere, including here. But Phase 0 has one job — make runs
comparable — and there is a specific reason to keep *rule behaviour* still while doing it.

The corpus recorded in 0.5 is the baseline every later phase is measured against. If rules change
midway through recording it, the corpus describes two different games and is worthless. So:

**Do freely in Phase 0** — fix the PtP text/effect contradiction and the post-narration re-roll
(both are wrong under any reading), thread the RNG, extract the decision tape, restructure
`build_turn_graph`'s closure state, split `app.py`, pin deps, add CI.

**Defer to Phase 1** — the rule corrections in
[rules-conformance-audit.md](rules-conformance-audit.md). Not because they should not happen: they
absolutely should, and they are large. But they land as *data* in the Rule IR, verified against the
book move by move, not as another round of edits to `graph.py`. Fixing them twice is wasted work.

The ordering is therefore: record the corpus against today's behaviour, port to IR, then apply the
audit's fixes as IR changes with the harness showing exactly which turns each one moves. That
sequence turns the audit from a list of assertions into a measured diff.

One consequence worth stating plainly: **the Phase 2 hardcoded-vs-IR comparison will not be 100%
once the audit lands, and should not be.** It will be "100% minus the recorded corrections," and
each correction carries an SRD citation. That list is the record of the engine being made right.
