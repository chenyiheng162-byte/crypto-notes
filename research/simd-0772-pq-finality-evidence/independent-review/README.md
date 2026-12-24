# Independent review of the SIMD 0772 evidence draft (R3-05)

An offline rerun, scope review and fixture extension for the [draft in the parent directory](../README.md) at crypto-notes `0a48c5bb0e06e9c346c5635406d912532f75fbc8`. Everything is synthetic and about an abstract model. It says nothing about consensus security, any implementation or any network.

## Result

- The model results reproduce: 16 of 16 Lean obligations, 38 of 38 cases with all 5 invalid inputs rejected, and all 98 raw receipts byte for byte.
- `check.sh` does **not** pass with the Lean 4.36.0 it pins. The committed proof receipt was made with Lean 4.37.1, and under 4.36.0 the script rejects it. [REVIEW.md](REVIEW.md) has the evidence, seven smaller findings, and a line-by-line reading of the 16 statements.
- The extension adds 107 cases, 63 of them negative, and 6 Lean obligations. The baseline functions agree with an independent reference everywhere it was compared.

## Reproduce

Needs git, Python 3.10+ and [elan](https://github.com/leanprover/elan). After the downloads it runs offline.

```sh
elan toolchain install leanprover/lean4:v4.36.0
git init -q /tmp/crust && git -C /tmp/crust fetch -q --depth 1 https://github.com/Solizardking/Crust.git 78c48dfa9612232755bfd5c9d8ab7ab1c8e88c96 && git -C /tmp/crust checkout -q FETCH_HEAD
CRUST=/tmp/crust/crust research/simd-0772-pq-finality-evidence/independent-review/verify.sh
```

`verify.sh` checks [SHA256SUMS](SHA256SUMS), recomputes every receipt in a temporary directory and compares bytes. It takes about a minute on a GitHub-hosted Linux runner. Crust gives each Lean step 180 seconds, so on a heavily loaded machine an obligation can be reported as failed; the script prints the reason.

## What was checked

The three kinds of evidence are separate sections of [review-receipt.json](receipts/review-receipt.json).

**Exhaustive, on small domains** (133,234 comparisons, 0 disagreements)

- `sixty_percent` for every stake up to every total up to 60.
- Four identities, every weight 0 to 3, every pair of voter sets: 65,536 pairs. Both sets reach 60% in 11,659 of them. The one-fifth overlap bound held in all of those and was exact in 120.
- Three identities, every weight 0 to 3 in both epochs, every voter set, through the joint rule.
- Every list of 5 ballots over 6 ids, including repeats and unknown ids.
- Every arrival sequence of 4 proofs with labels 0 to 5, valid or not.
- All rows of the boolean functions.

**Sampled, fixed seed** (36,000 comparisons, 0 disagreements): thresholds, tallies, ballots and epoch labels across u64, weighted towards the overflow boundaries.

**Theorems**, proved in Lean 4.36.0 over unbounded `Nat` ([spec](spec/labelled_evidence.crust), [receipt](receipts/labelled_evidence.receipt.json)):

- `executable_quorums_share_one_fifth`: the one-fifth bound for the model's own tallies over any six weights and any two voter sets. The baseline assumes `wA + wB <= total + overlap`; here that is derived.
- `adjacent_direct_proofs_share_one_fifth`: the same bound between proofs for epochs E and E+1, on the E+1 record they share.
- `u64_safe_domain`: when `stake <= total <= 3689348814741910323`, neither product in the threshold test overflows.
- `assertion_needs_each_condition`, `repeated_ballot_counts_once`, `missing_epoch_two_stops_reporting`.

**Fixtures** ([fixtures.json](fixtures.json)) run through `crust eval`: exact thresholds and one unit either side, rounding, u64 limits, zero weights, repeated and unknown voters, skipped, repeated, shifted and reordered epochs, wrong record labels, and single-epoch evidence mixed into a joint chain. The `slots` group gives every identity, ballot slot and arrival slot its own weight or position, so reading the wrong one changes the answer; I added it after changing single tokens in the models showed that the first 74 cases missed such swaps. Both batches of expected results were committed before their first run, and all 74 and then all 33 matched.

**Fault injection**: 24 deliberate faults in the models, all caught by the fixtures. Seven of the 13 faults in the baseline model pass all 38 baseline cases. My first version of one fault (`gap-skipped`) had no effect on the function under test, so I moved it.

The baseline takes signer sets and per-epoch verdicts as finished inputs, so repeated voters and epoch labels needed a small extra model, [labelled_evidence.crust](model/labelled_evidence.crust). The reference, [reference.py](reference.py), uses exact fractions and sets and shares no code with Crust.

## Limits

- The extra model is my reading of the pinned SIMD text, not taken from an implementation.
- Exhaustive results hold only for the domains listed. Samples prove nothing beyond the samples.
- The theorems do not cover u64 overflow. They cover six identities and four epochs, not arbitrary numbers.
- The exhaustive and sampled checks call the evaluator behind `crust eval` in one process. Only the fixtures go through the command itself.
- Whether a ballot is valid is an input. No signature, ancestry, replay, stake selection or networking is modelled.
- `crust prove`, its Lean code generator and the evaluator are trusted, not reviewed.
- The author of the review is not the author of the baseline, but both used AI tools. This review was written and run with AI assistance (Claude).
