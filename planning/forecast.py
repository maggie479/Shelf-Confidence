"""Manufacturing Forecast (FR-20): when to order or make more of each item.

Plain-language version:
- Look at the last 8 weeks of sales for an item: Faire sales recorded in the
  Inventory Ledger (minus cancelled ones) plus past sales the company uploaded.
- Average daily sales = units sold in those 8 weeks / 56 days.
- Days left = what's on hand / average daily sales.
- Order-by date = the day it runs out, minus the item's lead time (default 7 days).
- Suggested quantity = enough for the lead time plus 30 more days, minus what's on hand.
- Items with less than 8 weeks of sales history show "Not enough history yet".

This is a simple average, not AI. It never changes any counts.
"""
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone

from catalog.models import Item
from ledger.models import StockMovement, counts_for
from planning.models import HistoricalSale

WINDOW_DAYS = 56   # 8 weeks of history (FR-20)
COVER_DAYS = 30    # a suggested order covers the lead time plus 30 days
SOON_DAYS = 7      # "order this week"

ORDER_NOW = "order_now"
ORDER_SOON = "order_soon"
OK = "ok"
NO_SALES = "no_sales"
NOT_ENOUGH_HISTORY = "not_enough_history"


@dataclass
class Forecast:
    item: Item
    count: int
    status: str
    daily: float = 0.0
    days_left: float | None = None
    runs_out: date | None = None
    order_by: date | None = None
    suggested: int = 0
    history_days: int = 0

    @property
    def needs_action(self):
        return self.status in (ORDER_NOW, ORDER_SOON)


def forecasts_for(company, items=None, today=None):
    """One Forecast per active Product and Supply (Bundles have no stock of their own)."""
    today = today or timezone.localdate()
    start = today - timedelta(days=WINDOW_DAYS)
    if items is None:
        items = Item.objects.filter(company=company, is_archived=False, kind__in=[Item.PRODUCT, Item.SUPPLY])
    items = [i for i in items if i.kind != Item.BUNDLE]
    ids = [i.id for i in items]
    counts = counts_for(company, ids)

    sold = defaultdict(int)       # units sold in the 8-week window
    first_sale = {}               # earliest sale date seen for each item
    sales = StockMovement.objects.filter(
        company=company, item_id__in=ids, type__in=[StockMovement.SALE, StockMovement.CANCELLATION]
    ).values_list("item_id", "type", "quantity", "occurred_at")
    for item_id, kind, qty, occurred in sales:
        day = timezone.localdate(occurred)
        if kind == StockMovement.SALE:
            first_sale[item_id] = min(first_sale.get(item_id, day), day)
        if start < day <= today:
            sold[item_id] += -qty   # sales are negative; a cancellation gives units back
    history = HistoricalSale.objects.filter(company=company, item_id__in=ids).values_list("item_id", "sold_on", "quantity")
    for item_id, day, qty in history:
        first_sale[item_id] = min(first_sale.get(item_id, day), day)
        if start < day <= today:
            sold[item_id] += qty

    results = []
    for item in items:
        count = counts.get(item.id, 0)
        history_days = (today - first_sale[item.id]).days if item.id in first_sale else 0
        if history_days < WINDOW_DAYS:
            results.append(Forecast(item, count, NOT_ENOUGH_HISTORY, history_days=history_days))
            continue
        daily = max(sold[item.id], 0) / WINDOW_DAYS
        if daily <= 0:
            results.append(Forecast(item, count, NO_SALES, history_days=history_days))
            continue
        on_hand = max(count, 0)
        days_left = on_hand / daily
        runs_out = today + timedelta(days=math.floor(days_left))
        order_by = runs_out - timedelta(days=item.lead_time_days)
        suggested = max(0, math.ceil(daily * (item.lead_time_days + COVER_DAYS)) - on_hand)
        if order_by <= today:
            status = ORDER_NOW
        elif order_by <= today + timedelta(days=SOON_DAYS):
            status = ORDER_SOON
        else:
            status = OK
        results.append(Forecast(item, count, status, daily, days_left, runs_out, order_by, suggested, history_days))
    order = {ORDER_NOW: 0, ORDER_SOON: 1, OK: 2, NO_SALES: 3, NOT_ENOUGH_HISTORY: 4}
    results.sort(key=lambda f: (order[f.status], f.order_by or date.max, f.item.name))
    return results
