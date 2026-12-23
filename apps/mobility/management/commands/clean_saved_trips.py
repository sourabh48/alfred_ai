import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

from alfred_private_storage import private_directory
from apps.mobility.services.travel.google_keep import older_trips


def back_up() -> Path:
    """A checked copy of the whole database, private to this Windows user, before any saved trip changes."""
    if connection.vendor != "sqlite":
        raise CommandError("Only ALFRED's own SQLite database can be backed up here; nothing was changed.")
    folder = Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "trip-clean-up-backup"
    private_directory(folder)
    copy = folder / f"db-{timezone.now():%Y%m%dT%H%M%S%fZ}.sqlite3"
    give_up = monotonic() + 300

    def progress(status, remaining, total):  # sqlite3 waits for a busy database without end
        if monotonic() > give_up:
            raise CommandError("ALFRED was too busy to copy the database; nothing was changed. Try again later.")

    connection.ensure_connection()
    with closing(sqlite3.connect(copy)) as target:
        connection.connection.backup(target, pages=2048, progress=progress, sleep=0.05)
        if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise CommandError("The database copy did not pass its check; nothing was changed.")
    return copy


class Command(BaseCommand):
    help = "Count saved trips that still hold Google content; --apply backs up the database and cleans them once."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        copy = back_up() if options["apply"] else None
        counts = older_trips(apply=options["apply"])
        self.stdout.write(json.dumps({**counts, "cleaned": options["apply"], "backup": str(copy) if copy else ""}, sort_keys=True))
