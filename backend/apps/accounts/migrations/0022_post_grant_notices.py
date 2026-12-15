"""The account notices of "toegang tot je post" (spec 2026-12-09 S 7; plan Tasks 16 and
17). Choices only."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0021_user_alert_days"),
    ]

    operations = [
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
                    ("post_grant_received", "Toegang tot post gekregen"),
                    ("post_grant_given", "Toegang tot je post gegeven"),
                    ("post_grant_ending", "Toegang tot post loopt af"),
                    ("post_grant_ended", "Toegang tot post gestopt"),
                    ("post_grant_suspended", "Toegang tot post gepauzeerd"),
                ],
                max_length=40,
            ),
        ),
    ]
