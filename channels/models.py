"""Channel Integration: everything about Faire.

Only this module talks to Faire (DC-01). It turns Faire orders into calls to
the Inventory Ledger; it never changes stock itself.
"""
from django.db import models

from accounts.models import Company
from catalog.models import Item


class SalesChannel(models.Model):
    FAIRE = "FAIRE"
    PAYPAL = "PAYPAL"  # invoices the store sends through PayPal, uploaded as a CSV
    KIND_CHOICES = [(FAIRE, "Faire"), (PAYPAL, "PayPal invoices")]
    SAMPLE = "SAMPLE"
    LIVE = "LIVE"
    MODE_CHOICES = [(SAMPLE, "Sample data (for trying the app)"), (LIVE, "Live Faire account")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="channels")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=FAIRE)
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default=SAMPLE)
    # The token a Company grants when it connects Faire. TODO before going live:
    # encrypt this at rest (proposed in the design).
    oauth_access_token = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    # Bookmark: Faire orders changed after this point have not been read yet.
    sync_cursor = models.CharField(max_length=100, blank=True)
    last_successful_sync_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    def __str__(self):
        return f"{self.get_kind_display()} ({self.get_mode_display()}) for {self.company}"


class ChannelItemLink(models.Model):
    """'This Faire item is that Product.' One Faire item -> exactly one Product."""

    channel = models.ForeignKey(SalesChannel, on_delete=models.CASCADE, related_name="links")
    external_item_id = models.CharField(max_length=200)
    product = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="channel_links")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["channel", "external_item_id"], name="one_link_per_faire_item"),
        ]

    def __str__(self):
        return f"{self.external_item_id} -> {self.product}"


class ChannelOrder(models.Model):
    """A Faire order as Shelf Confidence saw it. Kept forever.

    (company, channel, external_order_id) is unique: this is the idempotency
    key that stops one Faire order from being counted twice (Q-COR-01).
    """

    NEEDS_REVIEW = "NEEDS_REVIEW"
    RECORDED = "RECORDED"
    CANCELLED = "CANCELLED"
    IGNORED = "IGNORED"
    PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
    STATUS_CHOICES = [
        (NEEDS_REVIEW, "Needs review: an item isn't linked"),
        (RECORDED, "Counted"),
        (CANCELLED, "Cancelled: stock returned"),
        (IGNORED, "Ignored by Owner"),
        (PAYLOAD_MISMATCH, "Needs review: Faire changed the order"),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="channel_orders")
    channel = models.ForeignKey(SalesChannel, on_delete=models.CASCADE, related_name="orders")
    external_order_id = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    placed_at = models.DateTimeField()
    fingerprint = models.CharField(max_length=64, help_text="Hash of the order's lines; detects changed orders.")
    note = models.CharField(max_length=300, blank=True)
    # Set once, when the sale's stock changes are saved. Never cleared.
    recorded_at = models.DateTimeField(null=True, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-placed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "channel", "external_order_id"], name="one_record_per_faire_order"
            ),
        ]

    def __str__(self):
        return f"Faire order {self.external_order_id} ({self.get_status_display()})"

    @property
    def needs_review(self):
        return self.status in (self.NEEDS_REVIEW, self.PAYLOAD_MISMATCH)


class ChannelOrderLine(models.Model):
    order = models.ForeignKey(ChannelOrder, on_delete=models.CASCADE, related_name="lines")
    external_item_id = models.CharField(max_length=200)
    sku = models.CharField(max_length=100, blank=True)
    name = models.CharField(max_length=200, blank=True)
    quantity = models.PositiveIntegerField()

    def __str__(self):
        return f"{self.quantity} × {self.name or self.sku or self.external_item_id}"
