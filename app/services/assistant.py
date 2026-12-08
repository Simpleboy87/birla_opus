"""AI Stock Assistant.

The language model (or the built-in rule parser) only turns text into a structured command.
It never touches the database. Every command is validated here against configured
variants, previewed, and (for IN/OUT) executed only after an explicit confirmation through
services.stock.apply_movement - the same path the manual screens use.
"""
import json
import re
import urllib.request
import uuid
from datetime import timedelta

from flask import current_app
from sqlalchemy import select, update

from ..extensions import db
from ..models import AICommandLog, BaseCode, Category, Product, ProductGroup, StockTransaction, utcnow
from ..utils import pack_label
from . import inventory as inv
from .parser import parse_command
from .stock import StockError, apply_movement

HELP = ("I couldn't tell what you want. Try: 'Add PB5 4 litre 10 cans', 'PB6 20L ke 5 can nikalo', "
        "'PB5 1L ka kitna stock hai?' or 'Exterior economy me total stock kitna hai?'")

SYSTEM = ("You convert a paint-shop owner's English/Hinglish message into exactly one tool call. "
          "Never invent base codes or products: copy only what the user wrote. If the pack size or quantity "
          "is not stated, omit it. 'add/jod/daal/aaya' means IN; 'out/nikalo/becha' means OUT; questions "
          "(kitna, how many, dikhao) are lookups or summaries. Pack size is in litres (1ltr, 4 litre, 20L).")

_STOCK = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["IN", "OUT"]}, "base_code": {"type": "string"},
    "product": {"type": "string"}, "pack_litres": {"type": "number"}, "quantity": {"type": "integer"}},
    "required": ["action"]}
TOOLS = [
    {"name": "stock_change", "description": "Add (IN) or remove (OUT) cans of one base code and pack size.",
     "input_schema": _STOCK},
    {"name": "stock_lookup", "description": "Read current stock of a base code (optionally one pack size).",
     "input_schema": {"type": "object", "properties": {"base_code": {"type": "string"},
                      "product": {"type": "string"}, "pack_litres": {"type": "number"}}}},
    {"name": "inventory_summary", "description": "Totals for a category/group, e.g. 'exterior economy', or all.",
     "input_schema": {"type": "object", "properties": {"category": {"type": "string"}, "group": {"type": "string"}}}},
    {"name": "product_overview", "description": "List every base code, pack size and stock of one product.",
     "input_schema": {"type": "object", "properties": {"product": {"type": "string"}}, "required": ["product"]}},
    {"name": "ask_clarification", "description": "Use when the message is not a stock command.",
     "input_schema": {"type": "object", "properties": {"question": {"type": "string"}}}},
]


def _clean(d):
    return {"raw": d.get("raw", ""), "action": d["action"], "base_code": d.get("base_code"),
            "pack_litres": d.get("pack_litres"), "quantity": d.get("quantity"),
            "residual": d.get("residual", ""), "notes": d.get("notes", [])}


def _from_tool(name, a, raw):
    def num(x):
        return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    def qty(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else None
    code = (a.get("base_code") or "").strip().upper() or None
    base = {"raw": raw, "base_code": code, "pack_litres": num(a.get("pack_litres")), "quantity": None,
            "residual": "", "notes": []}
    if name == "stock_change" and a.get("action") in ("IN", "OUT"):
        base.update(action=a["action"], quantity=qty(a.get("quantity")),
                    residual=(a.get("product") or "").lower().strip())
    elif name in ("stock_lookup", "inventory_summary", "product_overview"):
        text = " ".join(str(a.get(k) or "") for k in ("product", "category", "group")).lower().strip()
        base.update(action="QUERY", residual=text)
    else:
        base.update(action="UNKNOWN")
    return base


def llm_parse(text):
    cfg = current_app.config
    body = {"model": cfg["AI_MODEL"], "max_tokens": 300, "system": SYSTEM, "tools": TOOLS,
            "tool_choice": {"type": "any"}, "messages": [{"role": "user", "content": text}]}
    req = urllib.request.Request(cfg["AI_API_URL"], data=json.dumps(body).encode(), method="POST", headers={
        "content-type": "application/json", "x-api-key": cfg["AI_API_KEY"], "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=cfg["AI_TIMEOUT"]) as r:
        data = json.load(r)
    for block in data.get("content", []):
        if block.get("type") == "tool_use":
            return _from_tool(block["name"], block.get("input") or {}, text)
    return None


def interpret(text):
    if current_app.config.get("AI_API_KEY"):
        try:
            p = llm_parse(text)
            if p:
                p["engine"] = "llm"
                return p
        except Exception as e:  # network/API failure: fall back, manual screens are unaffected
            current_app.logger.warning("AI service unavailable, using built-in parser: %s", e)
    codes = db.session.scalars(select(BaseCode.code).where(BaseCode.is_active.is_(True))).all()
    p = parse_command(text, known_codes=codes)
    p["engine"] = "rules"
    return p


# ---------------------------------------------------------------- helpers
def _norm(s):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).split())


def _is_all_stock_summary(text):
    """Recognize short requests that mean a read-only overview of all stock."""
    t = _norm(text)
    phrases = {
        "all", "all stock", "show all", "show all stock", "all stock dikhao",
        "sab stock", "sara stock", "saara stock", "sabhi stock", "poora stock",
        "total stock", "overall stock", "stock summary", "full stock summary",
        "sabhi stock dikhao", "saara stock dikhao", "poora stock dikhao",
    }
    return t in phrases


def _is_stock_question(text):
    """Route inventory-related requests to the safe database-backed handler."""
    t = _norm(text)
    # Common stock commands, pack sizes and Birla Opus base-code patterns.
    stock_terms = (
        "base code", "basecode", "cans", "litre", "liter", "litres", "liters",
        "pack size", "stock in", "stock out", "inventory", "low stock",
        "available stock", "current stock", "stock kitna", "kitna stock",
        "kitne stock", "kitna bacha", "kitne bache", "maal kitna",
        "stock dikhao", "stock batao", "add stock", "remove stock",
        "jod do", "daal do", "nikalo", "becha", "maal aaya",
        "economy", "premium", "luxury",
    )
    if any(term in t for term in stock_terms):
        return True

    # Detect typical configured base codes such as PB1, PB5, PB20.
    if re.search(r"\bpb\s*\d+\b", t):
        return True

    # Action words normally used for stock movements.
    if re.search(r"\b(add|jodo|daalo|aaya|out|remove|nikalo|becha)\b", t):
        return True

    return False


def general_ai_answer(text):
    """Answer non-inventory questions with Anthropic; never modify stock here."""
    cfg = current_app.config
    api_key = cfg.get("AI_API_KEY")
    if not api_key:
        return (
            "General AI answers ke liye Anthropic API key configure nahi hai. "
            "Project ki .env file mein ANTHROPIC_API_KEY set karein. "
            "Stock-related questions ka existing assistant phir bhi use kar sakte hain."
        )

    body = {
        "model": cfg["AI_MODEL"],
        "max_tokens": 1200,
        "system": (
            "You are a helpful assistant inside a paint shop inventory app. "
            "Answer the user's question directly, accurately, and practically. "
            "Use the same language as the user; Hindi/Hinglish is preferred when the user uses it. "
            "You can help with general knowledge, computers, Excel, business, paint knowledge, "
            "writing, calculations, and explanations. Do not claim to know the shop's live stock, "
            "customer balances, or transactions; those require the app database. Do not claim you "
            "changed inventory or performed an external action. If unsure, say so clearly."
        ),
        "messages": [{"role": "user", "content": text}],
    }
    req = urllib.request.Request(
        cfg["AI_API_URL"],
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "content-type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg["AI_TIMEOUT"]) as response:
            data = json.load(response)
        answer = "\n".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        ).strip()
        return answer or "AI se answer nahi mila. Please apna question dobara bhejein."
    except Exception:
        current_app.logger.exception("General AI request failed")
        return (
            "AI service abhi respond nahi kar rahi. Internet connection, API key, "
            "model name aur API usage/billing check karke dobara try karein."
        )


def _match_products(text):
    t = _norm(text)
    if not t:
        return []
    prods = db.session.scalars(select(Product).join(Category).where(Product.is_active.is_(True),
                                                                    Category.is_active.is_(True))).all()
    exact = [p for p in prods if _norm(p.name) == t]
    if exact:
        return exact
    return [p for p in prods if f" {t} " in f" {_norm(p.name)} "]


def _compose(p, *, product=None, code=None, pack=None):
    parts = [x for x in (product, code or p.get("base_code")) if x]
    pk = pack if pack is not None else p.get("pack_litres")
    if pk is not None:
        parts.append(f"{pk:g}L")
    if p["action"] in ("IN", "OUT"):
        if p.get("quantity"):
            parts.append(f"{p['quantity']} can")
        parts.append("add" if p["action"] == "IN" else "out")
    else:
        parts.append("stock kitna hai?")
    return " ".join(parts)


def _table(rows):
    return {"columns": ["Product", "Base code", "Pack", "Cans", "Litres"],
            "rows": [[r.product, r.code, r.pack, r.qty, f"{r.qty * r.litres:g} L"] for r in rows]}


def _pack_text(s):
    return ", ".join(f"{p['name']}: {p['cans']}" for p in s["packs"])


def _log(admin, text, p, status, message=None, key=None, params=None):
    row = AICommandLog(admin_id=admin.id, original_command=text[:2000], engine=p.get("engine"),
                       parsed_action=p.get("action"), parsed_parameters=json.dumps(params or _clean(p)),
                       status=status, message=message, idempotency_key=key,
                       expires_at=utcnow() + timedelta(minutes=current_app.config["AI_CONFIRM_MINUTES"])
                       if status == "PENDING" else None)
    db.session.add(row)
    db.session.commit()
    return row


def _reply(admin, text, p, rtype, message, status, **extra):
    _log(admin, text, p, status, message)
    return {"type": rtype, "message": message, **extra}


# ---------------------------------------------------------------- read-only
def _resolve_query(p):
    code, pack = p.get("base_code"), p.get("pack_litres")
    text = _norm(p.get("residual"))
    if code:
        pids = [x.id for x in _match_products(text)] if text else None
        rows = inv.variant_rows(code=code, product_ids=pids, pack_litres=pack)
        if not rows:
            return "error", f"No configured variant matches {code}" + (f" {pack_label(pack)}" if pack else "") + \
                   ". Check the base code and pack size in Admin > Products."
        total = sum(r.qty for r in rows)
        return "info", f"{code}{' ' + pack_label(pack) if pack else ''}: {total} can(s) in stock.", _table(rows)
    cats = db.session.scalars(select(Category).where(Category.is_active.is_(True))).all()
    groups = db.session.scalars(select(ProductGroup).where(ProductGroup.is_active.is_(True))).all()
    hit_c = [c for c in cats if _norm(c.name) and f" {_norm(c.name)} " in f" {text} "]
    hit_g = [g for g in groups if f" {_norm(g.name)} " in f" {text} "]
    if hit_c:
        hit_g = [g for g in hit_g if g.category_id in {c.id for c in hit_c}]
    if hit_g:
        lines = []
        for g in hit_g:
            s = inv.pack_summary(group_id=g.id)
            lines.append(f"{g.category.name} / {g.name}: {_pack_text(s)} — {s['cans']} cans, {s['litres']:g} L")
        return "info", "\n".join(lines)
    if hit_c:
        lines = []
        for c in hit_c:
            s = inv.pack_summary(category_id=c.id)
            lines.append(f"{c.name}: {_pack_text(s)} — {s['cans']} cans, {s['litres']:g} L")
        return "info", "\n".join(lines)
    if text:
        prods = _match_products(text)
        if not prods:
            return "error", f"I couldn't find a product or category called '{text}'."
        rows = inv.variant_rows(product_ids=[x.id for x in prods])
        if not rows:
            return "info", f"{prods[0].name} has no base codes or pack sizes configured yet."
        return "info", f"{', '.join(sorted({x.name for x in prods}))}: {sum(r.qty for r in rows)} cans in stock.", _table(rows)
    s = inv.pack_summary()
    return "info", f"All stock: {_pack_text(s)} — {s['cans']} cans, {s['litres']:g} L"


# ---------------------------------------------------------------- stock changes
def handle_message(admin, text):
    text = (text or "").strip()
    if not text:
        return {"type": "error", "message": "Apna question type karein."}

    # Short requests such as "all" should show a read-only stock overview,
    # not be sent to general AI or treated as an ambiguous stock movement.
    if _is_all_stock_summary(text):
        rows = inv.variant_rows()
        p = {"raw": text, "action": "QUERY", "base_code": None,
             "pack_litres": None, "quantity": None, "residual": "",
             "notes": [], "engine": "rules"}
        if not rows:
            return _reply(admin, text, p, "info", "Abhi koi configured stock variant nahi mila.", "ANSWERED")
        total_cans = sum(r.qty for r in rows)
        total_litres = sum(r.qty * r.litres for r in rows)
        return _reply(
            admin, text, p, "info",
            f"All stock: {total_cans} cans total, {total_litres:g} litres total.",
            "ANSWERED", table=_table(rows),
        )

    # General questions go to AI chat. Inventory requests continue through the
    # existing parser, database checks, and confirmation-protected stock flow.
    if not _is_stock_question(text):
        answer = general_ai_answer(text)
        return {"type": "info", "message": answer}

    p = interpret(text)
    action = p["action"]

    if action == "QUERY":
        res = _resolve_query(p)
        if res[0] == "error":
            return _reply(admin, text, p, "error", res[1], "REJECTED")
        extra = {"table": res[2]} if len(res) > 2 else {}
        return _reply(admin, text, p, "info", res[1], "ANSWERED", **extra)

    if action not in ("IN", "OUT"):
        msg = HELP
        if "both_in_and_out" in p["notes"]:
            msg = "That message mentions both adding and removing stock. Please send one action at a time."
        return _reply(admin, text, p, "clarify", msg, "NEEDS_CLARIFICATION")
    for n, msg in (("multiple_packs", "I see more than one pack size. Which one did you mean?"),
                   ("multiple_codes", "I see more than one base code. Please send one at a time."),
                   ("multiple_quantities", "I see more than one quantity. How many cans exactly?")):
        if n in p["notes"]:
            return _reply(admin, text, p, "clarify", msg, "NEEDS_CLARIFICATION")

    code, pack, qty = p.get("base_code"), p.get("pack_litres"), p.get("quantity")
    prod_text = _norm(p.get("residual"))
    pids = None
    if prod_text:
        found = _match_products(prod_text)
        if not found:
            return _reply(admin, text, p, "error", f"I couldn't find a product called '{p['residual']}'. "
                          "Nothing was changed.", "REJECTED")
        pids = [x.id for x in found]
    if not code:
        opts = []
        if pids:
            for r in inv.variant_rows(product_ids=pids):
                if r.code not in [o["label"] for o in opts]:
                    opts.append({"label": r.code, "text": _compose(p, product=r.product, code=r.code)})
        return _reply(admin, text, p, "clarify", "Which base code? I won't guess one.", "NEEDS_CLARIFICATION",
                      options=opts[:8])
    rows = inv.variant_rows(code=code, product_ids=pids)
    if not rows:
        return _reply(admin, text, p, "error", f"Base code {code} is not configured"
                      + (" for that product" if pids else "") + ". Add it in Admin > Products first. "
                      "Nothing was changed.", "REJECTED")
    prods = {r.product_id: r.product for r in rows}
    if len(prods) > 1:
        opts = [{"label": name, "text": _compose(p, product=name)} for name in prods.values()]
        return _reply(admin, text, p, "clarify", f"More than one product uses {code}. Which one?",
                      "NEEDS_CLARIFICATION", options=opts)
    if pack is None:
        opts = [{"label": r.pack, "text": _compose(p, product=r.product, pack=r.litres)} for r in rows]
        return _reply(admin, text, p, "clarify", f"Which pack size for {code}?", "NEEDS_CLARIFICATION", options=opts)
    match = [r for r in rows if abs(r.litres - pack) < 0.0005]
    if not match:
        have = ", ".join(r.pack for r in rows)
        return _reply(admin, text, p, "error", f"{code} has no {pack_label(pack)} variant configured "
                      f"(configured: {have}). Nothing was changed.", "REJECTED")
    row = match[0]
    if qty is None or qty <= 0:
        return _reply(admin, text, p, "clarify", "How many cans? Enter a number above zero.", "NEEDS_CLARIFICATION")
    new = row.qty + qty if action == "IN" else row.qty - qty
    if new < 0:
        return _reply(admin, text, p, "error", f"Only {row.qty} can(s) of {row.product} {code} {row.pack} in "
                      f"stock; can't take out {qty}. Nothing was changed.", "REJECTED")

    key = uuid.uuid4().hex
    params = {**_clean(p), "variant_id": row.variant_id, "kind": action, "quantity": qty}
    log = _log(admin, text, p, "PENDING", key=key, params=params)
    preview = [["Product", f"{row.product} ({row.category}{' / ' + row.group if row.group else ''})"],
               ["Base code", row.code], ["Pack size", row.pack],
               ["Action", "Stock IN" if action == "IN" else "Stock OUT"],
               ["Quantity", f"{qty} can{'s' if qty != 1 else ''}"],
               ["Current stock", f"{row.qty} cans"], ["Stock after", f"{new} cans"]]
    return {"type": "confirm", "log_id": log.id, "preview": preview,
            "message": "I understood the following. Please confirm this stock entry."}


def cancel(admin, log_id):
    log = db.session.get(AICommandLog, log_id)
    if not log or log.admin_id != admin.id:
        return {"type": "error", "message": "That request was not found."}
    db.session.execute(update(AICommandLog).where(AICommandLog.id == log_id, AICommandLog.status == "PENDING")
                       .values(status="CANCELLED"))
    db.session.commit()
    return {"type": "info", "message": "Cancelled. Stock was not changed."}


def _result(tx, duplicate):
    verb = "Added" if tx.new_quantity > tx.previous_quantity else "Removed"
    head = "That was already recorded earlier; nothing was applied twice." if duplicate else "Stock updated successfully."
    return {"type": "result", "message": f"{head}\nPrevious stock: {tx.previous_quantity} cans\n"
            f"{verb}: {tx.quantity} can{'s' if tx.quantity != 1 else ''}\nCurrent stock: {tx.new_quantity} cans",
            "result": {"previous": tx.previous_quantity, "new": tx.new_quantity, "reference": tx.reference_id}}


def confirm(admin, log_id):
    log = db.session.get(AICommandLog, log_id)
    if not log or log.admin_id != admin.id or not log.idempotency_key:
        return {"type": "error", "message": "That request was not found."}
    key = log.idempotency_key
    done = db.session.scalar(select(StockTransaction).where(StockTransaction.reference_id == key))
    if done:  # already executed (double tap, retry, or crash after commit)
        if log.status != "EXECUTED":
            log.status, log.transaction_id, log.executed_at = "EXECUTED", done.id, utcnow()
            db.session.commit()
        return _result(done, True)
    if log.status != "PENDING":
        return {"type": "error", "message": f"This request is {log.status.lower()} and can't be confirmed."}
    if log.expires_at and log.expires_at < utcnow():
        log.status = "EXPIRED"
        db.session.commit()
        return {"type": "error", "message": "This confirmation expired. Please send the command again."}
    claimed = db.session.execute(update(AICommandLog).where(AICommandLog.id == log_id,
                                 AICommandLog.status == "PENDING").values(status="EXECUTING"))
    db.session.commit()
    if claimed.rowcount != 1:
        return {"type": "error", "message": "This request is already being processed."}
    params = json.loads(log.parsed_parameters)
    try:  # parameters come from the server-side log, never from the browser
        res = apply_movement(variant_id=params["variant_id"], kind=params["kind"], quantity=params["quantity"],
                             admin_id=admin.id, source="AI", reference_id=key,
                             note=f"AI: {log.original_command}"[:500])
    except StockError as e:
        log = db.session.get(AICommandLog, log_id)
        log.status, log.message = "FAILED", e.message
        db.session.commit()
        return {"type": "error", "message": e.message}
    log = db.session.get(AICommandLog, log_id)
    log.status, log.transaction_id, log.executed_at = "EXECUTED", res.transaction.id, utcnow()
    db.session.commit()
    return _result(res.transaction, res.duplicate)
