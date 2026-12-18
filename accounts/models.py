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

    def __str__(self):
        return f"{self.user} ({self.get_role_display()}, {self.company})"

    @property
    def is_owner(self):
        return self.role == self.OWNER
