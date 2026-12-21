"""The privacy preset of a workspace's AI (AI privacy, PR B2): how much of a letter goes to an
external service, and which categories `masked` and `strict` mask.

Every existing workspace gets `masked` with every category on, also one that sent the whole
text until now: `masked` sends strictly less than the consent in force covered, so no new
question is needed. `full` (the old behaviour) needs an administrator to agree to the new
notice first. The columns get database defaults for raw INSERTs."""

from typing import Final

from django.db import migrations, models

import apps.pipeline.models

SET_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN privacy_preset SET DEFAULT 'masked', "
    "ALTER COLUMN privacy_categories SET DEFAULT "
    """'["addresses", "contact", "names", "numbers"]'::jsonb"""
)
DROP_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN privacy_preset DROP DEFAULT, "
    "ALTER COLUMN privacy_categories DROP DEFAULT"
)


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0007_aisettings_external_notice_version"),
    ]

    operations = [
        migrations.AddField(
            model_name="aisettings",
            name="privacy_preset",
            field=models.CharField(
                choices=[("masked", "Gemaskeerd"), ("strict", "Streng"), ("full", "Volledig")],
                default="masked",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="aisettings",
            name="privacy_categories",
            field=models.JSONField(default=apps.pipeline.models.all_privacy_categories),
        ),
        migrations.RunSQL(sql=SET_DEFAULTS, reverse_sql=DROP_DEFAULTS),
    ]
