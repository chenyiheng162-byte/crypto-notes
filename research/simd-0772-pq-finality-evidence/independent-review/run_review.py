#!/usr/bin/env python3
"""Run the independent review checks offline and write deterministic receipts.

    CRUST=/path/to/Crust/crust CRUST_LEAN=/path/to/lean-4.36.0 python3 run_review.py --out DIR

Writes DIR/review-receipt.json, which keeps exhaustive checks, sampled tests and theorems
in separate sections, and the two Lean receipts it refers to. No timestamps, paths or host
names go into any of them. Exit code 0 means every check held.
"""
import argparse
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import reference as ref

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
CRUST_PIN = "78c48dfa9612232755bfd5c9d8ab7ab1c8e88c96"
LEAN_PIN = "4.36.0"
MODELS = {"baseline": BASE / "model/pq_finality_evidence.crust",
          "labelled": HERE / "model/labelled_evidence.crust"}
SPEC = HERE / "spec/labelled_evidence.crust"
SEED = "simd-0772-review-1"
SAMPLES = 4000

crust = Path(os.environ.get("CRUST") or shutil.which("crust") or "").resolve()
if not crust.is_file():
    sys.exit("set CRUST=/path/to/Crust/crust")
sys.path[:0] = [str(crust.parent / "sdk/crust-native"), str(crust.parent)]
from compiler.ir import lower_module  # noqa: E402
from compiler.spec import check_spec, parse_spec_source  # noqa: E402
from compiler.typecheck import check_module  # noqa: E402
from compiler import ast_nodes as A  # noqa: E402
from sandbox import CODES, SandboxError, run as sandbox_run  # noqa: E402
from sandbox.compile import compile_source  # noqa: E402
from sandbox.evaluator import Evaluator  # noqa: E402


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


class Model:
    """One Crust source compiled once and run by the evaluator behind `crust eval`."""

    def __init__(self, source):
        self.source = source
        self.ir = compile_source(source)[0]

    def __call__(self, fn, *args):
        try:
            return ("ok", Evaluator(self.ir).call(fn, args))
        except SandboxError as err:
            return ("error", err.kind)


class Fast(Model):
    """Same evaluator with the module validated once instead of once per call."""

    def __init__(self, source):
        super().__init__(source)
        self.ev = Evaluator(self.ir)

    def __call__(self, fn, *args):
        self.ev.fuel_used = 0
        try:
            return ("ok", self.ev.call(fn, args))
        except SandboxError as err:
            return ("error", err.kind)


# ---------------------------------------------------------------- fixtures

def outcome(receipt):
    o = receipt["outcome"]
    return ("ok", o["value"]["value"]) if o["status"] == "ok" else ("error", o["kind"])


def fixture_holds(case, call):
    """Run one case; `call(model, fn, args)` returns an outcome. Returns (holds, observed)."""
    if case["kind"] == "call":
        got = call(case["model"], case["fn"], case["args"])
        want = ("ok", case["expect"]["value"]) if "value" in case["expect"] else ("error", case["expect"]["error"])
        return got == want and type(got[1]) is type(want[1]), list(got)
    direct = [call(case["model"], "linked_direct", p) for p in case["proofs"]]
    flat = [x for p, d in zip(case["proofs"], direct) for x in (p[0], d[1])]
    last = call(case["model"], "last_from_labels", flat)
    seen = {"direct": [d[1] for d in direct], "last": last[1]}
    return seen == case["expect"], seen


def run_fixtures(cases):
    """Through the `crust eval` command, one process per call."""
    digests = []

    def call(model, fn, args):
        done = subprocess.run([sys.executable, str(crust), "eval", str(MODELS[model]), fn, json.dumps(args)],
                              capture_output=True, text=True)
        receipt = json.loads(done.stdout)
        digests.append(sha(done.stdout))
        return outcome(receipt)

    rows = []
    for case in cases:
        start = len(digests)
        holds, seen = fixture_holds(case, call)
        rows.append({"id": case["id"], "group": case["group"], "negative": case["negative"],
                     "observed": seen, "as_expected": holds, "crust_eval_sha256": digests[start:]})
    groups = {}
    for r in rows:
        g = groups.setdefault(r["group"], {"cases": 0, "as_expected": 0, "negative": 0})
        g["cases"] += 1
        g["as_expected"] += r["as_expected"]
        g["negative"] += r["negative"]
    return {"cases": len(rows), "as_expected": sum(r["as_expected"] for r in rows),
            "negative_cases": sum(r["negative"] for r in rows), "crust_eval_calls": len(digests),
            "by_group": groups, "results": rows}


def replay_baseline():
    """Baseline cases again, comparing all raw receipts byte for byte with the committed ones."""
    spec = importlib.util.spec_from_file_location("baseline_runner", BASE / "run_fixtures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    source, seen, differing = MODELS["baseline"].read_text(), 0, []

    class Replay:
        def call(self, name, fn, args):
            nonlocal seen
            receipt = sandbox_run(source, fn, args).receipt
            fresh = json.dumps(receipt, sort_keys=True, indent=2) + "\n"
            seen += 1
            if (BASE / "receipts/eval" / f"{name}.json").read_text() != fresh:
                differing.append(name)
            return receipt

    cases = json.loads((BASE / "fixtures/fixtures.json").read_text())["cases"]
    passed = sum(mod.run_case(Replay(), c)["pass"] for c in cases)
    derived = [c["id"] for c in cases if c["kind"] == "joint" and
               c["signerSet"] != [v and e > 0 and n > 0 for v, e, n in zip(c["voterFlags"], c["epochE"], c["epochN"])]]
    return {"cases": len(cases), "passed": passed, "raw_receipts_compared": seen,
            "raw_receipts_committed": len(list((BASE / "receipts/eval").glob("*.json"))),
            "raw_receipts_differing": differing,
            "joint_cases_whose_signer_set_is_not_voters_admitted_in_both": derived}, mod, cases


# ------------------------------------------------- exhaustive and sampled comparison

class Tape:
    """Counts model/reference comparisons and hashes every (call, outcome) line."""

    def __init__(self):
        self.n, self.bad, self.h, self.errors = 0, [], hashlib.sha256(), 0

    def compare(self, call, got, want):
        self.n += 1
        self.errors += want[0] == "error"
        self.h.update(f"{call} {got}\n".encode())
        if got != want or type(got[1]) is not type(want[1]):
            self.bad.append(f"{call}: model {got}, reference {want}")

    def report(self, domain, **more):
        return {"domain": domain, "comparisons": self.n, "disagreements": len(self.bad),
                "first_disagreements": self.bad[:3], "expected_errors": self.errors,
                "transcript_sha256": self.h.hexdigest(), **more}


def subsets(n):
    return list(itertools.product((False, True), repeat=n))


def flags(*cols):
    return [x for row in zip(*cols) for x in row]


def exhaustive(base, lab):
    out = {}
    t = Tape()
    for whole in range(61):
        for stake in range(whole + 1):
            t.compare(("sixty_percent", stake, whole), base("sixty_percent", stake, whole), ref.meets_sixty(stake, whole))
    out["threshold_grid"] = t.report("sixty_percent for every 0 <= stake <= total <= 60")

    t, pairs, quorum_pairs, violations, tight = Tape(), 0, 0, 0, 0
    pad_w, pad_s = (0, 0), (False, False)
    threshold = {}
    for w in itertools.product(range(4), repeat=4):
        whole = ref.total(w)[1]
        t.compare(("total6", w), base("total6", *w, *pad_w), ("ok", whole))
        weigh = {}
        for s in subsets(4):
            members = {i for i, x in enumerate(s) if x}
            got = base("stake6", *flags(s + pad_s, w + pad_w))
            t.compare(("stake6", s, w), got, ref.tally(members, w))
            key = (got[1], whole)
            if key not in threshold:
                threshold[key] = base("sixty_percent", *key)
                t.compare(("sixty_percent", *key), threshold[key], ref.meets_sixty(*key))
            weigh[s] = (got[1], threshold[key][1], members)
        for a, b in itertools.product(subsets(4), repeat=2):
            pairs += 1
            both = ref.tally(weigh[a][2] & weigh[b][2], w)
            got = base("overlap6", *flags(a + pad_s, b + pad_s, w + pad_w))
            t.compare(("overlap6", a, b, w), got, both)
            if weigh[a][1] and weigh[b][1]:
                quorum_pairs += 1
                violations += 5 * got[1] < whole
                tight += 5 * got[1] == whole and whole > 0
    out["quorum_pairs"] = t.report(
        "4 identities, every weight 0..3 (256 records), every pair of voter sets (65536 pairs)",
        set_pairs=pairs, pairs_both_at_sixty_percent=quorum_pairs,
        one_fifth_bound_violations=violations, pairs_exactly_at_one_fifth=tight)

    t = Tape()
    direct = empty = 0
    records = list(itertools.product(range(4), repeat=3))
    for e, n in itertools.product(records, repeat=2):
        for s in subsets(3):
            ballots = [i + 1 if x else 0 for i, x in enumerate(s)] + [0, 0]
            args = (*ballots, *e, 0, *n, 0)
            got = lab("joint_from_ballots", *args)
            t.compare(("joint_from_ballots", args), got, ref.ballots_joint(ballots, (*e, 0), (*n, 0)))
            direct += got[1] is True
            empty += got[1] is True and not any(ballots)
    out["joint_records"] = t.report(
        "3 identities, every weight 0..3 in both epochs, every voter set (32768 cases)",
        accepted=direct, accepted_without_any_ballot=empty)

    t = Tape()
    rec = (3, 1, 2, 0)
    for ballots in itertools.product(range(6), repeat=5):
        t.compare(("set_tally", ballots), lab("set_tally", *ballots, *rec), ref.ballots_tally(ballots, rec))
    out["ballot_lists"] = t.report("every list of 5 ballots over ids 0..5, weights 3, 1, 2, 0 (7776 lists)")

    t = Tape()
    for seq in itertools.product(itertools.product(range(6), (False, True)), repeat=4):
        flat = [x for p in seq for x in p]
        t.compare(("last_from_labels", flat), lab("last_from_labels", *flat), ref.last_reported(seq))
    out["proof_sequences"] = t.report("every arrival sequence of 4 proofs, labels 0..5, valid or not (20736 sequences)")

    t = Tape()
    for row in itertools.product((False, True), repeat=4):
        t.compare(("last_reported_epoch", row), base("last_reported_epoch", *row), ref.last_reported(enumerate(row, 1)))
        for k in range(1, 5):
            t.compare((f"reported{k}", row[:k]), base(f"reported{k}", *row[:k]), ("ok", all(row[:k])))
        t.compare(("finality_assertion_supported", row), base("finality_assertion_supported", *row), ("ok", all(row)))
    out["boolean_tables"] = t.report("all 16 rows of reported1..4, last_reported_epoch and finality_assertion_supported")
    return out


class Draw:
    """Fixed-seed stream from SHA-256, so samples do not depend on the Python version."""

    def __init__(self, label):
        self.label, self.i = f"{SEED}/{label}", 0

    def below(self, n):
        self.i += 1
        return int.from_bytes(hashlib.sha256(f"{self.label}/{self.i}".encode()).digest(), "big") % n

    def u64(self):
        """Half of the draws sit near an overflow boundary; the rest cover every bit length."""
        if self.below(2):
            centre = (ref.U64, ref.U64 // 3, ref.U64 // 5, ref.U64 // 6)[self.below(4)]
            return min(ref.U64, max(0, centre - 3 + self.below(7)))
        return self.below(2 ** (1 + self.below(64)))


def sampled(base, lab):
    out = {}
    d, t = Draw("threshold"), Tape()
    for _ in range(SAMPLES):
        whole = d.u64()
        edge = -(-3 * whole // 5)
        stake = d.u64() if d.below(3) == 0 else max(0, edge - 1 + d.below(3))
        t.compare(("sixty_percent", stake, whole), base("sixty_percent", stake, whole), ref.meets_sixty(stake, whole))
    out["threshold_u64"] = t.report("sixty_percent on u64, two thirds within one unit of 60%")

    d, t = Draw("direct"), Tape()
    for _ in range(SAMPLES):
        a = [d.u64() for _ in range(4)] if d.below(2) else [d.below(200) for _ in range(4)]
        t.compare(("direct_proof", a), base("direct_proof", *a), ref.both_epochs(*a))
    out["direct_proof"] = t.report("direct_proof on u64 and on small values")

    d, t = Draw("slack"), Tape()
    for _ in range(SAMPLES):
        a = [d.u64() for _ in range(4)] if d.below(2) else [d.below(100) for _ in range(4)]
        t.compare(("union_slack", a), base("union_slack", *a), ref.slack(*a))
    out["union_slack"] = t.report("union_slack on u64 and on small values")

    d, t, quorums, violations = Draw("six"), Tape(), 0, 0
    for _ in range(SAMPLES):
        top = 2 ** (1 + d.below(61))
        w = [d.below(top) for _ in range(6)]
        a, b = ([bool(d.below(4)) for _ in range(6)] for _ in range(2))
        sa, sb = ({i for i, x in enumerate(s) if x} for s in (a, b))
        got = [base("total6", *w), base("stake6", *flags(a, w)), base("stake6", *flags(b, w)),
               base("overlap6", *flags(a, b, w))]
        for g, want in zip(got, (ref.total(w), ref.tally(sa, w), ref.tally(sb, w), ref.tally(sa & sb, w))):
            t.compare(("six", a, b, w), g, want)
        whole, x, y, both = (g[1] for g in got)
        if ref.meets_sixty(x, whole) == ref.meets_sixty(y, whole) == ("ok", True):
            quorums += 1
            violations += 5 * both < whole
    out["six_identity_quorums"] = t.report("6 identities, weights below 2^1 to 2^61, two random voter sets",
                                           pairs_both_at_sixty_percent=quorums, one_fifth_bound_violations=violations)

    d, t = Draw("joint"), Tape()
    for _ in range(SAMPLES):
        ballots = [d.below(6) for _ in range(5)]
        top = 2 ** (1 + d.below(64))
        e, n = ([0 if d.below(5) == 0 else d.below(top) for _ in range(4)] for _ in range(2))
        t.compare(("joint", ballots, e, n), lab("joint_from_ballots", *ballots, *e, *n), ref.ballots_joint(ballots, e, n))
    out["joint_from_ballots"] = t.report("5 ballots with repeats and unknown ids, weights below 2^1 to 2^64")

    d, t = Draw("link"), Tape()
    for _ in range(SAMPLES):
        e = d.u64()
        n = max(0, min(ref.U64, e - 1 + d.below(4)))
        a = [e, n, *(d.below(120) for _ in range(4))]
        t.compare(("linked_direct", a), lab("linked_direct", *a), ref.linked(*a))
    out["linked_direct"] = t.report("epoch labels over u64, second label from E-1 to E+2")
    return out


# ---------------------------------------------------------------- fault injection

FAULTS = [
    # (id, model, exact source text, replacement, what the change means)
    ("strict-threshold", "baseline", "    5 * stake >= 3 * total", "    5 * stake > 3 * total", "exactly 60% no longer passes"),
    ("round-down", "baseline", "    5 * stake >= 3 * total", "    5 * stake + 4 >= 3 * total", "threshold rounded down to an integer"),
    ("divide-first", "baseline", "    5 * stake >= 3 * total", "    stake >= total / 5 * 3", "integer division before multiplying"),
    ("majority", "baseline", "    5 * stake >= 3 * total", "    2 * stake >= total", "50% in place of 60%"),
    ("epoch-e-only", "baseline", "sixty_percent(stakeE, totalE) && sixty_percent(stakeN, totalN)", "sixty_percent(stakeE, totalE)", "second tally dropped"),
    ("either-epoch", "baseline", "sixty_percent(stakeE, totalE) && sixty_percent(stakeN, totalN)", "sixty_percent(stakeE, totalE) || sixty_percent(stakeN, totalN)", "one epoch is enough"),
    ("wrong-total", "baseline", "sixty_percent(stakeN, totalN)", "sixty_percent(stakeN, totalE)", "E+1 stake measured against the total of E"),
    ("pooled-epochs", "baseline", "sixty_percent(stakeE, totalE) && sixty_percent(stakeN, totalN)", "sixty_percent(stakeE + stakeN, totalE + totalN)", "both epochs pooled into one ratio"),
    ("no-commitment", "baseline", "commitmentRecorded && popVerified && signatureValid", "popVerified && signatureValid", "commitment ignored"),
    ("no-possession", "baseline", "commitmentRecorded && popVerified && signatureValid", "commitmentRecorded && signatureValid", "proof of possession ignored"),
    ("no-signature", "baseline", "commitmentRecorded && popVerified && signatureValid", "commitmentRecorded && popVerified", "signature ignored"),
    ("no-thresholds", "baseline", "signatureValid && thresholdsMet", "signatureValid", "thresholds ignored"),
    ("overlap-weight-swap", "baseline", "counted(a6 && b6, w6)", "counted(a6 && b6, w5)", "overlap uses the weight of another identity"),
    ("ballots-summed", "labelled", "    counted(cast_by(1, b1, b2, b3, b4, b5), w1) + counted(cast_by(2, b1, b2, b3, b4, b5), w2)",
     "    counted(b1 == 1, w1) + counted(b2 == 1, w1) + counted(b3 == 1, w1) + counted(b4 == 1, w1) + counted(b5 == 1, w1)\n        + counted(cast_by(2, b1, b2, b3, b4, b5), w2)", "repeated ballots of voter 1 are summed"),
    ("any-epoch-member", "labelled", "voted && wE > 0 && wN > 0", "voted", "S includes voters admitted in one epoch only"),
    ("label-ignored", "labelled", "epochN == epochE + 1 && direct_proof", "direct_proof", "record labels not checked"),
    ("label-any-later", "labelled", "epochN == epochE + 1", "epochN > epochE", "any later record accepted"),
    ("single-epoch-chain", "labelled", "direct_proof(stakeE, totalE, stakeN, totalN)\n}\n\n// Four", "sixty_percent(stakeE, totalE)\n}\n\n// Four", "chain accepts single-epoch evidence"),
    ("verdict-ignored", "labelled", "(e2 == k && d2)", "e2 == k", "a failed proof counts for its epoch"),
    ("gap-skipped", "labelled", "if reported2(d1, d2) {", "if reported1(d1) {", "a missing epoch 2 does not stop the count"),
    ("arrival-order", "labelled", "(e1 == k && d1) || (e2 == k && d2) || (e3 == k && d3) || (e4 == k && d4)",
     "(k == 1 && e1 == k && d1) || (k == 2 && e2 == k && d2) || (k == 3 && e3 == k && d3) || (k == 4 && e4 == k && d4)", "late proofs cannot fill a gap"),
    ("count-proofs", "labelled", "(e1 == k && d1) || (e2 == k && d2) || (e3 == k && d3) || (e4 == k && d4)",
     "(k == 1 && d1) || (k == 2 && d2) || (k == 3 && d3) || (k == 4 && d4)", "proofs counted by position, labels unused"),
    ("ballot-slot-dropped", "labelled", " || b5 == id", "", "the fifth ballot is never read"),
    ("verdict-slot-swap", "labelled", "(e4 == k && d4)", "(e4 == k && d3)", "the fourth proof uses the verdict of the third"),
]


def fault_injection(cases, runner, baseline_cases):
    rows = []
    for name, target, old, new, meaning in FAULTS:
        source = MODELS[target].read_text()
        if source.count(old) != 1:
            raise SystemExit(f"fault {name}: pattern found {source.count(old)} times")
        broken = source.replace(old, new)
        fast = {k: Fast(broken if k == target else MODELS[k].read_text()) for k in MODELS}
        caught = [c["id"] for c in cases if not fixture_holds(c, lambda m, f, a: fast[m](f, *a))[0]]
        row = {"fault": name, "model": target, "meaning": meaning, "review_fixtures_failing": caught}
        if target == "baseline":
            class Broken:
                def call(self, _name, fn, args):
                    status, x = fast["baseline"](fn, *args)
                    return {"outcome": {"status": "ok", "value": {"value": x}} if status == "ok"
                            else {"status": "error", "kind": x, "code": CODES[x]}}
            row["baseline_fixtures_failing"] = [c["id"] for c in baseline_cases if not runner.run_case(Broken(), c)["pass"]]
        rows.append(row)
    ours = [r for r in rows if not r["review_fixtures_failing"]]
    theirs = [r["fault"] for r in rows if r.get("baseline_fixtures_failing") == []]
    return {"faults": len(rows), "undetected_by_review_fixtures": [r["fault"] for r in ours],
            "baseline_model_faults": sum(r["model"] == "baseline" for r in rows),
            "undetected_by_the_38_baseline_cases": theirs, "results": rows}


# ---------------------------------------------------------------- theorems and provenance

def ir_functions(source, is_spec):
    if is_spec:
        module = A.Module(items=list(check_spec(parse_spec_source(source)).helpers))
        ir = lower_module(module, check_module(module))
    else:
        ir = compile_source(source)[0]
    return {f["name"]: f for f in ir["functions"]}


def shared_functions():
    base, lab = (ir_functions(MODELS[k].read_text(), False) for k in ("baseline", "labelled"))
    spec = ir_functions(SPEC.read_text(), True)
    old_spec = ir_functions((BASE / "spec/pq_finality_model.crust").read_text(), True)
    known = {**lab, **base}
    differing = sorted({f"{who}:{n}" for who, fns in (("labelled", lab), ("spec", spec), ("baseline-spec", old_spec))
                        for n, f in fns.items() if n in known and known[n] != f or who == "spec" and n not in known})
    return {"method": "typed Crust IR of each function compared", "differing": differing,
            "labelled_model_functions_shared_with_baseline": sorted(set(lab) & set(base)),
            "review_spec_functions": len(spec), "baseline_spec_functions": len(old_spec)}


def pinned_lean():
    lean = os.environ.get("CRUST_LEAN") or shutil.which("lean")
    version = subprocess.run([lean, "--version"], capture_output=True, text=True).stdout if lean else ""
    if f"version {LEAN_PIN}," not in version:
        sys.exit(f"Lean {LEAN_PIN} needed (set CRUST_LEAN to its bin/lean); found: {version.strip() or 'none'}")
    return lean


def theorems(out, lean):
    """Prove the review spec and the baseline spec, side by side, with the pinned Lean."""
    paths = {"review": (SPEC, out / "labelled_evidence.receipt.json"),
             "baseline": (BASE / "spec/pq_finality_model.crust", out / "baseline-lean-4.36.0.receipt.json")}
    procs = [subprocess.Popen([sys.executable, str(crust), "prove", str(spec), "--out", str(path)],
                              stdout=subprocess.DEVNULL, env={**os.environ, "CRUST_LEAN": lean}) for spec, path in paths.values()]
    for proc in procs:
        proc.wait()
    committed = json.loads((BASE / "receipts/pq_finality_model.receipt.json").read_text())
    axioms_then = {o["name"]: sorted(o["axioms"]) for o in committed["obligations"]}
    sections = {}
    for who, (spec, path) in paths.items():
        receipt = json.loads(path.read_text())
        rows = []
        for o in receipt["obligations"]:
            row = {"name": o["name"], "statement": o["statement"], "status": o["status"], "axioms": sorted(o["axioms"] or []),
                   "supplied_proof_accepted": o["attempts"][0]["outcome"] == "accepted"}
            if who == "baseline":
                row["axioms_in_committed_receipt"] = axioms_then[o["name"]]
            rows.append(row)
            if row["status"] != "proved":
                print(f"{who} {o['name']}: {o['reason']} {[a['detail'] for a in o['attempts']]}", file=sys.stderr)
        sections[who] = {"obligations": len(rows), "proved": sum(r["status"] == "proved" for r in rows),
                         "lean": receipt["checker"]["version"], "receipt": path.name, "receipt_sha256": sha(path.read_bytes()),
                         "forbidden_constructs": re.findall(r"\b(?:sorry|admit|native_decide|axiom)\b", spec.read_text()),
                         "results": rows}
    sections["baseline"]["lean_recorded_in_committed_receipt"] = committed["checker"]["version"]
    return {"arithmetic": "unbounded Nat, not u64", **sections}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    out = ap.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    head = subprocess.run(["git", "-C", str(crust.parent), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != CRUST_PIN:
        sys.exit(f"Crust must be checked out at {CRUST_PIN}; found {head or 'no git checkout'}")
    lean = pinned_lean()
    cases = json.loads((HERE / "fixtures.json").read_text())["cases"]
    base, lab = (Fast(MODELS[k].read_text()) for k in ("baseline", "labelled"))
    replay, runner, baseline_cases = replay_baseline()
    files = sorted([*MODELS.values(), SPEC, HERE / "fixtures.json", HERE / "reference.py", HERE / "run_review.py",
                    BASE / "fixtures/fixtures.json", BASE / "run_fixtures.py", BASE / "spec/pq_finality_model.crust"])
    receipt = {
        "schema": "simd-0772-independent-review/v1",
        "scope": "Offline, synthetic, abstract model only. No signature, client, network or consensus result.",
        "pinned": {"crust": CRUST_PIN, "crust_launcher_sha256": sha(crust.read_bytes()), "lean": LEAN_PIN,
                   "baseline_crypto_notes": "0a48c5bb0e06e9c346c5635406d912532f75fbc8",
                   "simd_0772_merge_commit": "22a89cbdb526db9f08ec05e5cc3f813ade5e5568"},
        "artifacts_sha256": {os.path.relpath(p, BASE): sha(p.read_bytes()) for p in files},
        "shared_functions": shared_functions(),
        "baseline_replay": replay,
        "fixtures": run_fixtures(cases),
        "exhaustive": exhaustive(base, lab),
        "sampled": {"seed": SEED, "generator": "SHA-256 counter", "rounds_per_test": SAMPLES, **sampled(base, lab)},
        "fault_injection": fault_injection(cases, runner, baseline_cases),
        "theorems": theorems(out, lean),
    }
    f, e, s, m, t = (receipt[k] for k in ("fixtures", "exhaustive", "sampled", "fault_injection", "theorems"))
    checks = {
        "shared functions identical": not receipt["shared_functions"]["differing"],
        "baseline 38 cases and 98 raw receipts reproduced": replay["passed"] == replay["cases"] == 38 and not replay["raw_receipts_differing"]
        and replay["raw_receipts_compared"] == replay["raw_receipts_committed"] == 98,
        "review fixtures as expected": f["as_expected"] == f["cases"],
        "exhaustive: no disagreement, no bound violation": not any(x["disagreements"] or x.get("one_fifth_bound_violations") for x in e.values()),
        "sampled: no disagreement, no bound violation": not any(x["disagreements"] or x.get("one_fifth_bound_violations") for x in s.values() if isinstance(x, dict)),
        "every injected fault detected": not m["undetected_by_review_fixtures"],
        "review theorems proved by the supplied proofs": not t["review"]["forbidden_constructs"]
        and all(r["status"] == "proved" and r["supplied_proof_accepted"] for r in t["review"]["results"]),
        "baseline 16 obligations proved with the pinned Lean": t["baseline"]["proved"] == t["baseline"]["obligations"] == 16
        and not t["baseline"]["forbidden_constructs"],
    }
    receipt["checks"] = checks
    (out / "review-receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, held in checks.items():
        print("ok  " if held else "FAIL", name)
    print(f"fixtures {f['as_expected']}/{f['cases']} ({f['negative_cases']} negative); exhaustive {sum(x['comparisons'] for x in e.values())} comparisons; "
          f"sampled {sum(x['comparisons'] for x in s.values() if isinstance(x, dict))}; theorems {t['review']['proved']} new, {t['baseline']['proved']} baseline; faults {m['faults']}, "
          f"missed by the 38 baseline cases: {', '.join(m['undetected_by_the_38_baseline_cases']) or 'none'}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
