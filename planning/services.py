"""Planning services: Low-Stock Lists and the sales-history upload."""
import csv
import io
from datetime import date, datetime

from django.db import transaction
from django.utils import timezone

from catalog.models import Item
from ledger.models import counts_for
from notifications.models import Reminder

from .models import HistoricalSale, LowStockList, LowStockListEntry, LowStockSchedule


def low_items(company):
    """Items below their limit, plus anything at zero or below. Returns [(item, count)]."""
    items = list(Item.objects.filter(company=company, is_archived=False).exclude(kind=Item.BUNDLE))
    counts = counts_for(company, items)
    out = []
    for item in items:
        count = counts.get(item.id, 0)
        if count <= 0 or (item.low_stock_limit and count < item.low_stock_limit):
            out.append((item, count))
    return sorted(out, key=lambda pair: (pair[1], pair[0].name))


def generate_low_stock_list(company, send_reminder=True):
    with transaction.atomic():
        lst = LowStockList.objects.create(company=company)
        entries = [
            LowStockListEntry(low_stock_list=lst, item=item, count_at_generation=count,
                              limit_at_generation=item.low_stock_limit)
            for item, count in low_items(company)
        ]
        LowStockListEntry.objects.bulk_create(entries)
        if send_reminder:
            lines = "\n".join(f"- {e.item.name} ({e.item.sku}): {e.count_at_generation} left, limit {e.limit_at_generation}"
                              for e in entries) or "Nothing is running low right now."
            Reminder.objects.create(
                company=company, kind=Reminder.LIST_READY,
                subject=f"Your Low-Stock List is ready ({len(entries)} items)",
                body=f"Items running low at {timezone.localtime().strftime('%b %d, %Y %I:%M %p')}:\n\n{lines}",
            )
    return lst


def run_due_schedules():
    made = 0
    for schedule in LowStockSchedule.objects.filter(is_active=True, next_run_at__lte=timezone.now()).select_related("company"):
        generate_low_stock_list(schedule.company)
        schedule.advance()
        schedule.save(update_fields=["next_run_at"])
        made += 1
    return made


# ------------------------------------------------------------ history upload (FR-25)

DATE_HEADERS = {"date", "order date", "sold on", "sold_on", "created at", "order_date"}
SKU_HEADERS = {"sku", "product sku", "item sku"}
QTY_HEADERS = {"quantity", "qty", "units", "quantity sold"}


class UploadError(Exception):
    pass


def _find(headers, wanted):
    for i, h in enumerate(headers):
        if h.strip().lower() in wanted:
            return i
    return None


def _parse_date(text):
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text).date()
    except ValueError as exc:
        raise UploadError(f"Can't read the date '{text}'. Use a format like 2026-10-26.") from exc


def import_history_csv(company, uploaded_file):
    """Reads a CSV with date, SKU and quantity columns.

    Column names are matched loosely (e.g. 'Order Date', 'Qty'), so a
    spreadsheet export usually works as is. Faire's own export: send a
    sample file so its exact columns can be added here (see README).
    """
    raw = uploaded_file.read()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise UploadError("The file is empty.")
    headers = rows[0]
    di, si, qi = _find(headers, DATE_HEADERS), _find(headers, SKU_HEADERS), _find(headers, QTY_HEADERS)
    missing = [n for n, i in (("date", di), ("SKU", si), ("quantity", qi)) if i is None]
    if missing:
        raise UploadError("Couldn't find these columns: " + ", ".join(missing) + ". The first row must name the columns.")
    items = {i.sku: i for i in Item.objects.filter(company=company)}
    sales = []
    for n, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        try:
            qty = int(float(row[qi]))
        except (ValueError, IndexError) as exc:
            raise UploadError(f"Row {n}: the quantity isn't a number.") from exc
        sku = row[si].strip()
        sales.append(HistoricalSale(company=company, sold_on=_parse_date(row[di]), sku=sku, quantity=qty,
                                    item=items.get(sku), source_file=getattr(uploaded_file, "name", "")))
    HistoricalSale.objects.bulk_create(sales)
    unmatched = sorted({s.sku for s in sales if s.item is None})
    return len(sales), unmatched
