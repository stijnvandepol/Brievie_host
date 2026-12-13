# Integration only: joins the admin second-factor leaf (#145) to the merged accounts leaves.

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0019_admin_second_factor"),
        ("accounts", "0020_merge_integration"),
    ]

    operations = []
