"""The consent history keeps the notice version and the privacy preset agreed to (AI privacy,
PR B2): agreeing to `full` under a newer notice is a consent row of its own (`notice_agreed`),
not only an audit row. Rows from before get 0 and "". Database defaults for raw INSERTs."""

from typing import Final

from django.db import migrations, models

SET_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aiconsentevent ALTER COLUMN notice_version SET DEFAULT 0, "
    "ALTER COLUMN preset SET DEFAULT ''"
)
DROP_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aiconsentevent ALTER COLUMN notice_version DROP DEFAULT, "
    "ALTER COLUMN preset DROP DEFAULT"
)


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0008_aisettings_privacy"),
    ]

    operations = [
        migrations.AddField(
            model_name="aiconsentevent",
            name="notice_version",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="aiconsentevent",
            name="preset",
            field=models.CharField(blank=True, default="", max_length=10),
        ),
        migrations.AlterField(
            model_name="aiconsentevent",
            name="event",
            field=models.CharField(
                choices=[
                    ("granted", "Granted"),
                    ("changed", "Changed"),
                    ("switched_off", "Switched Off"),
                    ("notice_agreed", "Notice Agreed"),
                ],
                max_length=20,
            ),
        ),
        migrations.RunSQL(sql=SET_DEFAULTS, reverse_sql=DROP_DEFAULTS),
    ]
