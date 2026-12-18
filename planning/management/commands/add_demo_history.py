"""Adds 10 weeks of SAMPLE past sales to the demo company, so the Forecast has
something to show. It's the same data the "Upload past sales" screen saves.

    python manage.py add_demo_history

Safe to run more than once: it does nothing if the sample history is already there.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import Company
from catalog.models import Item
from planning.models import HistoricalSale

SOURCE = "sample-demo-history.csv"
# Units sold per day in the sample (made up for the demo).
DAILY = {"CND-LAV": 6, "CND-CED": 3, "CND-CIT": 1, "MATCH-01": 2}
DAYS = 70


class Command(BaseCommand):
    help = "Add 10 weeks of sample past sales to the demo company (for the Forecast)."

    def handle(self, *args, **options):
        company = Company.objects.filter(name="Demo Candle Co.").first()
        if company is None:
            self.stdout.write("No demo company yet. Run  python manage.py load_demo  first.")
            return
        if HistoricalSale.objects.filter(company=company, source_file=SOURCE).exists():
            self.stdout.write("Sample history is already there.")
            return
        today = timezone.localdate()
        rows = []
        for sku, per_day in DAILY.items():
            item = Item.objects.filter(company=company, sku=sku).first()
            if item is None:
                continue
            for back in range(1, DAYS + 1):
                # A small weekly rhythm so it looks like real sales: busier Fridays and Saturdays.
                day = today - timedelta(days=back)
                qty = per_day + (per_day // 2 if day.weekday() in (4, 5) else 0)
                rows.append(HistoricalSale(company=company, sold_on=day, sku=sku, quantity=qty, item=item,
                                           source_file=SOURCE))
        HistoricalSale.objects.bulk_create(rows)
        self.stdout.write(self.style.SUCCESS(f"Added {len(rows)} sample past sales (10 weeks) for the Forecast."))
