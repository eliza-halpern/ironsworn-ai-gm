# Move review, round 2 — after the fixes

Same method, stricter protocol: one move per tool call, complete SRD text
always printed. Round 1's errors clustered in the calls where two or three
moves were in view at once.

| # | Move | Verdict | Note |
|---|---|---|---|
| 1 | face_danger | OK | confirmed on full text; commentary adds nothing mechanical |
| 2 | secure_an_advantage | OK | immediate invocation correct |
| 3 | gather_information | FIXED | conditional +1 now an offered bonus |
| 4 | heal | FIXED | method=lowest; "up to +2" and optional clear are choices. Ally targeting still out of scope (O-006) |
| 5 | resupply | OK | |
| 6 | make_camp | FIXED | companions healed; choose(2) uniqueness enforced |
| 7 | undertake_a_journey | FIXED | creates the track; bond bonus is a lookup. Minor: "initial roll only" not enforced |
| 8 | reach_your_destination | FIXED | miss clears to one box and raises the rank |
| 9 | compel | FIXED | immediate named invoke; bond bonus scoped to heart only |
| 10 | sojourn | **NEW BUGS** | focus roll fixed, but the weak-hit option list is missing "Take a quest" (7 vs 8) and its Recuperate omits companions — both introduced by my own fix. "Choose one more if bonded" still a literal count |
| 11 | sojourn_focus | **NEW BUGS** | no provenance span (script only covered chunked moves); bond bonus never converted to the lookup (update script named six moves, this one did not exist yet); miss branch empty where SRD:1177 says "you lose all benefits for that action" |

Mechanical cross-checks run at this point:
- stale bond bonuses: only sojourn_focus
- missing provenance spans: only sojourn_focus
- empty-effect outcomes: 9 total, 7 correctly narrative, 2 real gaps
  (sojourn_focus.miss, companion_endure_harm.weak_hit)
| 12 | draw_the_circle | **NEW** | SRD:1232 "You setup your foe's progress track per the Enter the Fray move" — should create_track, missed in round 1 because the line was in the truncated tail. `bared` still set but never read |
| 13 | forge_a_bond | FIXED | records the named bond, flat tick, weak hit encoded. Reroll still unimplemented (only instance in the system) |
| 14 | test_your_bond | FIXED | clear the bond removes the named entry and the tick, on both branches |
| 15 | aid_your_ally | FIXED | regression reverted; both options narrative, initiative still applies |
| 16 | enter_the_fray | FIXED | creates the named foe track; packs (O-003) and shared party tracks (O-006) remain open |
| 17 | strike | OK | harm model confirmed against SRD:1375 |
| 18 | clash | OK | |
| 19 | turn_the_tide | **NEW BUG, FIXED** | once_per was declared as "fight" but the track type is "combat", so nothing ever reset it — the limit was silently once per character. Scope now names the track type |
