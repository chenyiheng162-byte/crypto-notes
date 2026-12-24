#!/usr/bin/env bash
# Reproduce every receipt in this directory from a clean checkout and compare bytes.
# Needs Python 3.10+, git, elan with leanprover/lean4:v4.36.0, and
# CRUST=/path/to/Crust/crust in a git checkout at 78c48dfa9612232755bfd5c9d8ab7ab1c8e88c96.
# Offline. Writes only to a temporary directory. Uses at most two processes.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
# Pin the prover itself: without CRUST_LEAN, `crust prove` uses whatever elan's default is.
if [ -z "${CRUST_LEAN:-}" ]; then
  CRUST_LEAN="$(elan run leanprover/lean4:v4.36.0 lean --print-prefix)/bin/lean"
fi
export CRUST_LEAN
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT

python3 - <<'PY'
import hashlib, pathlib, sys
rows = [l.split("  ", 1) for l in pathlib.Path("SHA256SUMS").read_text().splitlines()]
bad = [n for h, n in rows if hashlib.sha256(pathlib.Path(n).read_bytes()).hexdigest() != h]
print(f"SHA256SUMS: {len(rows)} files, mismatching: {bad or 'none'}")
sys.exit(bool(bad))
PY
python3 run_review.py --out "$out"
diff -r "$out" receipts
echo "all receipts reproduced byte for byte"
