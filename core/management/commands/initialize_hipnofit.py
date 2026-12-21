import csv
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.call_center_identity import call_center_display_name
from core.private_event_models import PrivateCallCenterEvent, PrivateCallCenterGuest


class Command(BaseCommand):
    help = "Privately initialize the Hipnofit event from a UTF-8 contact-only CSV; no SMS or lead changes."

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--banafsheh", required=True)
        parser.add_argument("--gandom", required=True)
        parser.add_argument("--apply", action="store_true")

    def handle(self, **opts):
        members = []
        for option, formal_label in (("banafsheh", "بنفشه"), ("gandom", "گندم")):
            user = get_user_model().objects.filter(username=opts[option], is_active=True, profile__is_active=True, profile__role="call_center").first()
            if not user or call_center_display_name(user) != formal_label:
                raise CommandError("Each exact username must match its verified active call-center flower.")
            members.append(user)
        if members[0] == members[1]:
            raise CommandError("Two distinct exact staff accounts are required.")
        rows = []
        try:
            with opts["file"].open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    if len(rows) >= 500:
                        raise CommandError("Roster exceeds the 500-row limit.")
                    key, name = row.get("id", "").strip(), row.get("name", "").strip()
                    phone, referrer = row.get("phone", "").strip(), row.get("introducer", "").strip()
                    if not re.fullmatch("[a-zA-Z0-9_-]{1,50}", key) or not name or len(name) > 150 or len(referrer) > 80:
                        raise CommandError("A roster key, name, or introducer is invalid.")
                    if phone and not re.fullmatch("09[0-9]{9}", phone):
                        raise CommandError("Only checked 11-digit mobile numbers or blank are accepted.")
                    rows.append((key, name, phone, referrer))
        except (OSError, ValueError, csv.Error) as exc:
            raise CommandError("The private roster could not be read.") from exc
        if not rows or len(rows) != len({row[0] for row in rows}):
            raise CommandError("The private roster is empty or has repeated row keys.")
        if not opts["apply"]:
            self.stdout.write(f"Validated {len(rows)} guest rows and 2 distinct accounts. No writes performed.")
            return
        with transaction.atomic():
            if PrivateCallCenterEvent.objects.filter(slug="hipnofit-mfa-1405").exists():
                raise CommandError("The event already exists; not modifying guests or access.")
            event = PrivateCallCenterEvent.objects.create(slug="hipnofit-mfa-1405", title="همایش وزارت امور خارجه")
            event.editors.set(members)
            PrivateCallCenterGuest.objects.bulk_create([
                PrivateCallCenterGuest(event=event, roster_key=key, position=i, name=name, phone=phone, introducer=ref)
                for i, (key, name, phone, ref) in enumerate(rows, 1)
            ])
        self.stdout.write(self.style.SUCCESS(f"Initialized {len(rows)} guest rows with exactly 2 editors. No SMS sent."))
