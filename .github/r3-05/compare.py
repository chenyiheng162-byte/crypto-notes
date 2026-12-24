"""Compare fresh outputs of the baseline with its committed receipts. Prints JSON."""
import hashlib, json, pathlib, sys
base, fresh_fx, fresh_proof = map(pathlib.Path, sys.argv[1:4])
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
rec = base / "receipts"
old = {str(p.relative_to(rec)): sha(p) for p in rec.rglob("*") if p.is_file() and p.name != "pq_finality_model.receipt.json"}
new = {str(p.relative_to(fresh_fx)): sha(p) for p in fresh_fx.rglob("*") if p.is_file()}
a, b = json.loads((rec / "pq_finality_model.receipt.json").read_text()), json.loads(fresh_proof.read_text())
def diff(x, y, path=""):
    if type(x) is type(y) is dict:
        return [d for k in sorted(set(x) | set(y)) for d in diff(x.get(k), y.get(k), f"{path}/{k}")]
    if type(x) is type(y) is list and len(x) == len(y):
        return [d for i, (p, q) in enumerate(zip(x, y)) for d in diff(p, q, f"{path}/{i}")]
    return [] if x == y else [[path, str(x)[:90], str(y)[:90]]]
print(json.dumps({
    "raw_receipts_committed": sum(k.startswith("eval/") for k in old),
    "raw_receipts_fresh": sum(k.startswith("eval/") for k in new),
    "fixture_receipt_files_differing": sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k)),
    "proof_receipt_sha256": {"committed": sha(rec / "pq_finality_model.receipt.json"), "fresh": sha(fresh_proof)},
    "proof_receipt_field_differences": diff(a, b),
    "obligations_proved_fresh": sum(o["status"] == "proved" for o in b["obligations"]),
}, indent=1))
