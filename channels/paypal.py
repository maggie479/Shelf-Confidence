"""PayPal invoices: count sales from invoices the store sends through PayPal.

The Owner downloads PayPal's Activity Download report as a CSV (PayPal >
Reports > Activity download) and uploads it. Every invoice counts as soon as it
comes in, paid or not (payment is usually due on receipt), through the same
Record Sale step as a Faire order, so:

- Bundles lower each item inside them and supply rules are applied;
- uploading the same file twice never counts an invoice twice (the invoice
  number is the idempotency key, like a Faire order ID);
- items whose SKU doesn't match a product go to the review list.

Columns are found by name, so their order doesn't matter. A simple CSV with
Invoice Number, Date, SKU and Quantity columns works too.
"""
import csv
import io
from collections import OrderedDict
from datetime import datetime, time

from django.utils import timezone

from ledger import services as ledger
from planning.services import UploadError, _parse_date

from .faire import FaireLine
from .models import SalesChannel
from .services import resolve_lines

ID_HEADERS = ["invoice number", "invoice number text", "invoice id", "invoice", "transaction id"]
DATE_HEADERS = ["date", "invoice date", "transaction initiation date", "created"]
SKU_HEADERS = ["item id", "sku", "item sku", "item number"]
NAME_HEADERS = ["item title", "item name", "name of item", "description"]
QTY_HEADERS = ["quantity", "qty", "item quantity"]
STATUS_HEADERS = ["status", "transaction status", "invoice status"]
# Every invoice counts as soon as it comes in, paid or not.
# These never count: drafts weren't sent, and the rest were called off.
NOT_AN_ORDER = {"draft"}
CANCELLED = {"canceled", "cancelled", "voided", "void", "denied", "reversed", "refunded", "removed"}


def _find(headers, wanted):
    lowered = [h.strip().lower() for h in headers]
    for name in wanted:  # earlier names win (an invoice number beats a transaction ID)
        if name in lowered:
            return lowered.index(name)
    return None


def parse_invoices(uploaded_file):
    """Returns (invoices, cancelled_ids, skipped_rows). invoices: OrderedDict id -> {"date", "lines"}."""
    raw = uploaded_file.read()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise UploadError("The file is empty.")
    headers = rows[0]
    idi, di, si = _find(headers, ID_HEADERS), _find(headers, DATE_HEADERS), _find(headers, SKU_HEADERS)
    ni, qi, sti = _find(headers, NAME_HEADERS), _find(headers, QTY_HEADERS), _find(headers, STATUS_HEADERS)
    missing = [n for n, i in (("invoice number", idi), ("date", di), ("item ID or SKU", si)) if i is None]
    if missing:
        raise UploadError("Couldn't find these columns: " + ", ".join(missing)
                          + ". Download PayPal's Activity report as CSV with the Item ID and Invoice Number fields.")
    invoices, cancelled, skipped = OrderedDict(), OrderedDict(), 0
    for n, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        cell = lambda i: row[i].strip() if i is not None and i < len(row) else ""
        status = cell(sti).lower()
        invoice_id, sku = cell(idi), cell(si)
        if status in CANCELLED:
            if invoice_id:
                cancelled[invoice_id] = True   # give its stock back if it was counted
            else:
                skipped += 1
            continue
        if status in NOT_AN_ORDER:
            skipped += 1
            continue
        if not invoice_id or not sku:
            skipped += 1  # e.g. a fee or transfer row with no item
            continue
        try:
            qty = int(float(cell(qi) or 1))
        except ValueError as exc:
            raise UploadError(f"Row {n}: the quantity isn't a number.") from exc
        if qty < 1:
            skipped += 1
            continue
        invoice = invoices.setdefault(invoice_id, {"date": _parse_date(cell(di)), "lines": OrderedDict()})
        line = invoice["lines"].setdefault(sku, {"qty": 0, "name": cell(ni)})
        line["qty"] += qty
    for invoice_id in cancelled:
        invoices.pop(invoice_id, None)        # a cancelled invoice is never counted
    return invoices, list(cancelled), skipped


def paypal_channel(company):
    channel, _ = SalesChannel.objects.get_or_create(
        company=company, kind=SalesChannel.PAYPAL, defaults={"mode": SalesChannel.LIVE}
    )
    return channel


def import_invoices(company, uploaded_file):
    """Records every paid invoice in the file. Returns a summary dict of counts."""
    invoices, cancelled_ids, skipped = parse_invoices(uploaded_file)
    channel = paypal_channel(company)
    summary = {"recorded": 0, "already": 0, "review": 0, "changed": 0, "cancelled": 0, "skipped_rows": skipped}
    for invoice_id, inv in invoices.items():
        placed_at = timezone.make_aware(datetime.combine(inv["date"], time(12)))
        lines = resolve_lines(channel, [
            FaireLine(external_item_id=sku, quantity=l["qty"], sku=sku, name=l["name"])
            for sku, l in inv["lines"].items()
        ])
        result = ledger.record_sale(channel, invoice_id, placed_at, lines)
        key = {ledger.RECORDED: "recorded", ledger.ALREADY_RECORDED: "already",
               ledger.NEEDS_REVIEW: "review", ledger.PAYLOAD_MISMATCH: "changed"}.get(result.outcome)
        if key:
            summary[key] += 1
    for invoice_id in cancelled_ids:
        result = ledger.cancel_sale(channel, invoice_id)
        if result.outcome == ledger.CANCELLED:
            summary["cancelled"] += 1
    return summary
