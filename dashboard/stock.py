"""Turns ledger counts into rows for the screens (count + status)."""
from dataclasses import dataclass

from catalog.models import Item
from channels.models import ChannelItemLink
from ledger.models import counts_for

OUT, LOW, IN = "out", "low", "in"


def status_for(count, limit):
    if count <= 0:
        return OUT
    if limit and count < limit:
        return LOW
    return IN


def bundles_buildable(bundle, counts):
    """How many of this Bundle the items on hand could make. Bundles have no stock of their own."""
    parts = list(bundle.components.all())
    if not parts:
        return 0
    return max(0, min(counts.get(p.component_id, 0) // max(p.quantity, 1) for p in parts))


@dataclass
class Row:
    item: Item
    count: int
    status: str
    parts: int | None  # number of different items in a Bundle
    on_faire: bool

    @property
    def is_bundle(self):
        return self.item.kind == Item.BUNDLE


def rows_for(company, items):
    counts = counts_for(company)
    on_faire = set(ChannelItemLink.objects.filter(channel__company=company).values_list("product_id", flat=True))
    rows = []
    for item in items.prefetch_related("components"):
        if item.kind == Item.BUNDLE:
            count, parts = bundles_buildable(item, counts), len(item.components.all())
        else:
            count, parts = counts.get(item.id, 0), None
        rows.append(Row(item, count, status_for(count, item.low_stock_limit), parts, item.id in on_faire))
    return rows
