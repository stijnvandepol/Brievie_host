from django.db import migrations, models


class Migration(migrations.Migration):
    """Choices only: nothing changes in the database."""

    dependencies = [
        ("backup", "0002_backuprun_label"),
    ]

    operations = [
        migrations.AlterField(
            model_name="backuprun",
            name="kind",
            field=models.CharField(
                choices=[("backup", "Backup"), ("check", "Check"), ("init", "Init")],
                max_length=20,
            ),
        ),
    ]
