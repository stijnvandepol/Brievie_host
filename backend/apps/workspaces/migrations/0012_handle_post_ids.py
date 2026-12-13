"""Helpen (spec 2026-12-09 S 4.3, plan Task 12): `brievie_handle_post_ids` answers "may
edit" with the post of the persons who gave the user a `handle` grant, never a `see` one.
No policy calls it, so nobody's sight changes. The reverse drops it."""

from django.db import migrations

from apps.workspaces.visibility_sql import handle_functions_reverse_sql, handle_functions_sql


class Migration(migrations.Migration):
    dependencies = [
        ("workspaces", "0011_visibility_grants"),
    ]

    operations = [
        migrations.RunSQL(
            sql=tuple(handle_functions_sql()),
            reverse_sql=tuple(handle_functions_reverse_sql()),
        ),
    ]
