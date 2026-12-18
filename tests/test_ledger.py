"""Record Sale contract tests (design: Q-COR-01..04, FR-11, FR-12, FR-26, FR-28)."""
import threading

import pytest
from django.db import connection

from catalog.models import BundleComponent, Item
from channels.models import ChannelOrder
from ledger import services as ledger
from ledger.models import StockMovement, current_count
from notifications.models import Reminder
from tests.conftest import PLACED, Shop


def counts(*items):
    return [current_count(i) for i in items]


def test_q_cor_03_bundle_and_supplies(shop, channel):
    """A Bundle of 3 Products plus 1 other Product: every item inside a Bundle counts."""
    result = ledger.record_sale(channel, "O-1", PLACED, [shop.line(shop.bundle, 1), shop.line(shop.D, 1)])
    assert result.outcome == ledger.RECORDED
    assert counts(shop.A, shop.B, shop.C, shop.D) == [99, 99, 99, 99]
    assert counts(shop.box, shop.label) == [99, 99]
    assert current_count(shop.baggy) == 96  # 4 baggies: A, B, C and D


def test_q_cor_04_baggy_holds_20_units(company, channel):
    shop = Shop(company, channel, baggy_units=20, start=500, supply_start=100)
    ledger.record_sale(channel, "O-200", PLACED, [shop.line(shop.A, 200)])
    assert current_count(shop.baggy) == 90  # 200 units / 20 = 10 baggies


def test_baggies_round_up_per_product(company, channel):
    shop = Shop(company, channel, baggy_units=20, start=500, supply_start=100)
    ledger.record_sale(channel, "O-2", PLACED, [shop.line(shop.A, 60), shop.line(shop.B, 15)])
    assert current_count(shop.baggy) == 96  # 3 + 1


def test_bundle_with_two_of_the_same_product(shop, channel):
    BundleComponent.objects.filter(bundle=shop.bundle, component=shop.A).update(quantity=2)
    ledger.record_sale(channel, "O-3", PLACED, [shop.line(shop.bundle, 3)])
    assert counts(shop.A, shop.B) == [94, 97]


def test_bundle_has_no_stock_of_its_own(shop, channel):
    ledger.record_sale(channel, "O-4", PLACED, [shop.line(shop.bundle, 1)])
    assert not StockMovement.objects.filter(item=shop.bundle).exists()
    # but the sale is reportable as part of the Bundle (FR-16)
    assert StockMovement.objects.filter(item=shop.A, sold_in_bundle=shop.bundle).count() == 1


def test_q_cor_01_same_order_replayed_three_times(shop, channel):
    lines = [shop.line(shop.A, 5)]
    outcomes = [ledger.record_sale(channel, "O-5", PLACED, lines).outcome for _ in range(3)]
    assert outcomes == [ledger.RECORDED, ledger.ALREADY_RECORDED, ledger.ALREADY_RECORDED]
    assert current_count(shop.A) == 95
    assert StockMovement.objects.filter(channel_order__external_order_id="O-5", item=shop.A).count() == 1


def test_same_order_id_with_different_contents_changes_nothing(shop, channel):
    ledger.record_sale(channel, "O-6", PLACED, [shop.line(shop.D, 1)])
    result = ledger.record_sale(channel, "O-6", PLACED, [shop.line(shop.D, 2)])
    assert result.outcome == ledger.PAYLOAD_MISMATCH
    assert current_count(shop.D) == 99
    assert ChannelOrder.objects.get(external_order_id="O-6").status == ChannelOrder.PAYLOAD_MISMATCH


def test_unlinked_item_waits_for_review_without_changing_stock(shop, channel):
    unknown = ledger.SaleLine(external_item_id="f-MUG", quantity=3, sku="MUG")
    result = ledger.record_sale(channel, "O-7", PLACED, [shop.line(shop.A, 1), unknown])
    assert result.outcome == ledger.NEEDS_REVIEW
    assert current_count(shop.A) == 100


def test_linking_the_item_counts_the_waiting_order(shop, channel, company):
    from channels.services import link_item

    mug = Item.objects.create(company=company, name="Mug", sku="MUG")
    ledger.set_opening_balance(mug, 10)
    unknown = ledger.SaleLine(external_item_id="f-MUG-x", quantity=3, sku="")
    ledger.record_sale(channel, "O-8", PLACED, [shop.line(shop.A, 1), unknown])
    order = ChannelOrder.objects.get(external_order_id="O-8")
    results = link_item(order, "f-MUG-x", mug)
    assert [r.outcome for r in results] == [ledger.RECORDED]
    assert counts(shop.A, mug) == [99, 7]


def test_empty_bundle_waits_for_review(company, channel, shop):
    empty = Item.objects.create(company=company, kind=Item.BUNDLE, name="Empty", sku="EMPTY")
    line = ledger.SaleLine(external_item_id="f-EMPTY", quantity=1, product_id=empty.id)
    assert ledger.record_sale(channel, "O-9", PLACED, [line]).outcome == ledger.NEEDS_REVIEW
    assert current_count(shop.box) == 100


def test_cancellation_returns_stock_exactly_once(shop, channel):
    ledger.record_sale(channel, "O-10", PLACED, [shop.line(shop.bundle, 1)])
    assert ledger.cancel_sale(channel, "O-10").outcome == ledger.CANCELLED
    assert ledger.cancel_sale(channel, "O-10").outcome == ledger.ALREADY_CANCELLED
    assert counts(shop.A, shop.box, shop.baggy) == [100, 100, 100]
    # a late replay of the accepted order does not count it again
    assert ledger.record_sale(channel, "O-10", PLACED, [shop.line(shop.bundle, 1)]).outcome == ledger.ALREADY_RECORDED
    assert current_count(shop.A) == 100


def test_counts_can_go_below_zero(company, channel):
    shop = Shop(company, channel, start=2)
    ledger.record_sale(channel, "O-11", PLACED, [shop.line(shop.A, 5)])
    assert current_count(shop.A) == -3


def test_out_of_stock_reminder_once(company, channel):
    shop = Shop(company, channel, start=3)
    ledger.record_sale(channel, "O-12", PLACED, [shop.line(shop.A, 3)])
    ledger.record_sale(channel, "O-12", PLACED, [shop.line(shop.A, 3)])  # replay
    ledger.record_sale(channel, "O-13", PLACED, [shop.line(shop.A, 1)])  # already at zero
    assert Reminder.objects.filter(kind=Reminder.OUT_OF_STOCK, subject__contains="A").count() == 1


def test_q_cor_02_restock_and_sale_both_count(shop, channel):
    ledger.record_restock(shop.A, 20)
    ledger.record_sale(channel, "O-14", PLACED, [shop.line(shop.A, 7)])
    assert current_count(shop.A) == 100 + 20 - 7


def test_one_opening_balance_per_item(shop):
    with pytest.raises(ledger.LedgerError):
        ledger.set_opening_balance(shop.A, 5)


def test_product_from_another_company_is_refused(shop, channel, db):
    from accounts.models import Company

    other = Company.objects.create(name="Other")
    stranger = Item.objects.create(company=other, name="X", sku="X")
    line = ledger.SaleLine(external_item_id="f-X", quantity=1, product_id=stranger.id)
    with pytest.raises(ledger.LedgerError):
        ledger.record_sale(channel, "O-15", PLACED, [line])
    assert not ChannelOrder.objects.filter(external_order_id="O-15").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="Real parallel writes need PostgreSQL.")
def test_parallel_duplicates_count_once_on_postgres(company, channel):
    """Q-COR-01 with truly simultaneous calls. Runs only when DATABASE_URL points at PostgreSQL."""
    shop = Shop(company, channel)
    outcomes = []

    def call():
        outcomes.append(ledger.record_sale(channel, "O-P", PLACED, [shop.line(shop.A, 1)]).outcome)
        connection.close()

    threads = [threading.Thread(target=call) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(outcomes) == sorted([ledger.RECORDED, ledger.ALREADY_RECORDED])
    assert current_count(shop.A) == 99
