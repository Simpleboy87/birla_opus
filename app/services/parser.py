"""Rule-based English/Hinglish command parser. Pure Python (no database, no network).

It only *extracts* fields. Whether the base code / pack size / product really exist
is decided later by the assistant service against the database.
"""
import re

DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")
_UNIT = r"(?:ltrs?|litres?|liters?|lit|लीटर|लिटर|ली|l)"
PACK_RE = re.compile(rf"(?<![a-z0-9.])(\d+(?:\.\d+)?)\s*{_UNIT}(?![a-z0-9\u0900-\u097f])", re.I)
QTY_RE = re.compile(
    r"(?<![a-z0-9.])(\d+)\s*(?:cans?|dabb[aeoi]s?|dibb[aeoi]s?|pcs?|pieces?|nang|units?|कैन|डिब्बे|डब्बे|डिब्बा|डब्बा)(?![a-z])",
    re.I)
CODE_RE = re.compile(r"^[a-z]{1,6}\d{1,4}[a-z0-9]{0,3}$")
TOKEN_RE = re.compile(r"[a-z0-9\u0900-\u097f]+(?:\.\d+)?")

IN_WORDS = {"add", "in", "jod", "jodo", "jodna", "jodiye", "daal", "dalo", "daalo", "aaya", "aaye", "aayi",
            "received", "receive", "mila", "mile", "badhao", "plus", "inward",
            "जोड़ो", "जोड़", "जोड़ें", "जोडो", "डालो"}
OUT_WORDS = {"out", "nikalo", "nikal", "nikalna", "nikalen", "nikalde", "remove", "minus", "becha", "bech",
             "sold", "sale", "hatao", "dispatch", "bheja", "bhej", "outward", "consumed", "kam",
             "निकालो", "निकाल", "हटाओ", "बेचा"}
STRONG_Q = {"kitna", "kitne", "kitni", "कितना", "कितने"}
QUERY_WORDS = STRONG_Q | {"how", "many", "much", "check", "balance", "batao", "bataiye", "dikhao", "dikha",
                          "show", "list", "display", "total", "summary", "status", "दिखाओ", "बताओ"}
FILLER = {"me", "mein", "ka", "ki", "ke", "ko", "hai", "hain", "ho", "karo", "kar", "do", "de", "dena", "the",
          "of", "and", "aur", "please", "pls", "stock", "saare", "saara", "sab", "all", "base", "basecode",
          "code", "pack", "size", "can", "cans", "need", "want", "what", "is", "are", "for", "to", "a",
          "ek", "wala", "wali", "ka", "se", "par", "pe", "kya", "में", "का", "की", "के", "है", "करो"}


def parse_command(text, known_codes=None):
    raw = text or ""
    t = raw.translate(DEVANAGARI).lower().strip()
    out = {"raw": raw, "action": "UNKNOWN", "base_code": None, "pack_litres": None,
           "quantity": None, "residual": "", "notes": []}

    packs = {float(m.group(1)) for m in PACK_RE.finditer(t)}
    if len(packs) == 1:
        out["pack_litres"] = packs.pop()
    elif len(packs) > 1:
        out["notes"].append("multiple_packs")
    t2 = PACK_RE.sub(" ", t)

    qtys = [int(m.group(1)) for m in QTY_RE.finditer(t2)]
    t3 = QTY_RE.sub(" ", t2)
    tokens = TOKEN_RE.findall(t3)

    known = {c.lower() for c in (known_codes or [])}
    cands = []
    for tok in tokens:
        if CODE_RE.match(tok) and tok not in cands:
            cands.append(tok)
    chosen = [c for c in cands if c in known] or cands
    if len(chosen) == 1:
        out["base_code"] = chosen[0].upper()
    elif len(chosen) > 1:
        out["notes"].append("multiple_codes")

    if len(qtys) == 1:
        out["quantity"] = qtys[0]
    elif len(qtys) > 1:
        out["notes"].append("multiple_quantities")
    else:
        nums = [tok for tok in tokens if tok.isdigit()]
        if len(nums) == 1:
            out["quantity"] = int(nums[0])
        elif len(nums) > 1:
            out["notes"].append("multiple_quantities")

    words = set(tokens)
    has_in, has_out = bool(words & IN_WORDS), bool(words & OUT_WORDS)
    question = "?" in t or bool(words & STRONG_Q) or "how many" in t or "how much" in t
    has_q = bool(words & QUERY_WORDS)

    if has_in and has_out:
        out["notes"].append("both_in_and_out")
    elif (has_in or has_out) and not question:
        out["action"] = "IN" if has_in else "OUT"
    elif question or has_q:
        out["action"] = "QUERY"

    skip = IN_WORDS | OUT_WORDS | QUERY_WORDS | FILLER
    out["residual"] = " ".join(
        tok for tok in tokens
        if tok not in skip and not tok.isdigit() and not (CODE_RE.match(tok) and tok in cands))
    return out
