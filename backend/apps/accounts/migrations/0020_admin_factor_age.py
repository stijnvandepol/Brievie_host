"""A server admin's master-key actions need a code typed in the session after the factor
was confirmed (review C1 of PR #145), and two notices about a factor that was set up."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0019_admin_second_factor"),
    ]

    operations = [
        migrations.AddField(
            model_name="usersession",
            name="code_passed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="accountnotice",
            name="code",
            field=models.CharField(
                choices=[
                    ("password_reset_created", "Herstellink gemaakt"),
                    ("password_reset_completed", "Wachtwoord opnieuw ingesteld"),
                    ("password_reset_by_command", "Wachtwoord opnieuw ingesteld op de server"),
                    ("sessions_ended", "Sessies beëindigd"),
                    ("device_revoked", "Apparaat ingetrokken"),
                    ("device_paired", "Apparaat gekoppeld"),
                    ("second_factor_cleared", "Tweestapsverificatie gewist"),
                    (
                        "second_factor_cleared_by_command",
                        "Tweestapsverificatie gewist op de server",
                    ),
                    ("second_factor_locked", "Inlogpoging zonder code"),
                    ("second_factor_required", "Tweestapsverificatie verplicht"),
                    ("second_factor_recovery_used", "Herstelcode gebruikt"),
                    ("second_factor_set_up", "Tweestapsverificatie ingesteld"),
                    (
                        "admin_second_factor_set_up",
                        "Serverbeheerder stelde tweestapsverificatie in",
                    ),
                    ("server_admin_granted", "Serverbeheerder gemaakt"),
                    ("server_admin_revoked", "Geen serverbeheerder meer"),
                    ("emergency_access_switched_on", "Noodtoegang aangezet"),
                    ("emergency_access_switched_off", "Noodtoegang uitgezet"),
                    ("emergency_access_used", "Noodtoegang gebruikt"),
                    ("private_without_readers", "Privépost zonder lezers"),
                    (
                        "private_without_readers_unnamed",
                        "Privépost zonder lezers, brief niet genoemd",
                    ),
                    ("sight_widened", "Je ziet meer post"),
                    ("sight_narrowed", "Je ziet minder post"),
                    ("admins_read_all_on", "Beheerders lezen alle post"),
                    ("self_grant", "Iemand gaf zichzelf toegang"),
                ],
                max_length=40,
            ),
        ),
    ]
