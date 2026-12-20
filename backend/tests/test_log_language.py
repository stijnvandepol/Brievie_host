"""The log is English (0.9.7), whatever language the server speaks to people: the steps
before Django, every management command and the system checks; never what a command stores
or makes for people, nor the workers' jobs (`apps.common.log_language`)."""

import io
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import translation

from apps.backup.errors import REASONS
from apps.common import log_language
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.factories import UserFactory

BACKEND = Path(__file__).resolve().parents[1]
DEPLOY = BACKEND.parent / "deploy"


def test_a_command_is_marked_and_a_worker_is_not() -> None:
    environ: dict[str, str] = {}
    log_language.mark_command(["manage.py", "prepare_server", "--phase", "check"], environ)
    assert environ[log_language.MARK] == "en"
    for command in ("procrastinate", "export_openapi", "update_messages"):
        log_language.mark_command(["manage.py", command], environ)
        assert log_language.MARK not in environ
    log_language.mark_command(["manage.py"], environ)
    assert log_language.MARK not in environ


def test_a_marked_command_speaks_english(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(log_language.MARK, "en")
    with translation.override("nl"):
        log_language.activate_marked()
        assert translation.gettext("Er is niets veranderd.") == "Nothing has changed."
    monkeypatch.delenv(log_language.MARK)
    with translation.override("nl"):
        log_language.activate_marked()
        assert translation.get_language() == "nl"


def test_what_a_command_stores_is_in_the_server_language() -> None:
    with translation.override("nl"):
        dutch = str(REASONS["abandoned"])
    with translation.override("en"):
        assert str(REASONS["abandoned"]) != dutch
        assert log_language.stored(REASONS["abandoned"]) == dutch


def test_a_workspace_made_on_the_command_line_has_dutch_labels() -> None:
    UserFactory.create(name="Beheer", email="beheer@example.nl")
    with translation.override("en"):  # as under manage.py: the log's language
        call_command(
            "create_workspace",
            "--name",
            "Thuis",
            "--kind",
            "home",
            "--admin-email",
            "beheer@example.nl",
            stdout=io.StringIO(),
        )
    workspace = Workspace.objects.get(name="Thuis")
    with workspace_context(workspace.id, actor=SYSTEM):
        names = set(Label.objects.filter(workspace=workspace).values_list("name", flat=True))
    assert "Zorg" in names
    assert "Healthcare" not in names


def test_the_steps_before_django_speak_english() -> None:
    """The production path: no settings yet, `_bootstrap_translation` sets them up."""
    code = (
        f"import sys; sys.path.insert(0, {str(BACKEND)!r});"
        " from apps.installer import init_secrets, banner;"
        " init_secrets._bootstrap_translation();"
        " from django.utils.translation import gettext;"
        " print(gettext('Er is niets veranderd.'));"
        " print('\\n'.join(banner.lines({'BRIEVIE_HOSTNAME': 'nas.local'}, version='0.9.7',"
        " how='container', folder=None, set_up=False)))"
    )
    environ = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    done = subprocess.run(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, env=environ
    )
    lines = done.stdout.splitlines()
    assert lines[0] == "Nothing has changed."
    assert "Reading letters: in this container." in lines
    assert "The setup code is in this log" in done.stdout


# Words that are Dutch and never English; a line in deploy/ holds none of them.
DUTCH = re.compile(
    r"\b(het|een|niet|geen|wordt|worden|naar|staat|klaar|wachtwoord|sleutel|opnieuw|"
    r"ingesteld|gebruik|bestand|brieven|lezen|herstel|installatiecode|kwijt|typ|zet|"
    r"gestart|fout|mislukt|alleen|nog|bij|voor|zijn|deze|dit|maar|ook|kan|niets)\b",
    re.IGNORECASE,
)
# What deploy/ says to people, not to the log: the API's message stays Dutch (CLAUDE.md).
NOT_LOG = ('respond `{"code": ',)


def _deploy_lines() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for path in sorted(DEPLOY.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith(("#", "//")):
                continue
            found.append((f"{path.relative_to(DEPLOY)}:{number}", line))
    return found


def test_no_line_in_deploy_is_dutch() -> None:
    """Every line deploy/ runs or writes to the log is English (comments included where
    they share a line). Only the API's own message (Caddy's fallback) is for people."""
    dutch = [
        f"{where}: {line.strip()}"
        for where, line in _deploy_lines()
        if DUTCH.search(line) and not any(n in line for n in NOT_LOG)
    ]
    assert not dutch, dutch


def test_the_word_list_finds_a_dutch_line() -> None:
    assert DUTCH.search('echo "Het wachtwoord is ingesteld"')
    assert DUTCH.search('passed "Er kwam geen wachtwoord binnen"')
    assert not DUTCH.search('echo "the password is set; the key is ready"')


@pytest.mark.django_db
def test_create_workspace_says_a_wrong_address_in_english_and_keeps_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.9.8 (review K6): the invitation's refusal comes inside the server-language block;
    its sentence is still the log's, and the workspace made before it is rolled back."""
    from django.core.exceptions import ValidationError
    from django.core.management.base import CommandError

    from apps.workspaces.management.commands import create_workspace

    def refuse(**kwargs: object) -> None:
        raise ValidationError("refused")

    monkeypatch.setattr(create_workspace, "invite_first_admin", refuse)
    with translation.override("en"), pytest.raises(CommandError) as caught:
        call_command(
            "create_workspace",
            "--name",
            "Kantoor",
            "--kind",
            "business",
            "--admin-email",
            "nieuw@example.nl",
            stdout=io.StringIO(),
        )
    assert str(caught.value) == "This email address is not right."
    assert not Workspace.objects.filter(name="Kantoor").exists()
