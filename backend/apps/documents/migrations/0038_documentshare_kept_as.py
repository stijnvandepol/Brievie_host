"""Why a share was made (re-review 2 of PR #128, I2): "" chosen, or kept by `make_private`
for the scanner or the member whose request made the letter private. Additive with a
database default '' as well, so a raw INSERT that leaves it out keeps working; the table's
RLS is unchanged."""

from django.db import migrations, models

SET_DEFAULT = "ALTER TABLE documents_documentshare ALTER COLUMN kept_as SET DEFAULT ''"
DROP_DEFAULT = "ALTER TABLE documents_documentshare ALTER COLUMN kept_as DROP DEFAULT"


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0037_event_on_behalf_of"),
    ]

    operations = [
        migrations.AddField(
            model_name="documentshare",
            name="kept_as",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "Chosen"),
                    ("scanner", "Scanner"),
                    ("actor", "Actor"),
                    ("admin", "Admin"),
                ],
                default="",
                max_length=20,
            ),
        ),
        migrations.RunSQL(SET_DEFAULT, DROP_DEFAULT),
    ]
