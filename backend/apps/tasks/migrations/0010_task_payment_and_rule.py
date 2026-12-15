"""A calculated deadline's rule (`deadline_rule`, spec S 7) and the payment details of a
`pay` task (spec S 8.2): payee, reference, the sealed IBAN and its digest."""

from django.db import migrations, models

# Database defaults for the new text columns too, so a raw INSERT that leaves them out (the
# performance seed, a restore script) keeps working (as migration 0005).
_COLUMNS = ("deadline_rule", "iban_digest", "payee_name", "payment_reference")
SET_DEFAULTS = "; ".join(
    f"ALTER TABLE tasks_task ALTER COLUMN {column} SET DEFAULT ''" for column in _COLUMNS
)
DROP_DEFAULTS = "; ".join(
    f"ALTER TABLE tasks_task ALTER COLUMN {column} DROP DEFAULT" for column in _COLUMNS
)


class Migration(migrations.Migration):
    dependencies = [
        ("tasks", "0009_one_reminder_per_document"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="deadline_rule",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="task",
            name="iban_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="task",
            name="iban_sealed",
            field=models.BinaryField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="task",
            name="payee_name",
            field=models.CharField(blank=True, default="", max_length=70),
        ),
        migrations.AddField(
            model_name="task",
            name="payment_reference",
            field=models.CharField(blank=True, default="", max_length=35),
        ),
        migrations.RunSQL(SET_DEFAULTS, DROP_DEFAULTS),
    ]
