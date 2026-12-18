"""Identity & Access: Companies and who belongs to them.

Every piece of data in Shelf Confidence belongs to exactly one Company,
and people only ever see their own Company's data (FR-01).
"""
from django.conf import settings
from django.db import models


class Company(models.Model):
    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name

    def owners(self):
        return [m.user for m in self.memberships.filter(role=Membership.OWNER).select_related("user")]


class Membership(models.Model):
    """Links one person to one Company with a role (one Company per person in V1)."""

    OWNER = "OWNER"
    EMPLOYEE = "EMPLOYEE"
    ROLE_CHOICES = [(OWNER, "Owner"), (EMPLOYEE, "Employee")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membership")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)

    # What an Employee is allowed to do. The Owner switches these on the Team page.
    # Owners can always do everything, so these only matter for Employees.
    can_add_items = models.BooleanField("Can add products", default=True)
    can_edit_items = models.BooleanField("Can edit products", default=True)
    can_restock = models.BooleanField("Can record restocks", default=True)

    PERMISSIONS = ["can_add_items", "can_edit_items", "can_restock"]

    def __str__(self):
        return f"{self.user} ({self.get_role_display()}, {self.company})"

    @property
    def is_owner(self):
        return self.role == self.OWNER

    def allows(self, permission):
        """Owners may do everything; Employees only what the Owner has switched on."""
        if permission not in self.PERMISSIONS:
            raise ValueError(f"unknown permission: {permission}")
        return self.is_owner or getattr(self, permission)

    @property
    def may_add(self):
        return self.allows("can_add_items")

    @property
    def may_edit(self):
        return self.allows("can_edit_items")

    @property
    def may_restock(self):
        return self.allows("can_restock")
