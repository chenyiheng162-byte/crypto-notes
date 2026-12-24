"""Reference implementation of the rules, written from the SIMD 0772 text with exact integers.

It imports nothing from Crust and does not copy the Crust formulas: the threshold is a
ratio (Fraction), S is a Python set, and the last reported epoch is found by walking up
from epoch 1. Where the executable model can overflow, the reference works out separately
whether an intermediate value leaves u64.

Every function returns ("ok", value) or ("error", kind).
"""
from fractions import Fraction

U64 = 2 ** 64 - 1
OVER, UNDER = ("error", "ArithmeticOverflow"), ("error", "ArithmeticUnderflow")


def ok(v):
    return ("ok", v)


def total(weights):
    s = sum(weights)
    return ok(s) if s <= U64 else OVER


def tally(members, weights):
    """Weight of a set of positions in one record."""
    return total([w for i, w in enumerate(weights) if i in members])


def meets_sixty(stake, whole):
    """At least 3/5 of the whole. An empty record has no ratio; the formula accepts it."""
    if stake > U64 // 5 or whole > U64 // 3:
        return OVER
    return ok(True if whole == 0 else Fraction(stake, whole) >= Fraction(3, 5))


def both_epochs(stake_e, total_e, stake_n, total_n):
    first = meets_sixty(stake_e, total_e)
    return first if first != ok(True) else meets_sixty(stake_n, total_n)


def slack(whole, overlap, a, b):
    if whole + overlap > U64:
        return OVER
    return ok(whole + overlap - a - b) if a + b <= whole + overlap else UNDER


def ballots_tally(ballots, weights):
    return tally({b - 1 for b in set(ballots)}, weights)


def ballots_joint(ballots, rec_e, rec_n):
    s = {b - 1 for b in set(ballots) if 1 <= b <= len(rec_e)}
    s = {i for i in s if rec_e[i] and rec_n[i]}
    parts = [tally(s, rec_e), total(rec_e), tally(s, rec_n), total(rec_n)]
    if OVER in parts:
        return OVER
    return both_epochs(*(p[1] for p in parts))


def linked(epoch_e, epoch_n, *tallies):
    if epoch_e == U64:
        return OVER
    return both_epochs(*tallies) if epoch_n - epoch_e == 1 else ok(False)


def last_reported(proofs, limit=4):
    """proofs: (epoch label, verified) in any order. Epochs count from 1."""
    good = {e for e, verified in proofs if verified}
    k = 0
    while k < limit and k + 1 in good:
        k += 1
    return ok(k)
