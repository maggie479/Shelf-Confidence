"""The background worker ("back office").

Run it in its own Terminal window:  python manage.py run_worker
It keeps going until you press Control-C. Each round it:
  1. runs jobs left by the screens (e.g. the Faire import),
  2. checks Faire for new or changed orders (every FAIRE_POLL_SECONDS),
  3. makes Low-Stock Lists that are due,
  4. sends Reminder emails.
"""
import time
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from channels.services import active_channels, sync_channel
from notifications.services import claim_next_job, run_job, send_pending_reminders
from planning.services import run_due_schedules


class Command(BaseCommand):
    help = "Run the Shelf Confidence background worker."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Do one round, then stop.")
        parser.add_argument("--sleep", type=int, default=5, help="Seconds to wait between rounds.")

    def handle(self, *args, once=False, sleep=5, **options):
        self.stdout.write(self.style.SUCCESS("Shelf Confidence worker started. Press Control-C to stop."))
        try:
            while True:
                self.round(force_sync=once)
                if once:
                    break
                time.sleep(sleep)
        except KeyboardInterrupt:
            self.stdout.write("Worker stopped.")

    def round(self, force_sync=False):
        while (job := claim_next_job()) is not None:
            job = run_job(job)
            self.stdout.write(f"Job: {job.get_kind_display()} -> {job.status}. {job.result}")

        due_before = timezone.now() - timedelta(seconds=settings.FAIRE_POLL_SECONDS)
        for channel in active_channels():
            if force_sync or channel.last_attempt_at is None or channel.last_attempt_at <= due_before:
                outcome = sync_channel(channel)
                if outcome["ok"]:
                    for order_id, result in outcome["results"]:
                        self.stdout.write(f"{channel.company}: Faire order {order_id} -> {result}")
                else:
                    self.stdout.write(self.style.WARNING(f"{channel.company}: Faire sync failed, will retry. {outcome['error']}"))

        if (made := run_due_schedules()):
            self.stdout.write(f"Made {made} Low-Stock List(s).")
        if (sent := send_pending_reminders()):
            self.stdout.write(f"Sent {sent} Reminder email(s).")
