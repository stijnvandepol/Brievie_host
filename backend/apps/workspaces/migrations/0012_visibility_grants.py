"""Toegang tot je post (spec 2026-12-09 S 5): `brievie_my_post_ids` gains the grant arm, with
the end as a predicate, replaced in place (the policies call it; same signature, so no
second overload), and `brievie_own_post_ids` (the body before grants, used by no policy)
answers "may edit" and "only through a grant". The reverse puts back the text of 0009. No
grant given: nobody's sight changes (tests/test_visibility_grant_sql.py)."""

from django.db import migrations

from apps.workspaces.visibility_sql import grant_functions_reverse_sql, grant_functions_sql


class Migration(migrations.Migration):
    dependencies = [
        ("workspaces", "0011_workspace_retention_years"),
        ("people", "0007_postgrant"),
    ]

    operations = [
        migrations.RunSQL(
            sql=tuple(grant_functions_sql()),
            reverse_sql=tuple(grant_functions_reverse_sql()),
        ),
    ]
