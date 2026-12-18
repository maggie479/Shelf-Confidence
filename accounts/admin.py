"""Django's built-in admin pages (for you, the builder, at /admin/).

Create an admin login with:  python manage.py createsuperuser
"""
from django.contrib import admin

from catalog.models import BundleComponent, Item, SupplyConsumptionRule
from channels.models import ChannelItemLink, ChannelOrder, SalesChannel
from ledger.models import StockMovement
from notifications.models import Job, Reminder
from planning.models import HistoricalSale, LowStockList, LowStockSchedule

from .models import Company, Membership

for model in (Company, Membership, Item, BundleComponent, SupplyConsumptionRule, SalesChannel, ChannelItemLink,
              ChannelOrder, Reminder, Job, LowStockSchedule, LowStockList, HistoricalSale):
    admin.site.register(model)


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    """Read-only: stock history is never edited by hand."""

    list_display = ("occurred_at", "company", "item", "type", "quantity")
    list_filter = ("type", "company")

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
