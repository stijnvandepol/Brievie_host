"""The archive's kind and type filter on its own partial index (DECISIONS 2026-12-01). A
plain `CREATE INDEX`: updates migrate with the app stopped. No new table, so no row
security to set."""

from django.db import migrations, models

POLICY = ["visibility", "addressee_ids", "scanned_by", "status", "trashed_at"]


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0035_watch_folder_origin"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="document",
            index=models.Index(
                fields=["workspace", "kind", "document_type", "-created_at", "-id"],
                include=POLICY,
                condition=models.Q(status="done"),
                name="documents_document_kind_type",
            ),
        ),
    ]
