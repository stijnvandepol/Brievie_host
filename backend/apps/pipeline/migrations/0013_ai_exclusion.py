"""The choices "Nooit naar AI" by person, sender, subject and scan folder (AI and privacy,
part B): one row per target, none for any existing workspace, so nothing changes for them. A
workspace table under forced RLS. The send log gets the outcome `excluded_choice`."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

from apps.workspaces.rls import enable_rls


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0011_postgrant_ending_notice_for"),
        ("pipeline", "0012_strict_label_names"),
        ("workspaces", "0013_handle_post_ids"),
    ]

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
                    ("failed", "Failed"),
                ],
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="AIExclusion",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("person", "Person"),
                            ("sender", "Sender"),
                            ("subject", "Subject"),
                            ("source", "Source"),
                        ],
                        max_length=10,
                    ),
                ),
                ("sender", models.CharField(blank=True, default="", max_length=200)),
                ("sender_key", models.CharField(blank=True, default="", max_length=200)),
                ("code", models.CharField(blank=True, default="", max_length=20)),
                (
                    "rule",
                    models.CharField(choices=[("never", "Never")], default="never", max_length=10),
                ),
                (
                    "person",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="people.person",
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="workspaces.workspace"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("workspace", "kind", "person", "sender_key", "code"),
                        name="pipeline_aiexclusion_unique",
                        nulls_distinct=False,
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                kind="person",
                                person__isnull=False,
                                sender="",
                                sender_key="",
                                code="",
                            )
                            | (
                                models.Q(kind="sender", person__isnull=True, code="")
                                & ~models.Q(sender="")
                                & ~models.Q(sender_key="")
                            )
                            | models.Q(
                                kind="subject",
                                person__isnull=True,
                                sender="",
                                sender_key="",
                                code__in=("health", "debt", "justice"),
                            )
                            | models.Q(
                                kind="source",
                                person__isnull=True,
                                sender="",
                                sender_key="",
                                code="watch_folder",
                            )
                        ),
                        name="pipeline_aiexclusion_one_target",
                    ),
                ],
            },
        ),
        enable_rls("pipeline_aiexclusion"),
    ]
