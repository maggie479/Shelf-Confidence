"""Sends Reminder emails and runs jobs left by the web screens."""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import Job, Reminder

log = logging.getLogger(__name__)


def send_pending_reminders(limit=50):
    """Email every unsent Reminder to the Company's Owners (decision #13)."""
    sent = 0
    for reminder in Reminder.objects.filter(sent_at__isnull=True, attempts__lt=5).select_related("company")[:limit]:
        recipients = [u.email for u in reminder.company.owners() if u.email]
        reminder.attempts += 1
        if not recipients:
            reminder.last_error = "No Owner has an email address."
            reminder.save(update_fields=["attempts", "last_error"])
            continue
        try:
            send_mail(reminder.subject, reminder.body, settings.DEFAULT_FROM_EMAIL, recipients)
        except Exception as exc:  # email trouble never touches stock
            reminder.last_error = str(exc)
            reminder.save(update_fields=["attempts", "last_error"])
            continue
        reminder.sent_at = timezone.now()
        reminder.last_error = ""
        reminder.save(update_fields=["attempts", "sent_at", "last_error"])
        sent += 1
    return sent


def claim_next_job():
    """Take the oldest waiting job. On PostgreSQL two workers never take the same one."""
    with transaction.atomic():
        job = Job.objects.select_for_update(skip_locked=True).filter(status=Job.PENDING).order_by("created_at").first()
        if job:
            job.status = Job.RUNNING
            job.attempts += 1
            job.save(update_fields=["status", "attempts"])
        return job


def run_job(job):
    from channels.models import SalesChannel
    from channels.services import import_catalog, sync_channel

    try:
        channel = SalesChannel.objects.get(company=job.company, id=job.payload["channel_id"])
        if job.kind == Job.IMPORT_FAIRE_CATALOG:
            job.result = import_catalog(channel)
        elif job.kind == Job.SYNC_FAIRE:
            outcome = sync_channel(channel)
            if not outcome["ok"]:
                raise RuntimeError(outcome["error"])
            job.result = f"Checked Faire: {len(outcome['results'])} new or changed orders."
        job.status = Job.DONE
    except Exception as exc:
        log.exception("Job %s failed", job.id)
        job.status = Job.FAILED
        job.result = str(exc)
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "result", "finished_at"])
    return job
