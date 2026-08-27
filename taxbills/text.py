"""Payee-name resolution and OCR damage heuristics, shared by every county parser."""

import re

ENTITY_SUFFIX = re.compile(r"\b(LLC|L\.L\.C|INC|LP|LLP|CORP|CO|TRUST|LTD|PLLC)\b\.?$", re.I)

SUFFIX_VOCAB = ("LLC", "INC", "LP", "LLP", "CORP", "TRUST", "LTD", "PLLC", "CO")

# Character pairs Tesseract genuinely confuses, keyed by the true character. Used to
# decide whether a near-miss suffix is an OCR artefact or a different word.
CONFUSABLE = {"C": "GOQ0c", "G": "C6", "O": "0QDU", "0": "OD", "I": "l1|",
              "1": "Il", "L": "1I", "P": "RF", "R": "PB", "N": "MH",
              "S": "5$", "5": "S", "T": "7I", "D": "OD0", "U": "VO"}

STREETISH = re.compile(
    r"\b(ST|AVE?|RD|DR|BLVD|LN|CT|PL|SUITE|STE|APT|FL|FLOOR|BOX|HWY|PKWY|WAY|CIR)\b|"
    r"^[A-Z]*ST[A-Z]*FL[0-9]", re.I)

SUSPECT_CHARS = re.compile(r"[^A-Za-z0-9 ,.'&/#()\-]")


def fix_suffix(name):
    """Repair the entity suffix when OCR lands one character off a real one.

    The final token of a payee name is drawn from a tiny closed vocabulary, so a token
    that differs from exactly one of those words by a single character is a safe repair -
    LLG for LLC, ING for INC. Anything further off is left alone. Returns the name and
    whether a repair was made.
    """
    toks = name.split()
    if not toks:
        return name, False
    last = toks[-1].upper().strip(".")
    if last in SUFFIX_VOCAB:
        return name, False
    near = []
    for cand in SUFFIX_VOCAB:
        if len(cand) != len(last):
            continue
        diffs = [(a, b) for a, b in zip(cand, last) if a != b]
        if len(diffs) != 1:
            continue
        true_ch, read_ch = diffs[0]
        # only accept the repair if that substitution is a known OCR confusion
        if read_ch in CONFUSABLE.get(true_ch, ""):
            near.append(cand)
    if len(near) == 1:
        toks[-1] = near[0]
        return " ".join(toks), True
    return name, False


def best_name(cands):
    """Pick the addressee from the readings taken across the page.

    These bills print the payee more than once, so a character that OCR gets wrong in one
    block is usually right in another. Readings are matched on their leading words; a
    variant ending in a real entity suffix wins over one that does not, and otherwise the
    most frequent reading wins.
    """
    cands = [c for c in cands if c]
    if not cands:
        return "", None
    cands = [c for c in cands if not STREETISH.search(c)]
    if not cands:
        return "", None
    groups = {}
    for c in cands:
        groups.setdefault(" ".join(c.split()[:2]).upper(), []).append(c)
    # A payee name ends in a company suffix; a stray street line does not. Prefer a group
    # that looks like a name over one that is merely more frequent.
    named = {k: v for k, v in groups.items()
             if any(ENTITY_SUFFIX.search(x) for x in v)}
    variants = max((named or groups).values(), key=len)
    suffixed = [v for v in variants if ENTITY_SUFFIX.search(v)]
    pool = suffixed or variants
    winner = max(set(pool), key=pool.count)
    others = {v for v in variants if v != winner}
    if not suffixed:
        winner, repaired = fix_suffix(winner)
        if repaired:
            return winner, "SUFFIX_REPAIRED"
    return winner, (sorted(others)[0] if others else None)


def strip_lead_junk(s):
    """Drop a stray leading token left by a barcode or presort mark printed above the
    mailing block."""
    toks = s.split()
    while toks and (re.fullmatch(r"[^A-Za-z0-9]+", toks[0])
                    or (len(toks[0].strip(".,'")) <= 2 and not toks[0].isupper())):
        toks.pop(0)
    return " ".join(toks)


def clean_name(s):
    s = re.sub(r"^[^A-Za-z]+", "", s).strip()
    return re.sub(r"\s{2,}", " ", s)


def plausible_name(s):
    if len(s) < 4 or s[0].isdigit():
        return False
    letters = sum(ch.isalpha() or ch.isspace() for ch in s)
    if letters / len(s) < 0.85:
        return False
    toks = s.split()
    return len(toks) <= 6 and sum(len(t) <= 2 for t in toks) <= 2


def looks_like_text(s):
    """A real description or name contains at least one substantial word. Debris from a
    misread region tends to be all short fragments ('Ze ee', 'cae BR'), which the damage
    score cannot catch because its tokens are too short to test."""
    return bool(s) and any(len(re.sub(r"[^A-Za-z]", "", t)) >= 4 for t in s.split())


def text_quality(label, value):
    """Report free-text fields that carry OCR damage.

    Descriptions and street lines have nothing to cross-check against, so they cannot be
    repaired automatically the way a number can. What is detectable is the debris OCR
    leaves behind - stray symbols, or a lone lower-case letter inside an upper-case run -
    and those are worth surfacing. A clean-looking but wrong character substitution
    (C read as G, say) is not detectable here and will pass silently.
    """
    if not value:
        return None
    bad = set(SUSPECT_CHARS.findall(value))
    if bad:
        return f"{label} contains unexpected character(s) {''.join(sorted(bad))} - verify"
    for tok in value.split():
        if len(tok) > 2 and tok.isalnum() and any(c.isupper() for c in tok) \
                and sum(c.islower() for c in tok) == 1:
            return f"{label} has a stray lower-case letter in '{tok}' - verify"
    return None


def damage(s):
    """How much OCR debris a string carries: stray symbols plus tokens holding a lone
    lower-case letter inside an upper-case run."""
    if not s:
        return 99
    n = len(SUSPECT_CHARS.findall(s))
    for tok in s.split():
        if len(tok) > 2 and tok.isalnum() and any(c.isupper() for c in tok) \
                and sum(c.islower() for c in tok) == 1:
            n += 1
    return n


def merge_cleaner(rec, rec2, fields):
    """Take the cleaner reading of each free-text field from a second, higher-resolution
    pass.

    Compared token by token where the two reads agree on token count, because each pass
    is usually right where the other is wrong - one may fix a lot number while spoiling a
    phase number. Falls back to whole-field comparison when the reads disagree on
    structure.
    """
    swapped = []
    for f in fields:
        a, b = rec.get(f, ""), rec2.get(f, "")
        if not b or a == b:
            continue
        ta, tb = a.split(), b.split()
        if ta and len(ta) == len(tb):
            merged = [y if damage(y) < damage(x) else x for x, y in zip(ta, tb)]
            best = " ".join(merged)
        else:
            best = b if damage(b) < damage(a) else a
        if best != a:
            rec[f] = best
            swapped.append(f)
    return swapped


def text_flags(rec, fields):
    out = []
    for f in fields:
        msg = text_quality(f, rec.get(f))
        if msg:
            out.append(msg)
    return out


def edit_distance(a, b):
    """Levenshtein distance. Small inputs only - these are payee names."""
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# How much of a batch must agree before the majority reading is treated as the truth.
BATCH_MAJORITY = 0.8


def reconcile_batch(names):
    """Reconcile a payee name read once per bill against the rest of the batch.

    A character OCR gets wrong on one page is usually right on the others, but nothing on
    a single page reveals that: BLOOMFTELDS LLC is a clean-looking read and passes every
    per-page check. Across a batch it is obviously the odd one out.

    Only applied where one reading already dominates, which is what a single owner's
    portfolio looks like; a batch spanning several owners is left alone. A near-miss of
    the dominant reading is corrected, and anything further off is reported rather than
    rewritten - it may well be a different owner.

    Returns one (value, note) pair per input name, both unchanged where nothing applies.
    """
    out = [(n, None) for n in names]
    filled = [n for n in names if n]
    if len(filled) < 3:
        return out
    dominant = max(set(filled), key=filled.count)
    if filled.count(dominant) / len(filled) < BATCH_MAJORITY:
        return out
    for i, name in enumerate(names):
        if not name or name == dominant:
            continue
        # A near-miss scales with the name's length: one bad character in a short name is
        # proportionally a bigger difference than one in a long name.
        if edit_distance(name, dominant) <= max(2, len(dominant) // 8):
            out[i] = (dominant, f"read as '{name}' but the rest of the batch reads "
                                f"'{dominant}' - batch value used")
        else:
            out[i] = (name, f"read as '{name}' where the rest of the batch reads "
                            f"'{dominant}' - verify")
    return out
