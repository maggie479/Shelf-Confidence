"""Reminders, plus the job table the web screens and the worker share.

Reminder rows are written in the SAME database step as the stock change that
caused them (an "outbox"). The worker sends them afterwards, so an email
problem can never undo or block a stock update.
"""
from django.db import models

from accounts.models import Company


class Reminder(models.Model):
    LIST_READY = "LIST_READY"
    OUT_OF_STOCK = "OUT_OF_STOCK"
    KIND_CHOICES = [(LIST_READY, "Low-Stock List ready"), (OUT_OF_STOCK, "Item out of stock")]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="reminders")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.subject


class Job(models.Model):
    """A to-do left by the web screens for the background worker."""

    IMPORT_FAIRE_CATALOG = "IMPORT_FAIRE_CATALOG"
    SYNC_FAIRE = "SYNC_FAIRE"
    KIND_CHOICES = [
        (IMPORT_FAIRE_CATALOG, "Import Products and stock from Faire"),
        (SYNC_FAIRE, "Check Faire for new orders now"),
    ]
    PENDING, RUNNING, DONE, FAILED = "PENDING", "RUNNING", "DONE", "FAILED"
    STATUS_CHOICES = [(s, s.title()) for s in (PENDING, RUNNING, DONE, FAILED)]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="jobs")
    kind = models.CharField(max_length=40, choices=KIND_CHOICES)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    attempts = models.PositiveIntegerField(default=0)
    result = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} ({self.status})"
