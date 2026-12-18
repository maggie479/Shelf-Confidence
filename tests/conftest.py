"""Shared test setup: a small Company like the one in the design examples."""
from datetime import datetime, timezone as tz

import pytest
from django.contrib.auth.models import User

from accounts.models import Company, Membership
from catalog.models import BundleComponent, Item, SupplyConsumptionRule
from channels.models import ChannelItemLink, SalesChannel
from ledger.services import SaleLine, set_opening_balance

import secrets

TEST_PASSWORD = secrets.token_urlsafe(12)  # random each run; these test accounts are deleted after the tests


@pytest.fixture
def company(db):
    return Company.objects.create(name="Test Co")


@pytest.fixture
def owner(company):
    user = User.objects.create_user("own", "own@example.com", TEST_PASSWORD)
    Membership.objects.create(user=user, company=company, role=Membership.OWNER)
    return user


@pytest.fixture
def employee(company):
    user = User.objects.create_user("emp", "emp@example.com", TEST_PASSWORD)
    Membership.objects.create(user=user, company=company, role=Membership.EMPLOYEE)
    return user


@pytest.fixture
def channel(company):
    return SalesChannel.objects.create(company=company, mode=SalesChannel.SAMPLE)


class Shop:
    """Products A, B, C, D; Bundle B3 = A + B + C; Supplies: box, label, baggy."""

    def __init__(self, company, channel, baggy_units=1, start=100, supply_start=100):
        make = lambda kind, name, sku: Item.objects.create(company=company, kind=kind, name=name, sku=sku)
        self.A, self.B, self.C, self.D = (make(Item.PRODUCT, n, n) for n in "ABCD")
        self.bundle = make(Item.BUNDLE, "Bundle of 3", "B3")
        for p in (self.A, self.B, self.C):
            BundleComponent.objects.create(bundle=self.bundle, component=p, quantity=1)
        self.box = make(Item.SUPPLY, "Box", "BOX")
        self.label = make(Item.SUPPLY, "Label", "LABEL")
        self.baggy = make(Item.SUPPLY, "Baggy", "BAGGY")
        for item in (self.A, self.B, self.C, self.D):
            set_opening_balance(item, start)
        for item in (self.box, self.label, self.baggy):
            set_opening_balance(item, supply_start)
        SupplyConsumptionRule.objects.create(company=company, supply=self.box, basis="PER_ORDER", quantity=1)
        SupplyConsumptionRule.objects.create(company=company, supply=self.label, basis="PER_ORDER", quantity=1)
        SupplyConsumptionRule.objects.create(company=company, supply=self.baggy, basis="PER_ITEM", quantity=1,
                                             units_per_supply=baggy_units)
        for item in (self.A, self.B, self.C, self.D, self.bundle):
            ChannelItemLink.objects.create(channel=channel, external_item_id=f"f-{item.sku}", product=item)

    def line(self, item, qty):
        return SaleLine(external_item_id=f"f-{item.sku}", quantity=qty, sku=item.sku, product_id=item.id)


@pytest.fixture
def shop(company, channel):
    return Shop(company, channel)


PLACED = datetime(2026, 10, 20, 16, 0, tzinfo=tz.utc)
