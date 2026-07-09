"""Convert a Marquee JSON export into Yamtrack's native CSV import format."""

import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from integrations.imports.marquee import CSV_FIELDNAMES, convert_marquee_export


class Command(BaseCommand):
    """Convert a Marquee JSON export into a Yamtrack-importable CSV file."""

    help = "Convert a Marquee JSON export into Yamtrack's native CSV import format."

    def add_arguments(self, parser):
        """Add command arguments."""
        parser.add_argument("json_path", help="Path to the Marquee JSON export file")
        parser.add_argument("output_csv", help="Path to write the Yamtrack CSV file")

    def handle(self, *args, **options):  # noqa: ARG002
        """Run the conversion."""
        json_path = options["json_path"]
        output_csv = options["output_csv"]

        try:
            with Path(json_path).open(encoding="utf-8") as json_file:
                data = json.load(json_file)
        except (OSError, json.JSONDecodeError) as error:
            msg = f"Could not read {json_path}: {error}"
            raise CommandError(msg) from error

        rows, warnings = convert_marquee_export(data)

        with Path(output_csv).open("w", encoding="utf-8", newline="") as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDNAMES)
            writer.writeheader()
            writer.writerows(rows)

        counts = {}
        for row in rows:
            counts[row["media_type"]] = counts.get(row["media_type"], 0) + 1

        self.stdout.write(self.style.SUCCESS(f"Wrote {len(rows)} rows to {output_csv}"))
        for media_type, count in sorted(counts.items()):
            self.stdout.write(f"  {media_type}: {count}")

        if warnings:
            self.stdout.write(self.style.WARNING(f"{len(warnings)} warning(s):"))
            for warning in warnings:
                self.stdout.write(f"  - {warning}")
