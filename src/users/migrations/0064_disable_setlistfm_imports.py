"""Turn off scheduled setlist.fm imports: concert tracking moved to Tunelore."""

from django.db import migrations

TASK = "Import from setlist.fm"


def disable(apps, schema_editor):
    """Disable every scheduled setlist.fm import."""
    periodic_task = apps.get_model("django_celery_beat", "PeriodicTask")
    periodic_task.objects.filter(task=TASK).update(enabled=False)


def enable(apps, schema_editor):
    """Enable the scheduled setlist.fm imports again."""
    periodic_task = apps.get_model("django_celery_beat", "PeriodicTask")
    periodic_task.objects.filter(task=TASK).update(enabled=True)


class Migration(migrations.Migration):
    """Disable scheduled setlist.fm imports."""

    dependencies = [
        ("users", "0063_home_section_order"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(disable, enable)]
