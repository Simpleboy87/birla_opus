
import csv
import io
from datetime import timedelta

from flask import Blueprint, Response, abort, render_template, request
from sqlalchemy import func, select

from ..models import StockTransaction
from ..extensions import db
from ..services import inventory as inv
from ..utils import admin_required, local_day_start_utc, parse_date


bp = Blueprint("reports", __name__)


def _sections():
    rows = inv.variant_rows()

    return rows, {
        "by-category": (
            "Current stock by category",
            ["Category", "Cans", "Litres"],
            inv.aggregate(rows, lambda r: r.category),
        ),
        "by-product": (
            "Stock by product",
            ["Product", "Cans", "Litres"],
            inv.aggregate(rows, lambda r: f"{r.category} / {r.product}"),
        ),
        "by-base-code": (
            "Stock by base code",
            ["Base code", "Cans", "Litres"],
            inv.aggregate(rows, lambda r: f"{r.product} — {r.code}"),
        ),
        "by-pack": (
            "Stock by pack size",
            ["Pack", "Cans", "Litres"],
            dict(
                sorted(
                    inv.aggregate(rows, lambda r: r.pack).items(),
                    key=lambda kv: float(kv[0].split()[0]),
                )
            ),
        ),
    }


def _movement_totals(d1, d2):
    q = select(
        StockTransaction.transaction_type,
        func.count(),
        func.sum(StockTransaction.quantity),
    )

    if d1:
        q = q.where(
            StockTransaction.created_at >= local_day_start_utc(d1)
        )

    if d2:
        q = q.where(
            StockTransaction.created_at
            < local_day_start_utc(d2 + timedelta(days=1))
        )

    return {
        transaction_type: (count, int(quantity or 0))
        for transaction_type, count, quantity in db.session.execute(
            q.group_by(StockTransaction.transaction_type)
        ).all()
    }


@bp.get("/reports")
@admin_required
def reports():
    rows, sections = _sections()

    d1 = parse_date(request.args.get("from"))
    d2 = parse_date(request.args.get("to"))

    total = inv.pack_summary()

    return render_template(
        "reports.html",
        sections=sections,
        total=total,
        low=inv.variant_rows(low_only=True),
        moves=_movement_totals(d1, d2),
        args={
            key: value
            for key, value in request.args.items()
            if value
        },
    )


@bp.get("/reports/<name>.csv")
@admin_required
def export(name):
    rows, sections = _sections()

    out = io.StringIO()
    writer = csv.writer(out)

    # New export: Base Code with only 1L, 4L, 10L and 20L stock columns
    if name == "base-code-packs":
        writer.writerow(["Base Code", "1L", "4L", "10L", "20L"])

        pack_labels = {
            1.0: "1L",
            4.0: "4L",
            10.0: "10L",
            20.0: "20L",
        }

        by_code = {}

        for row in rows:
            litres = float(row.litres)

            label = next(
                (
                    column
                    for size, column in pack_labels.items()
                    if abs(litres - size) < 0.0005
                ),
                None,
            )

            # Skip other pack sizes
            if label is None:
                continue

            code_key = row.base_code_id

            if code_key not in by_code:
                by_code[code_key] = {
                    "code": row.code,
                    "1L": 0,
                    "4L": 0,
                    "10L": 0,
                    "20L": 0,
                }

            by_code[code_key][label] = row.qty

        # Export configured base codes with at least one of the four pack sizes
        for item in sorted(
            by_code.values(),
            key=lambda value: value["code"].casefold(),
        ):
            writer.writerow([
                item["code"],
                item["1L"],
                item["4L"],
                item["10L"],
                item["20L"],
            ])

    # Existing summary reports
    elif name in sections:
        _title, header, data = sections[name]

        writer.writerow(header)

        for key, value in data.items():
            writer.writerow([
                key,
                value["cans"],
                value["litres"],
            ])

    # Existing full inventory and low-stock reports
    elif name in ("inventory", "low-stock"):
        writer.writerow([
            "Category",
            "Group",
            "Product",
            "Base code",
            "Pack",
            "Cans",
            "Litres",
            "Minimum stock",
        ])

        export_rows = (
            rows
            if name == "inventory"
            else inv.variant_rows(low_only=True)
        )

        for row in export_rows:
            writer.writerow([
                row.category,
                row.group or "",
                row.product,
                row.code,
                row.pack,
                row.qty,
                round(row.qty * row.litres, 2),
                row.minimum_stock,
            ])

    else:
        abort(404)

    # UTF-8 BOM helps Excel display text correctly
    csv_content = "\ufeff" + out.getvalue()

    return Response(
        csv_content,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f"attachment; filename={name}.csv"
            )
        },
    )
