"""Planning: Low-Stock Lists and uploaded sales history."""
from datetime import timedelta

from django.db import models
from django.utils import timezone

from accounts.models import Company
from catalog.models import Item


class LowStockSchedule(models.Model):
    """The Owner's chosen time frame for Low-Stock Lists (FR-17)."""

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="low_stock_schedule")
    every_days = models.PositiveIntegerField(default=7, help_text="Make a new list every this many days.")
    next_run_at = models.DateTimeField(default=timezone.now)
    is_active = models.BooleanField(default=True)

    def advance(self):
        self.next_run_at = timezone.now() + timedelta(days=max(self.every_days, 1))


class LowStockList(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="low_stock_lists")
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-generated_at"]


class LowStockListEntry(models.Model):
    """A snapshot: what was low when the list was made. Never changed later."""

    low_stock_list = models.ForeignKey(LowStockList, on_delete=models.CASCADE, related_name="entries")
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    count_at_generation = models.IntegerField()
    limit_at_generation = models.PositiveIntegerField()


class HistoricalSale(models.Model):
    """Past sales a Company uploads when starting (FR-25).

    Kept apart from the Inventory Ledger so it never changes current counts.
    The Manufacturing Forecast (planning/forecast.py) uses it.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="historical_sales")
    sold_on = models.DateField()
    sku = models.CharField(max_length=100)
    quantity = models.IntegerField()
    item = models.ForeignKey(Item, null=True, blank=True, on_delete=models.SET_NULL)
    source_file = models.CharField(max_length=255, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sold_on"]
