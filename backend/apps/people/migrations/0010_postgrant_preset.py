"""The vervanger (plan Task 14, B5): `PostGrant.preset`, "" or `substitute`, which caps the
end at 90 days. Additive with a database default '' as well, so a raw INSERT that leaves it
out keeps working; the table's RLS is unchanged."""

from django.db import migrations, models

SET_DEFAULT = "ALTER TABLE people_postgrant ALTER COLUMN preset SET DEFAULT ''"
DROP_DEFAULT = "ALTER TABLE people_postgrant ALTER COLUMN preset DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0009_postgrant_last_opened_through_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="postgrant",
            name="preset",
            field=models.CharField(
                blank=True,
                choices=[("substitute", "Vervanger")],
                default="",
                max_length=20,
            ),
        ),
        migrations.RunSQL(SET_DEFAULT, DROP_DEFAULT),
    ]
