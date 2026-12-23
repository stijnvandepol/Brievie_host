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
        f"and asks to type '{ACCEPT_WORD}'; a script passes {ACCEPT_FLAG}. --privacy sets "
        "how much of a letter an external service gets (masked, strict or full; sending more "
        "than now asks for agreement too). The API key is "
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
            "--privacy",
            choices=AISettings.Privacy.values,
            default=None,
            help=(
                "How much of a letter an external service gets: masked (the names of the "
                "workspace's persons, addresses, contact details and numbers that Brievie "
                "recognizes become codes, such as [PERSOON_1]; the default), strict (also a "
                "name after a title or salutation, a known sender and roles; no label names, "
                "so the AI suggests no labels) or full (the whole text, only a BSN that "
                "Brievie recognizes masked). Left out: the stored preset stays."
            ),
        )
        parser.add_argument(
            ACCEPT_FLAG,
            action="store_true",
            dest="accept_external_ai",
            help=(
                "For scripts, instead of typing the word. You state that you agree, for "
                "everyone whose post is in the workspace, to the notice: the text of every "
                "letter goes to the external AI service as the privacy preset says (masked "
                "by default; with --privacy full the whole BSN-masked text and the names of "
                "the workspace's labels and persons), under that service's own terms."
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
        privacy: str | None = None,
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
                stored = settings_service.privacy(workspace)
                change_notice = (
                    settings_service.privacy_notice(workspace, found.name)
                    if privacy == AISettings.Privacy.FULL
                    else settings_service.more_notice(
                        workspace,
                        found.name,
                        settings_service.Choice(
                            privacy or stored.preset, stored.categories, stored.label_names
                        ),
                    )
                )
                if target.mode == AISettings.Mode.OFF:
                    # First: an agreement about the privacy setting never keeps AI on.
                    settings_service.configure(
                        workspace_id=workspace, mode=mode, base_url="", model="", api_key=None
                    )
            preset = privacy or stored.preset
            more = privacy is not None and settings_service.sends_more(
                stored, privacy, stored.categories
            )
            if asks:
                chosen = settings_service.Choice(preset, stored.categories, stored.label_names)
                self.stdout.write(
                    settings_service.external_notice(found.name, target, chosen=chosen)
                )
                self._confirm(accepted=accept_external_ai)
            elif more:
                # Sending more asks for agreement to what goes then, as the web does.
                self.stdout.write(change_notice)
                try:
                    self._confirm(
                        accepted=accept_external_ai, choosing=settings_service.preset_name(preset)
                    )
                except CommandError:
                    if target.mode != AISettings.Mode.OFF:
                        raise
                    raise CommandError(
                        _(
                            "AI staat uit. De privacy-instelling is niet veranderd, want je hebt "
                            "geen akkoord gegeven."
                        )
                    ) from None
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
                if privacy is not None:
                    settings_service.configure_privacy(
                        workspace_id=workspace,
                        preset=privacy,
                        categories=stored.categories,
                        acknowledged=asks or more,
                        actor=settings_service.Actor(),
                    )
        except settings_service.PrivacyError as exc:
            raise CommandError(settings_service.privacy_error_message(exc.reason)) from exc
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        summary = f"AI for workspace {workspace}: {settings.mode}"
        if settings.mode != AISettings.Mode.OFF:
            summary += f" ({settings.base_url}, model {settings.model})"
        summary += f", privacy {preset}"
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

    def _confirm(self, *, accepted: bool, choosing: str = "") -> None:
        """Stop unless the administrator agrees: with the flag, or by typing the word.
        `choosing`: only the privacy preset of this name is asked about (AI may already be
        on)."""
        if accepted:
            self.stdout.write(
                _("Je hebt %(flag)s meegegeven: daarmee ga je hiermee akkoord.")
                % {"flag": ACCEPT_FLAG}
            )
            return
        if not sys.stdin.isatty():
            if choosing:
                raise CommandError(
                    _(
                        "Er is niets veranderd. Er is geen toetsenbord om akkoord te geven "
                        "voor %(preset)s. Geef in een script %(flag)s mee als je akkoord gaat."
                    )
                    % {"flag": ACCEPT_FLAG, "preset": choosing}
                )
            raise CommandError(
                _(
                    "AI is niet aangezet. Er is geen toetsenbord om akkoord te geven. "
                    "Geef in een script %(flag)s mee als je akkoord gaat."
                )
                % {"flag": ACCEPT_FLAG}
            )
        prompt = (
            _('Typ "%(word)s" om %(preset)s te kiezen: ')
            if choosing
            else _('Typ "%(word)s" om AI aan te zetten: ')
        )
        self.stdout.write(prompt % {"word": ACCEPT_WORD, "preset": choosing}, ending="")
        self.stdout.flush()
        if sys.stdin.readline().strip().lower() != ACCEPT_WORD:
            if choosing:
                raise CommandError(_("Er is niets veranderd. Je hebt geen akkoord gegeven."))
            raise CommandError(_("AI is niet aangezet. Je hebt geen akkoord gegeven."))
