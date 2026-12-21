"""A letter's "niet naar AI" flag (AI privacy, PR A): one not-null column, false for every
existing letter, and who switched it on (`never_to_ai_by`, a user id, null); nothing
else changes. It also gets a database default, so a raw INSERT
that leaves it out (the performance seed, a restore script) keeps working; not
`db_default` (as documents 0026)."""

from typing import Final

from django.db import migrations, models

SET_DEFAULT: Final = "ALTER TABLE documents_document ALTER COLUMN never_to_ai SET DEFAULT false"
DROP_DEFAULT: Final = "ALTER TABLE documents_document ALTER COLUMN never_to_ai DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0042_event_sent_to"),
    ]

    operations = [
        migrations.AddField(
            model_name="document",
            name="never_to_ai",
            field=models.BooleanField(default=False),
        ),
        migrations.RunSQL(sql=SET_DEFAULT, reverse_sql=DROP_DEFAULT),
        migrations.AddField(
            model_name="document",
            name="never_to_ai_by",
            field=models.UUIDField(blank=True, null=True),
        ),
    ]
