from argparse import ArgumentParser

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.accounts.services import prepare_setup_token

# The start of the code's own line in the log (English since 0.9.7, `log_language`; it was
# "Installatiecode: "). CI counts and hides these lines by it.
SETUP_CODE_PREFIX = "Setup code: "


class Command(BaseCommand):
    help = (
        "Generate the first-run installation code if the server is not set up yet and "
        "BRIEVIE_SETUP_TOKEN is unset. The api's start runs it with --at-start; on a running "
        "server: docker compose exec brievie brievie-manage prepare_setup_token --new."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--new", action="store_true", help="Replace an existing code (lost log)."
        )
        parser.add_argument(
            "--at-start",
            action="store_true",
            help=(
                "The api's start: a new code while nobody has set Brievie up (a new "
                "container has an empty log), and nothing else to say."
            ),
        )

    def handle(
        self, *args: object, new: bool = False, at_start: bool = False, **options: object
    ) -> None:
        example = settings.BRIEVIE_SETUP_TOKEN_IS_EXAMPLE and not User.objects.exists()
        token = prepare_setup_token(new=new or at_start)
        if example:
            # Never the value: only that it is an example and not used (0.9.7); "below" only
            # when a code follows (0.9.8, review K3).
            if token is not None:
                self.stdout.write(
                    _(
                        "BRIEVIE_SETUP_TOKEN is een voorbeeldcode en wordt niet gebruikt; de "
                        "code hieronder werkt wel. Kies een eigen code van 16 tekens of meer "
                        "(typ openssl rand -hex 12) of laat de regel leeg."
                    )
                )
            else:
                self.stdout.write(
                    _(
                        "BRIEVIE_SETUP_TOKEN is een voorbeeldcode en wordt niet gebruikt. Kies "
                        "een eigen code van 16 tekens of meer (typ openssl rand -hex 12) of laat "
                        "de regel leeg."
                    )
                )
        if token is not None:
            # The one place a secret is written to a log (DECISIONS): the server owner needs it
            # once to set the server up; it stops working afterwards, and at the next start of
            # a server that is still not set up (only the hash is stored, so it is made anew).
            self.stdout.write(f"{SETUP_CODE_PREFIX}{token}")
            self.stdout.write(
                _(
                    "Gebruik deze code één keer om Brievie in te stellen. Elke start maakt een "
                    "nieuwe code zolang Brievie niet is ingesteld; alleen de nieuwste werkt. "
                    "Kwijt? Start Brievie opnieuw, of typ docker compose exec brievie "
                    "brievie-manage prepare_setup_token --new."
                )
            )
            return
        if at_start:
            return
        if User.objects.exists():
            self.stdout.write(_("Brievie is al ingesteld: er is geen code meer nodig."))
        elif settings.BRIEVIE_SETUP_TOKEN:
            self.stdout.write(
                _("BRIEVIE_SETUP_TOKEN is ingesteld: gebruik die code om Brievie in te stellen.")
            )
        else:
            self.stdout.write(
                _(
                    "Er is al een code: in het log van de laatste start, of waar je de laatste "
                    "keer --new typte. Typ --new voor een nieuwe code: de oude werkt dan niet "
                    "meer."
                )
            )
