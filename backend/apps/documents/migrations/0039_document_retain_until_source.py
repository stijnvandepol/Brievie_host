"""Where a letter's "Bewaren tot" comes from (spec S 9.1): `retain_until_source`. Existing rows
get the empty value (a date set by hand before the defaults existed; nothing is rewritten).
The column also gets a database default, so a raw INSERT that leaves it out (the performance
seed, a restore script) keeps working; not `db_default` (as documents 0017, 0024 and 0026).
Additive."""

from typing import Final

from django.db import migrations, models

SET_DEFAULT: Final = (
    "ALTER TABLE documents_document ALTER COLUMN retain_until_source SET DEFAULT ''"
)
DROP_DEFAULT: Final = "ALTER TABLE documents_document ALTER COLUMN retain_until_source DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0038_event_payment_changed"),
    ]

    operations = [
        migrations.AddField(
            model_name="document",
            name="retain_until_source",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "Onbekend"),
                    ("manual", "Met de hand"),
                    ("default", "Standaard van de werkruimte"),
                    ("label", "Label"),
                ],
                default="",
                max_length=10,
            ),
        ),
        migrations.RunSQL(SET_DEFAULT, DROP_DEFAULT),
    ]
