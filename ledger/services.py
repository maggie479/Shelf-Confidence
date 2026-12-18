"""Inventory Ledger services: the ONLY code that changes stock.

The most important function here is `record_sale`. It follows the
"Record Sale" contract from the design document (ADR-002):

- Idempotent: the same Faire order can arrive any number of times and stock
  drops exactly once. The key is (Company, Sales Channel, Faire order ID).
- Atomic: a sale, its Bundle parts, its Supplies and its Reminder rows are
  saved together in one database transaction, or not at all.
- Safe to retry: if anything goes wrong, calling again with the same order
  is always safe.
"""
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from django.db import transaction
from django.utils import timezone

from catalog.models import BundleComponent, Item, SupplyConsumptionRule
from channels.models import ChannelOrder, ChannelOrderLine
from notifications.models import Reminder

from .models import StockMovement, counts_for


class LedgerError(Exception):
    """A request the Ledger refuses (nothing was changed)."""


# ---------------------------------------------------------------- results

RECORDED = "RECORDED"                  # this call saved the sale
ALREADY_RECORDED = "ALREADY_RECORDED"  # an earlier call already saved it; nothing changed
NEEDS_REVIEW = "NEEDS_REVIEW"          # an item isn't linked to a Product; no stock change
PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"  # same order ID, different contents; no stock change
SKIPPED = "SKIPPED"                    # order was ignored or cancelled earlier
CANCELLED = "CANCELLED"                # stock from a cancelled order was returned
ALREADY_CANCELLED = "ALREADY_CANCELLED"


@dataclass
class SaleLine:
    external_item_id: str
    quantity: int
    sku: str = ""
    name: str = ""
    product_id: Optional[int] = None  # filled in by Channel Integration when the item is linked


@dataclass
class Result:
    outcome: str
    order: Optional[ChannelOrder] = None
    movements: list = field(default_factory=list)
    reached_zero: list = field(default_factory=list)
    detail: str = ""


def fingerprint(lines, placed_at):
    """A short code that changes if the order's lines change.

    Uses Faire's own item IDs (not our Product links), so linking an item
    between retries does not look like a changed order.
    """
    data = {
        "lines": sorted([[l.external_item_id, int(l.quantity)] for l in lines]),
        "placed_at": placed_at.isoformat(),
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- sales

def record_sale(channel, external_order_id, placed_at, lines):
    """Record one accepted Faire order. See the module docstring."""
    if not lines:
        raise LedgerError("An order needs at least one line.")
    if any(int(l.quantity) < 1 for l in lines):
        raise LedgerError("Every line needs a quantity of 1 or more.")

    company = channel.company
    fp = fingerprint(lines, placed_at)

    with transaction.atomic():
        # Claim the idempotency key. The database allows only one row per
        # (company, channel, order ID); a second caller waits, then finds it.
        order, created = ChannelOrder.objects.select_for_update().get_or_create(
            company=company,
            channel=channel,
            external_order_id=external_order_id,
            defaults={"status": ChannelOrder.NEEDS_REVIEW, "placed_at": placed_at, "fingerprint": fp},
        )

        if order.recorded_at is not None:
            if order.fingerprint == fp:
                return Result(ALREADY_RECORDED, order, list(order.movements.all()))
            if order.status != ChannelOrder.CANCELLED:
                order.status = ChannelOrder.PAYLOAD_MISMATCH
                order.note = "Faire sent this order again with different items or quantities. Stock was not changed."
                order.save(update_fields=["status", "note", "updated_at"])
            return Result(PAYLOAD_MISMATCH, order, detail=order.note)

        if order.status in (ChannelOrder.IGNORED, ChannelOrder.CANCELLED):
            return Result(SKIPPED, order)

        # Not counted yet: keep the newest copy of the lines.
        if created or order.fingerprint != fp:
            order.lines.all().delete()
            ChannelOrderLine.objects.bulk_create(
                ChannelOrderLine(
                    order=order, external_item_id=l.external_item_id, sku=l.sku, name=l.name, quantity=l.quantity
                )
                for l in lines
            )
            order.fingerprint = fp
            order.placed_at = placed_at

        # Every line must point at a Product of this Company.
        unlinked = [l for l in lines if l.product_id is None]
        if unlinked:
            order.status = ChannelOrder.NEEDS_REVIEW
            order.note = "Not linked to a Product: " + ", ".join(l.sku or l.external_item_id for l in unlinked)
            order.save()
            return Result(NEEDS_REVIEW, order, detail=order.note)

        products = {p.id: p for p in Item.objects.filter(company=company, id__in=[l.product_id for l in lines])}
        if len(products) != len({l.product_id for l in lines}):
            raise LedgerError("A line points at a Product that does not belong to this Company.")

        product_units, bundle_units, problem = _expand(products, lines)
        if problem:
            order.status = ChannelOrder.NEEDS_REVIEW
            order.note = problem
            order.save()
            return Result(NEEDS_REVIEW, order, detail=problem)

        supply_use = _supplies_used(company, product_units)

        # Lock the affected items (in a fixed order, to avoid deadlocks) so
        # two stock changes to the same item take turns (Q-COR-02).
        item_ids = sorted(set(product_units) | {pid for (pid, _b) in bundle_units} | set(supply_use))
        list(Item.objects.select_for_update().filter(id__in=item_ids).order_by("id"))
        before = counts_for(company, item_ids)

        now = timezone.now()
        new = []
        for (product_id, bundle_id), units in bundle_units.items():
            new.append(StockMovement(
                company=company, item_id=product_id, type=StockMovement.SALE, quantity=-units,
                occurred_at=placed_at, channel_order=order, sold_in_bundle_id=bundle_id,
            ))
        for supply_id, amount in supply_use.items():
            if amount:
                new.append(StockMovement(
                    company=company, item_id=supply_id, type=StockMovement.SALE, quantity=-amount,
                    occurred_at=placed_at, channel_order=order, note="Used to fulfil the order",
                ))
        StockMovement.objects.bulk_create(new)

        after = counts_for(company, item_ids)
        reached_zero = [i for i in item_ids if before.get(i, 0) > 0 and after.get(i, 0) <= 0]
        _queue_out_of_stock_reminders(company, reached_zero, after)

        order.status = ChannelOrder.RECORDED
        order.recorded_at = now
        order.note = ""
        order.save()
        return Result(RECORDED, order, new, reached_zero)


def _expand(products, lines):
    """Open up Bundles into their Products.

    Returns (units per Product, units per (Product, Bundle-or-None), problem).
    """
    product_units = defaultdict(int)
    bundle_units = defaultdict(int)
    for l in lines:
        item = products[l.product_id]
        if item.kind == Item.BUNDLE:
            parts = list(BundleComponent.objects.filter(bundle=item))
            if not parts:
                return None, None, f"Bundle '{item.name}' has no items in it yet."
            for part in parts:
                units = part.quantity * l.quantity
                product_units[part.component_id] += units
                bundle_units[(part.component_id, item.id)] += units
        elif item.kind == Item.SUPPLY:
            return None, None, f"'{item.name}' is a Supply, not a Product."
        else:
            product_units[item.id] += l.quantity
            bundle_units[(item.id, None)] += l.quantity
    return product_units, bundle_units, None


def _supplies_used(company, product_units):
    use = defaultdict(int)
    for rule in SupplyConsumptionRule.objects.filter(company=company, supply__is_archived=False):
        use[rule.supply_id] += rule.amount_for(product_units)
    return use


def _queue_out_of_stock_reminders(company, item_ids, counts):
    if not item_ids:
        return
    names = {i.id: i.name for i in Item.objects.filter(id__in=item_ids)}
    for item_id in item_ids:
        Reminder.objects.create(
            company=company,
            kind=Reminder.OUT_OF_STOCK,
            subject=f"Out of stock: {names[item_id]}",
            body=f"{names[item_id]} is now at {counts.get(item_id, 0)} after a sale. "
                 f"Record a restock in Shelf Confidence when new stock arrives.",
        )


def _source(channel):
    return "PayPal invoice" if channel.kind == "PAYPAL" else "Faire order"


def cancel_sale(channel, external_order_id):
    """A cancelled Faire order returns its stock, exactly once (decision #4)."""
    with transaction.atomic():
        order = (
            ChannelOrder.objects.select_for_update()
            .filter(company=channel.company, channel=channel, external_order_id=external_order_id)
            .first()
        )
        if order is None:
            return Result(SKIPPED, detail="Never counted, nothing to return.")
        if order.status == ChannelOrder.CANCELLED:
            return Result(ALREADY_CANCELLED, order)
        movements = []
        if order.recorded_at is not None:
            sales = list(order.movements.filter(type=StockMovement.SALE))
            list(Item.objects.select_for_update().filter(id__in=sorted({m.item_id for m in sales})).order_by("id"))
            now = timezone.now()
            movements = StockMovement.objects.bulk_create(
                StockMovement(
                    company=order.company, item_id=m.item_id, type=StockMovement.CANCELLATION,
                    quantity=-m.quantity, occurred_at=now, channel_order=order,
                    sold_in_bundle_id=m.sold_in_bundle_id, note=f"{_source(channel)} cancelled",
                )
                for m in sales
            )
        order.status = ChannelOrder.CANCELLED
        order.note = f"{_source(channel)} cancelled." + (" Stock returned." if movements else "")
        order.save()
        return Result(CANCELLED, order, movements)


# ---------------------------------------------------------------- manual entries

def record_restock(item, quantity, user=None, note=""):
    """New stock arrived (FR-13). Owners and Employees can do this."""
    if quantity < 1:
        raise LedgerError("A restock must add 1 or more.")
    if not item.has_stock:
        raise LedgerError("Bundles have no stock of their own. Restock the items inside it.")
    with transaction.atomic():
        Item.objects.select_for_update().filter(id=item.id).first()
        return StockMovement.objects.create(
            company=item.company, item=item, type=StockMovement.RESTOCK, quantity=quantity,
            occurred_at=timezone.now(), recorded_by=user, note=note,
        )


def set_opening_balance(item, quantity, user=None, note="Opening balance"):
    """A Product's starting count (FR-14). Only one per item."""
    if quantity < 0:
        raise LedgerError("A starting count can't be below zero.")
    if not item.has_stock:
        raise LedgerError("Bundles have no stock of their own.")
    with transaction.atomic():
        Item.objects.select_for_update().filter(id=item.id).first()
        if StockMovement.objects.filter(item=item, type=StockMovement.OPENING_BALANCE).exists():
            raise LedgerError(f"{item.name} already has a starting count. Use a restock to add more.")
        return StockMovement.objects.create(
            company=item.company, item=item, type=StockMovement.OPENING_BALANCE, quantity=quantity,
            occurred_at=timezone.now(), recorded_by=user, note=note,
        )


def has_opening_balance(item):
    return StockMovement.objects.filter(item=item, type=StockMovement.OPENING_BALANCE).exists()
