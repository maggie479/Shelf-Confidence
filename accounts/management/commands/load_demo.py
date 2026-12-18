"""Creates a demo Company so you can try Shelf Confidence.

    python manage.py load_demo

Sign in as  owner  (Owner)  or  employee  (Employee). The password comes from
the DEMO_PASSWORD setting; if it isn't set, a random one is made and printed
once. No password is written in the code.
Then start the worker (python manage.py run_worker) to bring in the sample Faire orders.
"""
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Company, Membership
from catalog.models import BundleComponent, Item, SupplyConsumptionRule
from channels.models import SalesChannel
from channels.services import import_catalog
from ledger.services import set_opening_balance
from planning.models import LowStockSchedule

import os
import secrets


def demo_password():
    """The demo password: from the DEMO_PASSWORD setting, or a random one."""
    return os.environ.get("DEMO_PASSWORD") or secrets.token_urlsafe(9)


class Command(BaseCommand):
    help = "Create a demo Company with sample Products, Supplies and a sample Faire connection."

    @transaction.atomic
    def handle(self, *args, **options):
        if User.objects.filter(username="owner").exists():
            raise CommandError("The demo already exists. Sign in as owner or employee.")

        password = demo_password()
        company = Company.objects.create(name="Demo Candle Co.")
        owner = User.objects.create_user("owner", "owner@example.com", password, first_name="Demo Owner")
        employee = User.objects.create_user("employee", "employee@example.com", password, first_name="Demo Employee")
        Membership.objects.create(user=owner, company=company, role=Membership.OWNER)
        Membership.objects.create(user=employee, company=company, role=Membership.EMPLOYEE)

        # The Bundle exists first, so the Faire import matches it by SKU.
        gift = Item.objects.create(company=company, kind=Item.BUNDLE, name="Candle Gift Set (3)", sku="GIFT-3")
        channel = SalesChannel.objects.create(company=company, mode=SalesChannel.SAMPLE)
        summary = import_catalog(channel, user=owner)
        for sku in ("CND-LAV", "CND-CED", "CND-CIT"):
            BundleComponent.objects.create(bundle=gift, component=Item.objects.get(company=company, sku=sku), quantity=1)
        for sku, limit in (("CND-LAV", 100), ("CND-CED", 50), ("CND-CIT", 50), ("MATCH-01", 40)):
            Item.objects.filter(company=company, sku=sku).update(low_stock_limit=limit)

        supplies = {}
        for name, sku, start, limit in (("Shipping box", "SUP-BOX", 40, 10), ("Shipping label", "SUP-LABEL", 2, 10),
                                        ("Baggy", "SUP-BAGGY", 30, 15)):
            supplies[sku] = Item.objects.create(company=company, kind=Item.SUPPLY, name=name, sku=sku, low_stock_limit=limit)
            set_opening_balance(supplies[sku], start, user=owner)
        SupplyConsumptionRule.objects.create(company=company, supply=supplies["SUP-BOX"], basis="PER_ORDER", quantity=1)
        SupplyConsumptionRule.objects.create(company=company, supply=supplies["SUP-LABEL"], basis="PER_ORDER", quantity=1)
        SupplyConsumptionRule.objects.create(company=company, supply=supplies["SUP-BAGGY"], basis="PER_ITEM",
                                             quantity=1, units_per_supply=20)
        LowStockSchedule.objects.create(company=company, every_days=7)
        call_command("add_demo_history", stdout=self.stdout)

        self.stdout.write(self.style.SUCCESS("Demo ready. " + summary))
        if os.environ.get("DEMO_PASSWORD"):
            self.stdout.write("Sign in as  owner  or  employee  with the DEMO_PASSWORD you set.")
        else:
            self.stdout.write(f"Sign in as  owner  or  employee  with this password (shown once): {password}")
        self.stdout.write("Then run  python manage.py run_worker  to bring in the sample Faire orders.")
