"""'Namens' in the history (spec 2026-12-09 S 4.4, plan Task 13): `DocumentEvent.on_behalf_of`
and its name, a mention of the person whose grant opened the letter to the actor. The name
also gets a database default, so a raw INSERT that leaves it out keeps working (as 0017).
The table's policies are unchanged."""

import django.db.models.deletion
from django.db import migrations, models

SET_DEFAULT = "ALTER TABLE documents_documentevent ALTER COLUMN on_behalf_of_name SET DEFAULT ''"
DROP_DEFAULT = "ALTER TABLE documents_documentevent ALTER COLUMN on_behalf_of_name DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0039_document_retain_until_source"),
        ("people", "0009_postgrant_last_opened_through_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="documentevent",
            name="on_behalf_of",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="people.person",
            ),
        ),
        migrations.AddField(
            model_name="documentevent",
            name="on_behalf_of_name",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.RunSQL(SET_DEFAULT, DROP_DEFAULT),
    ]
