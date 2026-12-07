from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from core.clinic_followup_reminders import run_reminders


class Command(BaseCommand):
    help = "Preview counts for internal 14-day clinic reminders; never sends SMS."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write internal alerts if separately enabled.")
        parser.add_argument("--limit", type=int, default=100, choices=range(1, 251))

    def handle(self, *args, **options):
        apply = options["apply"]
        try:
            counts = run_reminders(apply=apply, limit=options["limit"])
        except PermissionDenied as exc:
            raise CommandError(str(exc)) from exc
        if apply:
            self.stdout.write(f'Internal reminders recorded: due={counts["due"]}, overdue={counts["overdue"]}')
            return
        self.stdout.write("Dry run; nothing written")
        eligible, capped = counts["eligible"], counts["capped"]
        self.stdout.write(f'Eligible pending: due={eligible["due"]}, overdue={eligible["overdue"]}')
        self.stdout.write(f'Batch preview (limit={options["limit"]}): due={capped["due"]}, overdue={capped["overdue"]}')
