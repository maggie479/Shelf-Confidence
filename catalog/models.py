"""Catalog: what a Company sells and what it ships with.

- A Product is a sellable item with a SKU.
- A Bundle is a Product made of other Products; it has no stock of its own.
- A Supply is something used to fulfil orders (box, label, baggy).
- A Supply Consumption Rule says how much of a Supply an order uses.

The Catalog only DESCRIBES items. It never changes counts; only the
Inventory Ledger does that (see ledger/services.py).
"""
import math

from django.core.validators import MinValueValidator
from django.db import models

from accounts.models import Company


class Item(models.Model):
    PRODUCT = "PRODUCT"
    BUNDLE = "BUNDLE"
    SUPPLY = "SUPPLY"
    KIND_CHOICES = [(PRODUCT, "Product"), (BUNDLE, "Bundle"), (SUPPLY, "Supply")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="items")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=PRODUCT)
    name = models.CharField(max_length=200)
    sku = models.CharField("SKU", max_length=100)
    # "Running low" = below this number (decision: a limit per item).
    low_stock_limit = models.PositiveIntegerField(default=0)
    # Used by the Manufacturing Forecast (default 7 days).
    lead_time_days = models.PositiveIntegerField(default=7)
    # Deleting archives: hidden, but its history is kept (decision).
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "sku"], name="unique_sku_per_company"),
        ]

    def __str__(self):
        return f"{self.name} ({self.sku})"

    @property
    def has_stock(self):
        """Bundles have no stock of their own; their components do."""
        return self.kind != self.BUNDLE


class BundleComponent(models.Model):
    """One line of a Bundle: 'contains N of Product X'. N can be more than 1."""

    bundle = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="components")
    component = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="used_in_bundles")
    quantity = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bundle", "component"], name="unique_component_per_bundle"),
        ]

    def __str__(self):
        return f"{self.bundle.name}: {self.quantity} × {self.component.name}"


class SupplyConsumptionRule(models.Model):
    """How much of a Supply each order uses.

    PER_ORDER: `quantity` of the Supply for every order (e.g. 1 box, 1 label).
    PER_ITEM:  for each Product in the order (Bundles opened up into their
               items, every item counting), use `quantity` Supplies for every
               `units_per_supply` units, rounded up, each Product bagged
               separately. Example: 1 baggy holds 20 units ->
               60 of A + 15 of B = 3 + 1 = 4 baggies.
    """

    PER_ORDER = "PER_ORDER"
    PER_ITEM = "PER_ITEM"
    BASIS_CHOICES = [(PER_ORDER, "Per order"), (PER_ITEM, "Per item")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="supply_rules")
    supply = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="rules")
    basis = models.CharField(max_length=10, choices=BASIS_CHOICES)
    quantity = models.PositiveIntegerField(default=1)
    units_per_supply = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1)], help_text="Per item only: how many units fit in one of this Supply (1 = one per unit)."
    )

    def __str__(self):
        if self.basis == self.PER_ORDER:
            return f"{self.quantity} {self.supply.name} per order"
        if self.units_per_supply == 1:
            return f"{self.quantity} {self.supply.name} per item"
        return f"{self.quantity} {self.supply.name} per {self.units_per_supply} units of each Product"

    def amount_for(self, units_by_product):
        """How many Supplies this rule uses for one order.

        units_by_product: {product_id: units}, after Bundles are opened up.
        """
        if self.basis == self.PER_ORDER:
            return self.quantity
        # Bad input is refused instead of quietly guessed (found by my unit test plan).
        if self.units_per_supply < 1:
            raise ValueError("units per supply must be at least 1")
        if any(units < 1 for units in units_by_product.values()):
            raise ValueError("units must be at least 1")
        size = self.units_per_supply
        return sum(math.ceil(units / size) * self.quantity for units in units_by_product.values())
