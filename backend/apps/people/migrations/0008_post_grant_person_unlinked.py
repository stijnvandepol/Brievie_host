"""The end reason `person_unlinked` (security review of PR #124, I1). Choices only."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0007_postgrant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="postgrant",
            name="end_reason",
            field=models.CharField(
                blank=True,
                choices=[
                    ("person", "Gestopt door de persoon"),
                    ("grantee", "Gestopt door wie toegang had"),
                    ("admin", "Gestopt door een beheerder"),
                    ("expired", "Einddatum voorbij"),
                    ("member_removed", "Lid verwijderd"),
                    ("person_deleted", "Persoon verwijderd"),
                    ("person_activated", "Persoon kreeg een eigen account"),
                    ("person_unlinked", "Persoon ontkoppeld"),
                ],
                default="",
                max_length=30,
            ),
        ),
    ]
