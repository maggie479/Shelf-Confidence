"""Faire Connector tests: sample sync, outages (Q-REL-01), onboarding import (FR-24)."""
from datetime import datetime

import pytest

from catalog.models import Item
from channels.faire import FaireLine, FaireOrder, FaireProduct, FaireUnavailable, SampleFaireClient
from channels.models import ChannelItemLink, ChannelOrder
from channels.services import import_catalog, sync_channel
from ledger.models import current_count
from ledger.services import set_opening_balance


def order(oid, state, updated, lines, placed="2026-10-20T09:00:00-07:00"):
    return FaireOrder(oid, state, datetime.fromisoformat(placed), updated, lines)


class FakeClient:
    def __init__(self, orders=(), products=(), down=False):
        self.orders, self.products, self.down = list(orders), list(products), down

    def list_orders_since(self, cursor):
        if self.down:
            raise FaireUnavailable("Faire timed out")
        return [o for o in self.orders if not cursor or o.updated_at > cursor]

    def list_products(self):
        return self.products


@pytest.fixture
def lav(company):
    item = Item.objects.create(company=company, name="Lavender", sku="LAV")
    set_opening_balance(item, 50)
    return item


def test_new_orders_are_ignored_until_accepted(channel, lav):
    sync_channel(channel, FakeClient([order("1", "NEW", "t1", [FaireLine("x", 5, "LAV")])]))
    assert current_count(lav) == 50


def test_accepted_order_auto_matches_by_sku(channel, lav):
    sync_channel(channel, FakeClient([order("1", "ACCEPTED", "t1", [FaireLine("x", 5, "LAV")])]))
    assert current_count(lav) == 45
    assert ChannelItemLink.objects.get(external_item_id="x").product == lav


def test_q_rel_01_outage_loses_nothing(channel, lav):
    orders = [order(str(n), "ACCEPTED", f"t{n}", [FaireLine("x", 1, "LAV")]) for n in range(1, 6)]
    first = sync_channel(channel, FakeClient(orders, down=True))
    assert not first["ok"]
    channel.refresh_from_db()
    assert channel.sync_cursor == "" and channel.last_successful_sync_at is None
    assert sync_channel(channel, FakeClient(orders))["ok"]
    assert current_count(lav) == 45
    # a repeated sync from an old bookmark is harmless
    channel.sync_cursor = ""
    channel.save()
    sync_channel(channel, FakeClient(orders))
    assert current_count(lav) == 45


def test_cancelled_after_accepted_returns_stock(channel, lav):
    lines = [FaireLine("x", 4, "LAV")]
    sync_channel(channel, FakeClient([order("9", "ACCEPTED", "t1", lines)]))
    sync_channel(channel, FakeClient([order("9", "CANCELED", "t2", lines)]))
    assert current_count(lav) == 50
    assert ChannelOrder.objects.get(external_order_id="9").status == ChannelOrder.CANCELLED


def test_sample_data_end_to_end(channel, company):
    # Same setup as the demo: Bundle first, then the import, then the sync.
    gift = Item.objects.create(company=company, kind=Item.BUNDLE, name="Gift", sku="GIFT-3")
    import_catalog(channel, SampleFaireClient())
    from catalog.models import BundleComponent
    for sku in ("CND-LAV", "CND-CED", "CND-CIT"):
        BundleComponent.objects.create(bundle=gift, component=Item.objects.get(sku=sku))
    result = sync_channel(channel, SampleFaireClient())
    assert dict(result["results"]) == {
        "FA-1001": "RECORDED", "FA-1002": "RECORDED", "FA-1003": "NEEDS_REVIEW",
        "FA-1004": "SKIPPED", "FA-1005": "SKIPPED",
    }
    assert current_count(Item.objects.get(sku="CND-LAV")) == 300 - 62
    assert current_count(Item.objects.get(sku="MATCH-01")) == 0


def test_import_matches_by_sku_and_sets_starting_counts_once(channel, lav):
    client = FakeClient(products=[FaireProduct("x", "LAV", "Lavender", 999), FaireProduct("y", "NEW", "New thing", 7)])
    import_catalog(channel, client)
    import_catalog(channel, client)  # running it twice changes nothing
    assert current_count(lav) == 50  # already had a starting count
    assert current_count(Item.objects.get(sku="NEW")) == 7
    assert Item.objects.filter(sku="NEW").count() == 1
