# Review of the SIMD 0772 evidence draft

Reviewed revision: crypto-notes `0a48c5bb0e06e9c346c5635406d912532f75fbc8`. Paths below are relative to `research/simd-0772-pq-finality-evidence/`. Nothing in the baseline was changed.

## Findings

**1. `check.sh` fails with the Lean version it pins.** With Lean 4.36.0 as elan's default, it stops at `check.sh:52` with exit code 2:

```text
obligation quorum_intersection_at_least_one_fifth: axiom list differs on re-check
```

The committed Lean receipt was made with Lean 4.37.1, not 4.36.0. Its own `checker.version` says `4.37.1`, and the four `omega` lemmas list `Classical.choice`, which 4.36.0 does not need for them.

| elan default | `check.sh` | SHA-256 of a fresh proof receipt |
|-|-|-|
| 4.36.0 (Linux x86_64, macOS arm64) | exit 2 | `cd8b84f4736eeac9e04acf13296375a85843af1dce27f06e7b5caf023f773490` |
| 4.37.1 (Linux x86_64, macOS arm64) | exit 0 | `b0394e3d7334ad947a15a3368c578869ebfa9313959a5dd51530052afeb19e96`, the committed bytes |

Three things hid this:

- `check.sh:16` prints the version from `elan run leanprover/lean4:v4.36.0`, but `crust prove` runs `~/.elan/bin/lean`, which follows elan's default. The log says 4.36.0 whichever version proves.
- `check.sh:58-60` prints `checker_version` from the kernel evidence. In the pinned Crust that field is a constant (`conformance/aristotle.py:65`), not a measurement.
- `README.md:57` asks for Lean 4.36.0 on `PATH`. The prover looks at `CRUST_LEAN`, then `~/.elan/bin/lean`, and only then at `PATH`.

All 16 obligations are proved under both versions, so no result is lost. What is wrong is the provenance in `README.md:40`, `EVIDENCE.md:15` and `sources.json`, and the axiom column in `EVIDENCE.md:19-22`. Suggested fix: export `CRUST_LEAN` in `check.sh` and regenerate the receipt. A 4.36.0 receipt is in [receipts/baseline-lean-4.36.0.receipt.json](receipts/baseline-lean-4.36.0.receipt.json).

**2. One supplied proof does not compile.** Lean rejects the proof of `reporting_is_monotone_backwards` (`spec/pq_finality_model.crust:125`). `crust prove` then tries `by decide`, which works, so the obligation is proved, but not by the proof in the file. The committed receipt records the refusal; `EVIDENCE.md:31` does not mention it. Ending the proof with `exact ⟨h.1, h.1.1, h.1.1.1⟩` makes it compile in 4.36.0.

**3. Two checks in `check.sh` cannot fail.**

- `check.sh:68` is `diff ... && echo ...`. Under `set -e` a failing `diff` on the left of `&&` does not stop the script, so two different runs would only lose a line of output.
- `check.sh:69` compares the summary and none of the 98 raw receipts. It also writes fresh raw receipts over the committed ones, contrary to `check.sh:6`. I changed a value in `receipts/eval/QI-01.json`: the check still reported a match and silently restored the file.

The raw receipts themselves are fine: all 98 match a fresh run byte for byte, and `run_review.py` now compares them.

**4. `commitment_alone_is_not_finality` covers one input, not all.** Its statement (`spec/pq_finality_model.crust:132`) quantifies over `p s t` and never uses them; it says only that (true, false, false, false) gives false. `EVIDENCE.md:32` files it under "all boolean inputs, finite domain". More generally, the FN cases and the three obligations on this predicate would still pass if the predicate ignored the commitment, the proof of possession or the signature. The new obligation `assertion_needs_each_condition` covers all 16 rows.

**5. The 38 cases miss some arithmetic faults.** Every joint-epoch case has total 100 in both epochs. The cases therefore still pass if the threshold is rounded down to an integer, if the total is divided before multiplying, or if the E+1 stake is measured against the total of E. They also pass if `overlap6` (`model/pq_finality_evidence.crust:57`) uses another identity's weight for aster, dogwood, elm or fir, because the overlap cases only ever put birch or cedar in both sets. The new fixtures catch all of these.

**6. The u64 statements are too broad.**

- `README.md:50` says all weights are at most 100. RJ-04 uses 2^64-1.
- `spec/pq_finality_model.crust:9` says `check.sh` records the bound. It does not.
- `model/pq_finality_evidence.crust:65-66` says `union_slack` is nonnegative exactly when the inputs are consistent. `union_slack(2^64-1, 1, 2^64-1, 1)` is consistent with slack 0 and is rejected, because `total + overlap` overflows first.

**7. Two modelling steps are described but not modelled.**

- EC-06 is described as a late proof filling a gap (`EXAMPLES.md:69`). Its input is identical to EC-01; the model has no arrival order.
- `EXAMPLES.md:21` says S is computed as voted and admitted in both epochs. The runner reads S from the fixture. I recomputed it for the six cases that carry one, and all six are right.

**8. An empty record passes.** With total 0 the test is `0 >= 0`, so `direct_proof(0, 0, 0, 0)` is true. This follows the proposal's formula. A nonzero total should be listed among the assumptions in `EXAMPLES.md`.

## What the 16 obligations say

"Point" means fixed inputs, "table" means every input of a finite boolean domain, "general" means all natural numbers. Axioms are those reported by Lean 4.36.0.

| Obligation | Reach | What it establishes | Axioms |
|-|-|-|-|
| `quorum_intersection_at_least_one_fifth` | general | Arithmetic on four numbers. Assumes `wA + wB <= total + overlap`; no sets or tallies appear | propext, Quot.sound |
| `quorum_intersection_via_threshold_fn` | general | The same with `sixty_percent`; same assumption | propext, Quot.sound |
| `small_overlap_rules_out_two_quorums` | general | Contrapositive of the first, not separate evidence | propext, Quot.sound |
| `overlap_exceeds_part_below_one_fifth` | general | `5*part < total <= 5*overlap` gives `part < overlap`. Nothing about honesty, as the note says | propext, Quot.sound |
| `joint_rule_rejects_60_and_59` | point | Two evaluations | none |
| `joint_rule_accepts_60_and_60` | point | One evaluation | none |
| `joint_rule_rejects_59_and_60` | point | One evaluation | none |
| `joint_rule_implies_single_epoch` | general | A conjunction implies its first half. Compares tallies of the same S; JE-02 shows raw voters are a different matter | propext |
| `counted_weight_scope` | general | Unfolds the definition of `counted` | propext |
| `gap_stops_later_reporting` | table | A gap at epoch 2 only. A gap at 3 is covered by a fixture, not by an obligation | propext |
| `first_gap_stops_all_reporting` | table | A gap at epoch 1, stated for `reported1` and `reported4` | propext |
| `unbroken_chain_reports` | point | Two evaluations. The comment at `spec/pq_finality_model.crust:116` reads as a general rule | none |
| `reporting_is_monotone_backwards` | table | As described; see finding 2 | none |
| `commitment_alone_is_not_finality` | point | One evaluation; see finding 4 | none |
| `signatures_without_thresholds_are_not_finality` | point | One evaluation | none |
| `all_four_conditions_support_assertion` | point | One evaluation | none |

The prose is otherwise careful. I found no sentence claiming a safety proof of Alpenglow, network-wide security, liveness or endorsement, and "finite checks or small structural facts" in `README.md:40` is a fair description.

## Nat in Lean, u64 in the executable

The proofs are over unbounded `Nat`; `crust eval` uses checked `u64`. They agree while `5 * stake` and `3 * total` fit. When `stake <= total`, `total <= 3689348814741910323` is enough (`u64_safe_domain`). Above that the executable can reject an input that the Lean definition accepts, for example a unanimous vote at 3689348814741910324 (fixture U-06). In every compared case the difference was a typed error, never a wrong verdict.

Two smaller differences: `&&` stops early, so an overflow in the second tally is reported only if the first tally passes (U-14, U-15); and `Nat` subtraction stops at 0 where `u64` gives an error, which matters only for `union_slack`, a function the spec leaves out.

## Sources

Checked read-only against GitHub on 2026-12-24.

| Entry | Result |
|-|-|
| SIMD 0772 at `22a89cb` | Git blob `a8396da7…` and SHA-256 `956b6c83…` match; merge time and commit match. The threshold rule, definition of S, continuity rule, message layout and registration sizes in `SOURCES.md` match the text |
| Dependency statuses | 0326 Review, 0357 Activated, 0759 Idea: match at that commit |
| Crust `78c48df` | Commit exists; launcher SHA-256 `3633d642…` matches |
| Crust `c8009ac` to `78c48df` | The diff also touches `examples/launchpad/CHALLENGE.md`, `site/` and one test file, which `SOURCES.md:11` leaves out. None is compiler code |
| Lean v4.36.0 | Tag points to `611c117b…`: match. Not the version that made the receipt (finding 1) |
| pqai `4b21567`, crypto-notes `984bdd4` | Commits and the cited pqai paths exist |
| svm-000002 chapter 8 | Describes the signed message as `SOURCES.md:46` says |
| FIPS 204; the svm-000005 result cited in `CONCEPTS.md:16` | Not assessed |

## Checklist

Decisions for the items in `REVIEW-CHECKLIST.md`.

| Section | Decision |
|-|-|
| Statement scope | Reproduced, with findings 4 and 6 |
| Assumptions | Reproduced. Add the nonzero total (finding 8) |
| Source fidelity | Reproduced |
| Crust `78c48df` with Lean 4.36.0, `check.sh` passes | **Not reproduced** (finding 1). The parts pass on their own: 16 of 16 obligations, 38 of 38 cases, all 5 invalid inputs rejected |
| Shared function bodies agree | Reproduced by a second method: the typed Crust IR of the nine functions is identical |
| Receipt digests match `EVIDENCE.md` | Reproduced for the committed files. A fresh proof receipt matches only under Lean 4.37.1 |
| Fixtures contain only invented data | Reproduced |
| Promotion | Owner's decision |
