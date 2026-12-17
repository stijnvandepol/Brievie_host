import os
import sys
from argparse import ArgumentParser
from getpass import getpass
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.pipeline import settings_service
from apps.pipeline.models import AISettings
from apps.workspaces.context import NOBODY, workspace_context
from apps.workspaces.models import Workspace

KEY_VARIABLE = "BRIEVIE_AI_API_KEY"
ACCEPT_FLAG = "--accept-external-ai"
# What the administrator types to agree; compared without case and outer spaces.
ACCEPT_WORD = "akkoord"


class Command(BaseCommand):
    help = (
        "Set how a workspace has its documents read: off, external (an AI service: "
        "--supplier mistral (default), openai or claude; --base-url and --model "
        "override it, e.g. for another OpenAI-compatible service) or local (a service on "
        "the own network). Switching to an external service shows what leaves the server "
        f"and asks to type '{ACCEPT_WORD}'; a script passes {ACCEPT_FLAG}. The API key is "
        f"read from {KEY_VARIABLE} or asked for; it is never a command-line argument."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--workspace", required=True, type=UUID)
        parser.add_argument("--mode", required=True, choices=AISettings.Mode.values)
        parser.add_argument(
            "--supplier",
            choices=list(settings_service.SUPPLIERS),
            default=settings_service.DEFAULT_SUPPLIER,
            help="The AI service for mode external.",
        )
        parser.add_argument("--base-url", default="")
        parser.add_argument("--model", default="")
        parser.add_argument(
            ACCEPT_FLAG,
            action="store_true",
            dest="accept_external_ai",
            help=(
                "For scripts, instead of typing the word. You state that you agree, for "
                "everyone whose post is in the workspace, that the BSN-masked text of every "
                "letter and the names of the workspace's labels and persons go to the "
                "external AI service, under that service's own terms."
            ),
        )

    def handle(
        self,
        *args: object,
        workspace: UUID,
        mode: str,
        supplier: str,
        base_url: str,
        model: str,
        accept_external_ai: bool,
        **options: object,
    ) -> None:
        found = Workspace.objects.filter(id=workspace).first()
        if found is None:
            raise CommandError(f"There is no workspace {workspace}.")
        try:
            target = settings_service.resolve(
                mode=mode, supplier=supplier, base_url=base_url, model=model
            )
            with workspace_context(workspace, actor=NOBODY):
                asks = target.mode == AISettings.Mode.EXTERNAL and not (
                    settings_service.consent_in_force(workspace, target.base_url)
                )
            if asks:
                self.stdout.write(settings_service.external_notice(found.name, target))
                self._confirm(accepted=accept_external_ai)
            elif target.mode == AISettings.Mode.LOCAL:
                self.stdout.write(
                    _(
                        "De AI op je eigen netwerk leest de tekst van elke brief. "
                        "Er gaat niets naar een dienst buiten je netwerk."
                    )
                )
            api_key = None
            if mode == AISettings.Mode.EXTERNAL:
                api_key = os.environ.get(KEY_VARIABLE) or self._ask_key()
            elif mode == AISettings.Mode.LOCAL:
                api_key = os.environ.get(KEY_VARIABLE) or None
            with workspace_context(workspace, actor=NOBODY):
                settings = settings_service.configure(
                    workspace_id=workspace,
                    mode=mode,
                    supplier=supplier,
                    base_url=base_url,
                    model=model,
                    api_key=api_key,
                    consent=asks,
                )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        summary = f"AI for workspace {workspace}: {settings.mode}"
        if settings.mode != AISettings.Mode.OFF:
            summary += f" ({settings.base_url}, model {settings.model})"
        self.stdout.write(summary)

    def _ask_key(self) -> str:
        """The key from the terminal or a pipe; no input at all is a sentence, not a
        traceback (reset_password's EOF of the 0.9.5 test report)."""
        try:
            return getpass("API key: ")
        except EOFError:
            raise CommandError(
                _(
                    "AI is niet aangezet. Er kwam geen API-sleutel binnen. Zet hem in "
                    "%(variable)s of typ het commando in een terminal."
                )
                % {"variable": KEY_VARIABLE}
            ) from None

    def _confirm(self, *, accepted: bool) -> None:
        """Stop unless the administrator agrees: with the flag, or by typing the word."""
        if accepted:
            self.stdout.write(
                _("Je hebt %(flag)s meegegeven: daarmee ga je hiermee akkoord.")
                % {"flag": ACCEPT_FLAG}
            )
            return
        if not sys.stdin.isatty():
            raise CommandError(
                _(
                    "AI is niet aangezet. Er is geen toetsenbord om akkoord te geven. "
                    "Geef in een script %(flag)s mee als je akkoord gaat."
                )
                % {"flag": ACCEPT_FLAG}
            )
        self.stdout.write(
            _('Typ "%(word)s" om AI aan te zetten: ') % {"word": ACCEPT_WORD}, ending=""
        )
        self.stdout.flush()
        if sys.stdin.readline().strip().lower() != ACCEPT_WORD:
            raise CommandError(_("AI is niet aangezet. Je hebt geen akkoord gegeven."))
