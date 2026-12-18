"""Inventory Ledger: a permanent record of every stock change (FR-15).

A count is never stored on its own; it is the sum of the item's Stock
Movements. Movements are never edited or deleted. A mistake is fixed by
adding another movement, so the history always explains the count.
"""
from django.conf import settings
from django.db import models
from django.db.models import Sum

from accounts.models import Company
from catalog.models import Item


class StockMovement(models.Model):
    OPENING_BALANCE = "OPENING_BALANCE"
    RESTOCK = "RESTOCK"
    SALE = "SALE"
    CANCELLATION = "CANCELLATION"
    ADJUSTMENT = "ADJUSTMENT"  # damage and refunds: later (FR-21)
    TYPE_CHOICES = [
        (OPENING_BALANCE, "Opening balance"),
        (RESTOCK, "Restock"),
        (SALE, "Sale"),
        (CANCELLATION, "Cancelled sale returned"),
        (ADJUSTMENT, "Adjustment"),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="movements")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="movements")
    type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    quantity = models.IntegerField(help_text="Positive adds stock, negative removes it.")
    occurred_at = models.DateTimeField()
    # For sales: which Faire order caused it, and which Bundle (if any) it was sold in (FR-16).
    channel_order = models.ForeignKey(
        "channels.ChannelOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    sold_in_bundle = models.ForeignKey(
        Item, null=True, blank=True, on_delete=models.PROTECT, related_name="bundle_sale_movements"
    )
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]
        indexes = [models.Index(fields=["company", "item"])]

    def __str__(self):
        return f"{self.get_type_display()} {self.quantity:+d} {self.item.name}"

    def details(self):
        """One line explaining where this change came from."""
        parts = []
        if self.channel_order_id:
            source = "PayPal invoice" if self.channel_order.channel.kind == "PAYPAL" else "Faire order"
            parts.append(f"{source} {self.channel_order.external_order_id}")
        if self.sold_in_bundle_id:
            parts.append(f"in {self.sold_in_bundle.name}")
        if self.recorded_by_id:
            parts.append(f"by {self.recorded_by.first_name or self.recorded_by.username}")
        if self.note:
            parts.append(self.note)
        return " · ".join(parts)


def current_count(item):
    return StockMovement.objects.filter(item=item).aggregate(total=Sum("quantity"))["total"] or 0


def counts_for(company, items=None):
    """{item_id: count} for a Company, computed from the ledger."""
    qs = StockMovement.objects.filter(company=company)
    if items is not None:
        qs = qs.filter(item__in=items)
    return {row["item"]: row["total"] for row in qs.values("item").annotate(total=Sum("quantity"))}
