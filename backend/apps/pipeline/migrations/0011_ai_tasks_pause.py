"""What the AI does becomes a choice per workspace, and the AI can be paused (AI and privacy,
part A). Every workspace keeps all four tasks and is not paused, so it sends what it sent. The
send log gets room for what went along readable (empty for older rows) and an index to read the
rows of one letter. Database defaults for raw INSERTs."""

from typing import Final

from django.db import migrations, models

import apps.pipeline.models

SET_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN tasks SET DEFAULT "
    """'["summary", "actions", "payment", "persons"]'::jsonb, """
    "ALTER COLUMN paused SET DEFAULT false; "
    "ALTER TABLE pipeline_airequestlog ALTER COLUMN shared SET DEFAULT '[]'::jsonb"
)
DROP_DEFAULTS: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN tasks DROP DEFAULT, "
    "ALTER COLUMN paused DROP DEFAULT; "
    "ALTER TABLE pipeline_airequestlog ALTER COLUMN shared DROP DEFAULT"
)


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0010_ai_privacy_shared"),
    ]

    operations = [
        migrations.AddField(
            model_name="aisettings",
            name="tasks",
            field=models.JSONField(default=apps.pipeline.models.default_ai_tasks),
        ),
        migrations.AddField(
            model_name="aisettings",
            name="paused",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="airequestlog",
            name="shared",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddIndex(
            model_name="airequestlog",
            index=models.Index(
                fields=["workspace", "document_id", "-created_at"],
                name="pipeline_airequest_letter",
            ),
        ),
        migrations.RunSQL(sql=SET_DEFAULTS, reverse_sql=DROP_DEFAULTS),
    ]
