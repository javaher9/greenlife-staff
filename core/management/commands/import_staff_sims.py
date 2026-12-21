import json
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import TelephoneLine, TelephoneLineChange


class Command(BaseCommand):
    help = "Preview private SIM inventory. Use --apply to insert new valid rows."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--owner", required=True, choices=["well", "green"])
        parser.add_argument("--apply", action="store_true")

    @transaction.atomic
    def handle(self, path, owner, apply, **options):
        with open(path, encoding="utf-8-sig") as source:
            rows = json.load(source)
        seen = set()
        count = 0
        for index, row in enumerate(rows, 1):
            number = row["number"]
            if not re.fullmatch(r"09[0-9]{9}", number):
                self.stderr.write(f"Skipped invalid SIM row {index}")
                continue
            if number in seen:
                raise CommandError(f"Duplicate row {index}")
            seen.add(number)
            if TelephoneLine.objects.filter(number__in=[number, "+98" + number[1:], "98" + number[1:]]).exists():
                self.stderr.write(f"Skipped existing row {index}")
                continue
            line = TelephoneLine(number=number, kind="sim", owner=owner,
                                 carrier=row["carrier"], center=row["center"],
                                 custodian=row["custodian"],
                                 custodian_center=row["center"] if row["custodian"] else "")
            line.full_clean()
            if apply:
                line.save(force_insert=True)
                if line.custodian:
                    TelephoneLineChange.objects.create(
                        line=line, actor_label="inventory-import", previous={},
                        current={k: getattr(line, k) for k in (
                            "custodian", "custodian_center", "handover_receipt",
                            "sim_returned", "accounts_returned")})
            count += 1
        self.stdout.write(("Inserted: " if apply else "Ready: ") + str(count))
