"""A label may carry its own retention term in years (spec S 9.1): one nullable column, no
data change. Additive."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("labels", "0002_label_department"),
    ]

    operations = [
        migrations.AddField(
            model_name="label",
            name="retention_years",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
