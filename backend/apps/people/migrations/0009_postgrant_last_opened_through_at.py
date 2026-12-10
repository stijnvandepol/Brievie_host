"""The receiver's latest opening through a grant (review of PR #126, I1). A nullable
column: additive, no default needed; the table's RLS is unchanged."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0008_post_grant_person_unlinked"),
    ]

    operations = [
        migrations.AddField(
            model_name="postgrant",
            name="last_opened_through_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
