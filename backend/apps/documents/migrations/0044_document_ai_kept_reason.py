"""Why a letter was read without the AI (AI and privacy, part A): one not-null column, '' for
every existing letter; nothing else changes. It also gets a database default, so a raw INSERT
that leaves it out (the performance seed, a restore script) keeps working; not `db_default`
(as documents 0026)."""

from typing import Final

from django.db import migrations, models

SET_DEFAULT: Final = "ALTER TABLE documents_document ALTER COLUMN ai_kept_reason SET DEFAULT ''"
DROP_DEFAULT: Final = "ALTER TABLE documents_document ALTER COLUMN ai_kept_reason DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0043_document_never_to_ai"),
    ]

    operations = [
        migrations.AddField(
            model_name="document",
            name="ai_kept_reason",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.RunSQL(sql=SET_DEFAULT, reverse_sql=DROP_DEFAULT),
    ]
