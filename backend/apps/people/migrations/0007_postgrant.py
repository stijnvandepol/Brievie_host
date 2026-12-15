"""`PostGrant`: "toegang tot je post" (spec 2026-12-09 S 5), under forced RLS. Read by the
system, the receiver, the person and the workspace's admins; written by the system only.
The partial index serves the grant arm of `brievie_my_post_ids` (workspaces/0011)."""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from apps.workspaces.rls import enable_rls, post_grant_policies


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0006_person_frozen_account"),
        ("workspaces", "0010_unread_and_lingering"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PostGrant",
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
                    "level",
                    models.CharField(
                        choices=[("see", "Meekijken"), ("handle", "Helpen")],
                        default="see",
                        max_length=20,
                    ),
                ),
                ("includes_private", models.BooleanField(default=False)),
                ("ends_at", models.DateTimeField(blank=True, null=True)),
                ("granted_by_name", models.CharField(blank=True, default="", max_length=150)),
                (
                    "origin",
                    models.CharField(
                        choices=[("person", "De persoon zelf"), ("admin", "Een beheerder")],
                        default="person",
                        max_length=20,
                    ),
                ),
                ("ended_at", models.DateTimeField(blank=True, null=True)),
                (
                    "end_reason",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("person", "Gestopt door de persoon"),
                            ("grantee", "Gestopt door wie toegang had"),
                            ("admin", "Gestopt door een beheerder"),
                            ("expired", "Einddatum voorbij"),
                            ("member_removed", "Lid verwijderd"),
                            ("person_deleted", "Persoon verwijderd"),
                            ("person_activated", "Persoon kreeg een eigen account"),
                        ],
                        default="",
                        max_length=30,
                    ),
                ),
                ("suspended_at", models.DateTimeField(blank=True, null=True)),
                (
                    "suspended_reason",
                    models.CharField(
                        blank=True,
                        choices=[("restore", "Back-up teruggezet")],
                        default="",
                        max_length=20,
                    ),
                ),
                ("suspension_recorded", models.BooleanField(default=True)),
                (
                    "granted_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "grantee",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "person",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="post_grants",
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
                "indexes": [
                    models.Index(
                        condition=models.Q(
                            ("ended_at__isnull", True), ("suspended_at__isnull", True)
                        ),
                        fields=["grantee"],
                        name="people_postgrant_active",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("ended_at__isnull", True)),
                        fields=("person", "grantee"),
                        name="people_postgrant_open_unique",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("level__in", ["see", "handle"])),
                        name="people_postgrant_level_valid",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("ended_at__isnull", True),
                            models.Q(("end_reason", ""), _negated=True),
                            _connector="OR",
                        ),
                        name="people_postgrant_end_has_reason",
                    ),
                ],
            },
        ),
        enable_rls("people_postgrant"),
        post_grant_policies(),
    ]
