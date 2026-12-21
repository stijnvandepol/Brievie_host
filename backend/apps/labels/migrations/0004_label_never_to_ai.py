"""A label's "nooit naar AI" flag (AI privacy, PR A): one not-null column, false for every
existing label. No data change: an existing workspace's labels, the preset's sensitive
ones included, are never switched on silently; only a new workspace's preset sets it. It
also gets a database default, so a raw INSERT that leaves it out (the performance seed, a
restore script) keeps working; not `db_default` (as documents 0026)."""

from typing import Final

from django.db import migrations, models

SET_DEFAULT: Final = "ALTER TABLE labels_label ALTER COLUMN never_to_ai SET DEFAULT false"
DROP_DEFAULT: Final = "ALTER TABLE labels_label ALTER COLUMN never_to_ai DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("labels", "0003_label_retention_years"),
    ]

    operations = [
        migrations.AddField(
            model_name="label",
            name="never_to_ai",
            field=models.BooleanField(default=False),
        ),
        migrations.RunSQL(sql=SET_DEFAULT, reverse_sql=DROP_DEFAULT),
    ]
