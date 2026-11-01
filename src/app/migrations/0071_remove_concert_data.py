"""Delete concert data: tracking moved to Tunelore."""

from django.db import migrations
from django.db.models import Q

CONCERT_SECTIONS = {"upcoming_concerts", "concerts"}
# Celery tasks removed with concert tracking; schedules may be stored in the DB
CONCERT_TASKS = [
    "Import from setlist.fm",
    "Sync concert setlists",
    "Refresh Eventim concerts",
    "Find concert posters",
]


def remove_concert_data(apps, schema_editor):  # noqa: ARG001
    """Delete concert items and strip concert settings from users."""
    item = apps.get_model("app", "Item")
    concert = apps.get_model("app", "Concert")
    concert_event = apps.get_model("app", "ConcertEvent")
    user = apps.get_model("users", "User")

    # Also rows of another type with a concert source: 0072 drops those sources
    concert_items = item.objects.filter(
        Q(media_type="concert") | Q(source__in=["eventim", "setlistfm"]),
    )
    # Explicit deletes, so no row is left behind if a cascade is missed
    concert_event.objects.filter(item__in=concert_items).delete()
    concert.objects.filter(item__in=concert_items).delete()
    concert_items.delete()

    apps.get_model("django_celery_beat", "PeriodicTask").objects.filter(
        task__in=CONCERT_TASKS,
    ).delete()

    for row in user.objects.exclude(home_section_order=[]):
        order = row.home_section_order or []
        kept = [key for key in order if key not in CONCERT_SECTIONS]
        if kept != order:
            row.home_section_order = kept
            row.save(update_fields=["home_section_order"])

    # The last search type may no longer be "concert" (checked by a constraint)
    user.objects.filter(last_search_type="concert").update(last_search_type="tv")


class Migration(migrations.Migration):
    """Delete concert rows before the schema migrations drop their tables."""

    dependencies = [
        ("app", "0070_setlistfm_headliners"),
        ("users", "0064_disable_setlistfm_imports"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(remove_concert_data, migrations.RunPython.noop),
    ]
