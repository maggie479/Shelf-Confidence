"""Faire Connector: turns Faire data into calls to the Inventory Ledger.

- sync_channel: reads new or changed Faire orders and records them.
- import_catalog: the one-time onboarding import of Products and stock (FR-24).
- link_item / ignore_order: the Owner's actions on the review list.
"""
import logging

from django.db import transaction
from django.utils import timezone

from catalog.models import Item
from ledger import services as ledger

from .faire import CANCELLED_STATES, COUNTED_STATES, FaireUnavailable, client_for
from .models import ChannelItemLink, ChannelOrder, SalesChannel

log = logging.getLogger(__name__)


def resolve_lines(channel, faire_lines):
    """Match Faire items to Products: an existing link first, else the same SKU (auto-match)."""
    resolved = []
    for fl in faire_lines:
        link = ChannelItemLink.objects.filter(channel=channel, external_item_id=fl.external_item_id).first()
        product = link.product if link else None
        if product is None and fl.sku:
            product = Item.objects.filter(
                company=channel.company, sku=fl.sku, kind__in=[Item.PRODUCT, Item.BUNDLE]
            ).first()
            if product:
                ChannelItemLink.objects.get_or_create(
                    channel=channel, external_item_id=fl.external_item_id, defaults={"product": product}
                )
        resolved.append(ledger.SaleLine(
            external_item_id=fl.external_item_id, quantity=fl.quantity, sku=fl.sku, name=fl.name,
            product_id=product.id if product else None,
        ))
    return resolved


def process_order(channel, faire_order):
    if faire_order.state in CANCELLED_STATES:
        return ledger.cancel_sale(channel, faire_order.external_order_id)
    if faire_order.state in COUNTED_STATES:
        lines = resolve_lines(channel, faire_order.lines)
        return ledger.record_sale(channel, faire_order.external_order_id, faire_order.placed_at, lines)
    return ledger.Result(ledger.SKIPPED, detail=f"Not accepted yet (state {faire_order.state}).")


def sync_channel(channel, client=None):
    """One sync run for one Company's Faire connection.

    The bookmark (sync_cursor) only moves forward after every order in the
    batch has a definite answer. If Faire is down or something fails, the
    next run asks again from the same bookmark, so no order is lost
    (Q-REL-01), and repeats are harmless because record_sale is idempotent.
    """
    client = client or client_for(channel)
    channel.last_attempt_at = timezone.now()
    try:
        orders = client.list_orders_since(channel.sync_cursor)
    except (FaireUnavailable, NotImplementedError) as exc:
        channel.last_error = str(exc)
        channel.save(update_fields=["last_attempt_at", "last_error"])
        return {"ok": False, "error": str(exc), "results": []}

    results = []
    cursor = channel.sync_cursor
    for order in orders:
        try:
            result = process_order(channel, order)
        except Exception as exc:  # stop here; the next run retries from this order
            # The bookmark is NOT moved, so the next run re-reads this whole
            # batch. Orders already counted come back as "already recorded".
            log.exception("Faire order %s failed", order.external_order_id)
            channel.last_error = f"Order {order.external_order_id}: {exc}"
            channel.save(update_fields=["last_attempt_at", "last_error"])
            return {"ok": False, "error": channel.last_error, "results": results}
        results.append((order.external_order_id, result.outcome))
        cursor = max(cursor or "", order.updated_at)

    channel.sync_cursor = cursor or ""
    channel.last_successful_sync_at = timezone.now()
    channel.last_error = ""
    channel.save(update_fields=["sync_cursor", "last_attempt_at", "last_successful_sync_at", "last_error"])
    return {"ok": True, "error": "", "results": results}


def import_catalog(channel, client=None, user=None):
    """Onboarding import (FR-24): Faire's Products and stock become Shelf Confidence Products.

    Items auto-match an existing Product by SKU; otherwise a new Product is
    made. A starting count is set from Faire's stock only if the Product
    doesn't have one yet.
    """
    client = client or client_for(channel)
    created = matched = balances = 0
    for fp in client.list_products():
        with transaction.atomic():
            product = Item.objects.filter(company=channel.company, sku=fp.sku).first() if fp.sku else None
            if product:
                matched += 1
            else:
                product = Item.objects.create(
                    company=channel.company, kind=Item.PRODUCT, name=fp.name or fp.sku, sku=fp.sku or fp.external_item_id
                )
                created += 1
            ChannelItemLink.objects.update_or_create(
                channel=channel, external_item_id=fp.external_item_id, defaults={"product": product}
            )
            if fp.inventory is not None and product.has_stock and not ledger.has_opening_balance(product):
                ledger.set_opening_balance(product, max(int(fp.inventory), 0), user=user, note="Imported from Faire")
                balances += 1
    return f"{created} new Products, {matched} matched by SKU, {balances} starting counts set."


def link_item(order, external_item_id, product):
    """Owner links an unmatched Faire item; every waiting order with it is counted now."""
    channel = order.channel
    ChannelItemLink.objects.update_or_create(
        channel=channel, external_item_id=external_item_id, defaults={"product": product}
    )
    results = []
    waiting = ChannelOrder.objects.filter(
        channel=channel, status=ChannelOrder.NEEDS_REVIEW, lines__external_item_id=external_item_id
    ).distinct()
    for waiting_order in waiting:
        results.append(reprocess(waiting_order))
    return results


def reprocess(order):
    from .faire import FaireLine

    faire_lines = [FaireLine(l.external_item_id, l.quantity, l.sku, l.name) for l in order.lines.all()]
    lines = resolve_lines(order.channel, faire_lines)
    return ledger.record_sale(order.channel, order.external_order_id, order.placed_at, lines)


def ignore_order(order):
    if order.recorded_at is None and order.status == ChannelOrder.NEEDS_REVIEW:
        order.status = ChannelOrder.IGNORED
        order.note = "Ignored by an Owner. Stock was not changed."
        order.save()
        return True
    if order.status == ChannelOrder.PAYLOAD_MISMATCH:
        # The original version was already counted; the Owner accepts it as is.
        order.status = ChannelOrder.RECORDED
        order.note = "Owner kept the original version of this order."
        order.save()
        return True
    return False


def active_channels():
    return SalesChannel.objects.filter(is_active=True, kind=SalesChannel.FAIRE).select_related("company")
