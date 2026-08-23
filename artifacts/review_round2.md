# Move review, round 2 — strict reclassification

One move per call, complete SRD text. Verdicts use a strict standard:

**COMPLETE** — every stated mechanical rule in the entry is encoded.
**GAP** — at least one stated mechanical rule is not encoded, *regardless of
size, and regardless of whether it maps to a recorded open question*.

The first pass through this table used FIXED to mean "the thing I set out to
fix is fixed", which is a different claim, and let three moves be filed as done
while their notes described unencoded rules. The softening words — "minor",
"arguably", "only one instance", "out of scope" — were each doing work they
should not have been.

| # | Move | Verdict | Round-1 fixes | Remaining gap |
|---|---|---|---|---|
| 1 | face_danger | COMPLETE | — | |
| 2 | secure_an_advantage | COMPLETE | landed | |
| 3 | gather_information | COMPLETE | landed | |
| 4 | heal | **GAP** | landed | "take or **give** up to +2 health" — ally targeting unencoded |
| 5 | resupply | **GAP** | — | party shares one supply track (SRD:1015) |
| 6 | make_camp | **GAP** | landed | allies: one roll for the group, each chooses (SRD:1039) |
| 7 | undertake_a_journey | **GAP** | landed | bond bonus applies to the **initial roll only**; not enforced |
| 8 | reach_your_destination | **GAP** | landed | allies: one roller, only they get the mechanical benefit |
| 9 | compel | COMPLETE | landed | |
| 10 | sojourn | **GAP** | partly | weak-hit list missing "Take a quest"; companions inconsistent; "choose one more if bonded" is a literal count |
| 11 | sojourn_focus | **GAP** | new move | miss branch empty (SRD:1177 "you lose all benefits"); bond bonus never converted; no provenance span |
| 12 | draw_the_circle | **GAP** | landed | SRD:1232 — should create the foe track; `bared` set but never read |
| 13 | forge_a_bond | **GAP** | landed | allies: each marks a tick, only the roller takes the benefit |
| 14 | test_your_bond | **GAP** | landed | allies: one roller |
| 15 | aid_your_ally | **GAP** | reverted | the whole move targets an ally, which is unmodelled (O-006) |
| 16 | enter_the_fray | **GAP** | landed | packs (O-003); shared party tracks (O-006) |
| 17 | strike | COMPLETE | — | |
| 18 | clash | COMPLETE | — | |
| 19 | turn_the_tide | COMPLETE | landed + fixed this round | |
| 20 | end_the_fight | **GAP** | landed | "only after a strong hit on a preceding move" is a hard gate; strong hit grants initiative if other foes remain |
| 21 | battle | **GAP** | — | allies: one roller, others Aid Your Ally |
| 22 | endure_harm | **GAP** | landed | debility options need guards — "if already marked, you have no choice" |
| 23 | face_death | COMPLETE | landed | |
| 24 | companion_endure_harm | **GAP** | partly | `companion_health` hardcoded to 0; weak-hit out-of-action missing; death-on-a-1 rule; overflow to momentum |
| 25 | endure_stress | **GAP** | landed | miss offers shaken but not **corrupted**; same missing guards as #22 |
| 26 | face_desolation | COMPLETE | landed | |
| 27 | out_of_supply | **GAP** | crash fixed | guard always true (charges on first exhaustion); nothing invokes the move; "cannot increase supply while unprepared" |
| 28 | face_a_setback | **GAP** | partly | option 3 still a negative mark_progress no-op; "no choice if all tracks at 0" |
| 29 | swear_an_iron_vow | **GAP** | landed | SRD:1793 — a miss blocks Reach a Milestone until the obstacle is resolved |
| 30 | fulfill_your_vow | COMPLETE | landed | (ordering is fragile but correct) |
| 31 | forsake_your_vow | **GAP** | crash fixed | `rank_stress` hardcoded to 2; a troublesome vow should cost 1, an epic vow 5 |
| 32 | reach_a_milestone | COMPLETE | — | |
| 33 | advance | **GAP** | crash fixed | spending XP is a no-op — `award_xp` clamps `max(0, amount)` |
| 34 | write_your_epilogue | COMPLETE | — | |
| 35 | pay_the_price | COMPLETE | landed | |
| 36 | ask_the_oracle | **GAP** | — | match rule is noted in prose but not mechanical (1d100 cannot see paired dice) |

## Counts

| | Count |
|---|---:|
| COMPLETE | 13 |
| GAP | 23 |

Of the 23 gaps:

| Kind | Count | Moves |
|---|---:|---|
| Party / ally rules, unmodelled by decision (O-006) | 8 | 5, 6, 8, 13, 14, 15, 16, 21 |
| Real unfixed gaps | 15 | 4, 7, 10, 11, 12, 20, 22, 24, 25, 27, 28, 29, 31, 33, 36 |

The first group is a recorded scope decision, but it is still a gap: eight moves
carry stated rules the engine does not implement. Filing them as "out of scope"
made them invisible in the count, which is how "9 clean, 15 fixed" was reached.

## What the reclassification changes

The first tally read **9 clean / 15 fixed / 13 new findings**, which implies a
mostly-correct golden IR with some fresh breakage. The strict tally reads
**13 complete / 23 with gaps**.

Both describe the same data. The difference is entirely in whether a noted-then-
dismissed gap counts. It should: the golden IR is the answer key an extraction
is scored against, and a rule it does not encode is a rule the extractor will be
marked wrong for encoding correctly.
