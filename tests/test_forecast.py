"""Manufacturing Forecast (FR-20): planning/forecast.py and its screen."""
from datetime import datetime, time, timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from catalog.models import Item
from ledger.models import StockMovement
from ledger.services import set_opening_balance
from planning import forecast as fc
from planning.models import HistoricalSale

import secrets

TEST_PASSWORD = secrets.token_urlsafe(12)  # random each run; these test accounts are deleted after the tests

TODAY = timezone.localdate()


def at(days_back):
    return timezone.make_aware(datetime.combine(TODAY - timedelta(days=days_back), time(12)))


def product(company, sku, on_hand, lead=7, kind=Item.PRODUCT):
    item = Item.objects.create(company=company, kind=kind, name=sku, sku=sku, lead_time_days=lead)
    set_opening_balance(item, on_hand)
    return item


def history(company, item, per_day, days=60):
    HistoricalSale.objects.bulk_create(
        HistoricalSale(company=company, item=item, sku=item.sku, sold_on=TODAY - timedelta(days=b), quantity=per_day)
        for b in range(days)
    )


def one(company, item):
    return next(f for f in fc.forecasts_for(company, today=TODAY) if f.item == item)


def test_not_enough_history(company):
    item = product(company, "NEW", 50)
    history(company, item, 2, days=10)
    f = one(company, item)
    assert f.status == fc.NOT_ENOUGH_HISTORY
    assert f.history_days == 9


def test_order_now_math(company):
    item = product(company, "LAV", 10)          # 2 a day -> 5 days left, lead time 7
    history(company, item, 2)
    f = one(company, item)
    assert f.daily == 2
    assert f.runs_out == TODAY + timedelta(days=5)
    assert f.order_by == TODAY - timedelta(days=2)
    assert f.status == fc.ORDER_NOW
    assert f.suggested == 2 * (7 + 30) - 10     # covers lead time + 30 days


def test_order_this_week(company):
    item = product(company, "CED", 20)          # 10 days left -> order by in 3 days
    history(company, item, 2)
    f = one(company, item)
    assert f.order_by == TODAY + timedelta(days=3)
    assert f.status == fc.ORDER_SOON


def test_on_track_suggests_nothing(company):
    item = product(company, "CIT", 200)
    history(company, item, 2)
    f = one(company, item)
    assert f.status == fc.OK
    assert f.suggested == 0


def test_cancelled_faire_sales_do_not_count(company):
    item = product(company, "MAT", 30)
    StockMovement.objects.create(company=company, item=item, type=StockMovement.SALE, quantity=-1, occurred_at=at(60))
    StockMovement.objects.create(company=company, item=item, type=StockMovement.SALE, quantity=-20, occurred_at=at(3))
    StockMovement.objects.create(company=company, item=item, type=StockMovement.CANCELLATION, quantity=20,
                                 occurred_at=at(2))
    assert one(company, item).status == fc.NO_SALES


def test_faire_sales_and_uploaded_history_add_up(company):
    item = product(company, "MIX", 100)
    history(company, item, 1)                   # 56 units in the window
    StockMovement.objects.create(company=company, item=item, type=StockMovement.SALE, quantity=-56,
                                 occurred_at=at(5))
    assert one(company, item).daily == 2


def test_bundles_are_left_out_and_supplies_included(company):
    bundle = Item.objects.create(company=company, kind=Item.BUNDLE, name="Set", sku="SET")
    supply = product(company, "BOX", 40, kind=Item.SUPPLY)
    items = [f.item for f in fc.forecasts_for(company, today=TODAY)]
    assert supply in items and bundle not in items


def test_forecast_page_for_employee(client, employee, company):
    item = product(company, "LAV", 10)
    history(company, item, 2)
    client.force_login(employee)
    response = client.get(reverse("forecast"))
    assert response.status_code == 200
    assert b"Order now" in response.content and b"LAV" in response.content


def test_forecast_page_shows_only_my_company(client, company, db):
    from django.contrib.auth.models import User
    from accounts.models import Company, Membership
    other = Company.objects.create(name="Other Co")
    user = User.objects.create_user("out2", "o2@example.com", TEST_PASSWORD)
    Membership.objects.create(user=user, company=other, role=Membership.OWNER)
    product(company, "SECRET-SKU", 10)
    client.force_login(user)
    assert b"SECRET-SKU" not in client.get(reverse("forecast")).content


def test_dashboard_shows_forecast_card(client, owner, company):
    client.force_login(owner)
    assert b"Open Forecast" in client.get(reverse("dashboard")).content


def test_demo_has_forecast_to_show(db):
    call_command("load_demo")
    call_command("add_demo_history")            # running it twice adds nothing
    assert HistoricalSale.objects.filter(source_file="sample-demo-history.csv").count() == 4 * 70
    from accounts.models import Company
    rows = fc.forecasts_for(Company.objects.get(name="Demo Candle Co."))
    assert any(f.status in (fc.ORDER_NOW, fc.ORDER_SOON, fc.OK) for f in rows)
