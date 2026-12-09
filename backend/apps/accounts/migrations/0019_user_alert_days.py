import django.contrib.postgres.fields
from django.db import migrations, models

import apps.accounts.models

# A database default too, so a raw INSERT that leaves the column out (a seed, a restore script,
# the perf data) keeps working (the model's default stays a Python one, as for `language`,
# migration 0012). The check is the service's rule (`apps.tasks.alerts.normalise`) in the
# database: only days of the list, at most four. Repeats are the service's to remove.
SET_DEFAULT = "ALTER TABLE accounts_user ALTER COLUMN alert_days SET DEFAULT '{7,2,0}'"
DROP_DEFAULT = "ALTER TABLE accounts_user ALTER COLUMN alert_days DROP DEFAULT"
ADD_CHECK = (
    "ALTER TABLE accounts_user ADD CONSTRAINT accounts_user_alert_days_valid CHECK ("
    "alert_days <@ ARRAY[0, 1, 2, 3, 7, 14]::smallint[] AND cardinality(alert_days) <= 4)"
)
DROP_CHECK = "ALTER TABLE accounts_user DROP CONSTRAINT accounts_user_alert_days_valid"


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0018_second_factor_last_failure"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="alert_days",
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.SmallIntegerField(),
                blank=True,
                default=apps.accounts.models.default_alert_days,
                size=4,
            ),
        ),
        migrations.RunSQL(SET_DEFAULT, DROP_DEFAULT),
        migrations.RunSQL(ADD_CHECK, DROP_CHECK),
    ]
