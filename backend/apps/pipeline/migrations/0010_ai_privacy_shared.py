"""Label names become a choice of the privacy setting, and the consent history says what a choice
lets through (0.10.1). Every workspace keeps sending the label names, as its notice said; rows
of the history from before get an empty list. Database defaults for raw INSERTs."""

from typing import Final

from django.db import migrations, models

SET_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN privacy_label_names SET DEFAULT true; "
    "ALTER TABLE pipeline_aiconsentevent ALTER COLUMN shared SET DEFAULT '[]'::jsonb"
)
DROP_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN privacy_label_names DROP DEFAULT; "
    "ALTER TABLE pipeline_aiconsentevent ALTER COLUMN shared DROP DEFAULT"
)


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0009_aiconsentevent_notice"),
    ]

    operations = [
        migrations.AddField(
            model_name="aisettings",
            name="privacy_label_names",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="aiconsentevent",
            name="shared",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunSQL(sql=SET_DEFAULTS, reverse_sql=DROP_DEFAULTS),
    ]
