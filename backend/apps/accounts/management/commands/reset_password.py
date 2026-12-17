import warnings
from argparse import ArgumentParser
from getpass import GetPassWarning, getpass

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.accounts.models import User, normalise_email
from apps.accounts.resets import reset_password_by_command


def _ask(prompt: str) -> str:
    """One password from the terminal, or one line of a pipe (`docker exec -i`); nothing at
    all (no terminal and no input, `docker exec` without `-i`) is a sentence, never a
    traceback (0.9.5 test report)."""
    with warnings.catch_warnings():
        # Without a terminal getpass warns it may echo (Python's warning line, not its own
        # short one): a pipe echoes nothing.
        warnings.simplefilter("ignore", GetPassWarning)
        try:
            return getpass(prompt)
        except EOFError:
            raise CommandError(
                _(
                    "Er kwam geen wachtwoord binnen. Typ het commando in een terminal op de "
                    "server: docker compose exec brievie brievie-manage reset_password --email "
                    "<adres>. Er is niets veranderd."
                )
            ) from None


class Command(BaseCommand):
    help = (
        "Choose a new password for an account, for a server admin who lost theirs. Asks the "
        "password twice; every session of the account ends."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        # Never the password: a command-line argument ends up in the shell history.
        parser.add_argument("--email", required=True, help="The account's email address.")

    def handle(self, *args: object, email: str, **options: object) -> None:
        if not User.objects.filter(email=normalise_email(email)).exists():
            raise CommandError(_("Er is geen account met dit e-mailadres."))
        password = _ask(_("Nieuw wachtwoord: "))
        if _ask(_("Nog een keer: ")) != password:
            raise CommandError(_("De wachtwoorden zijn niet gelijk. Er is niets veranderd."))
        try:
            reset_password_by_command(email=email, password=password)
        except User.DoesNotExist as exc:
            raise CommandError(_("Er is geen account met dit e-mailadres.")) from exc
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        self.stdout.write(
            _("Het wachtwoord is ingesteld. Alle sessies van dit account zijn beëindigd.")
        )
