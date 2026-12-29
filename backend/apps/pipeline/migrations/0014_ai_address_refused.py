"""The send log gets the outcome `address_refused`: the address of the AI on the own network
leads off it, so nothing was sent. Choices only, no change in the database."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("pipeline", "0013_ai_exclusion")]

    operations = [
        migrations.AlterField(
            model_name="airequestlog",
            name="outcome",
            field=models.CharField(
                choices=[
                    ("sent", "Sent"),
                    ("excluded_private", "Excluded Private"),
                    ("excluded_flag", "Excluded Flag"),
                    ("excluded_label", "Excluded Label"),
                    ("excluded_choice", "Excluded Choice"),
                    ("blocked_by_guard", "Blocked By Guard"),
                    ("address_refused", "Address Refused"),
                    ("failed", "Failed"),
                ],
                max_length=20,
            ),
        ),
    ]
