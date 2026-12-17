"""The block of a ready start (0.9.3): where Brievie is, the code, how letters are read here
and the back-up folder; never a secret, never the code line's own word."""

import pytest
from django.utils import translation

from apps.common import ids
from apps.installer import banner
from apps.installer.backup_folder import Folder

ENVIRON = {
    "BRIEVIE_HOSTNAME": "nas.local",
    "BRIEVIE_HTTPS_PORT": "8443",
    "BRIEVIE_SETUP_TOKEN": "planted-setup-token-0123456789",
}
READY = Folder(uid=ids.KEEPER, gid=ids.KEEPER, mode=0o700, empty=False, marker=True)


def _text(environ: dict[str, str] = ENVIRON, **kwargs: object) -> str:
    values: dict[str, object] = {"version": "0.9.3", "how": "container", "folder": READY}
    values.update(kwargs)
    with translation.override("nl"):
        return "\n".join(banner.lines(environ, **values))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("status", "field"),
    [
        ("Name:\tx\nSeccomp:\t2\nSeccomp_filters:\t1\n", "2"),
        ("Name:\tx\nSeccomp:\t0\n", "0"),
        ("Name:\tx\nNoNewPrivs:\t0\n", ""),
        ("", ""),
    ],
)
def test_the_seccomp_field(status: str, field: str) -> None:
    assert banner.seccomp_field(status) == field


def test_how_letters_are_read() -> None:
    assert banner.reading("2", parser_container=False) == "container"
    assert banner.reading("0", parser_container=False) == "container"
    assert banner.reading("", parser_container=False) == "no_seccomp"
    # Who already uses the parser container is not told to.
    assert banner.reading("", parser_container=True) == "parser"


def test_the_block_says_the_address_and_how_to_get_a_code() -> None:
    text = _text()
    assert "Webadres: https://nas.local:8443" in text.splitlines()
    assert "prepare_setup_token --new" in text
    # Where the code is, per device, and how to choose one (0.9.5).
    assert "Synology Container Manager: Container, brievie, Log." in text
    assert "docker compose logs brievie" in text
    assert "BRIEVIE_SETUP_TOKEN" in text
    assert "Brievie 0.9.3" in text


def test_the_block_never_holds_a_secret_nor_the_code_lines_word() -> None:
    text = _text()
    assert "planted-setup-token" not in text
    # CI counts the lines with this word (job one-restart, one-oldest).
    assert "Installatiecode" not in text
    with translation.override("en"):
        english = "\n".join(banner.lines(ENVIRON, version="0.9.3", how="container", folder=READY))
    assert "Installatiecode" not in english
    assert "Installation code" not in english


def test_port_443_is_left_out_and_the_public_name_is_for_the_app() -> None:
    text = _text(
        {**ENVIRON, "BRIEVIE_HTTPS_PORT": "443", "BRIEVIE_PUBLIC_HOSTNAME": "post.example.nl"}
    )
    found = text.splitlines()
    assert "Webadres: https://nas.local" in found
    assert "Van buiten (alleen de app): https://post.example.nl" in found


def test_a_kernel_without_seccomp_is_sent_to_the_parser_file() -> None:
    text = _text(how="no_seccomp")
    assert "brievie-compose-parser.yml" in text
    assert "24b" in text


@pytest.mark.parametrize(
    ("folder", "environ", "expected"),
    [
        (None, ENVIRON, "geen back-upmap"),
        (
            None,
            {**ENVIRON, "BRIEVIE_BACKUP_REPOSITORY": "rest:https://example.invalid/r"},
            "BRIEVIE_BACKUP_REPOSITORY",
        ),
        (
            Folder(uid=1026, gid=100, mode=0o755, empty=False, marker=False),
            ENVIRON,
            f"sudo chown -R {ids.KEEPER}:{ids.KEEPER}",
        ),
        (
            Folder(uid=ids.KEEPER, gid=ids.KEEPER, mode=0o700, empty=True, marker=False),
            ENVIRON,
            "backup_init",
        ),
        (READY, ENVIRON, "/backup is klaar"),
    ],
)
def test_the_back_up_line(folder: Folder | None, environ: dict[str, str], expected: str) -> None:
    text = _text(environ, folder=folder)
    assert expected in text
    assert "example.invalid" not in text  # the repository's value is never said


def test_the_english_block_is_english() -> None:
    with translation.override("en"):
        text = "\n".join(banner.lines(ENVIRON, version="0.9.3", how="no_seccomp", folder=None))
    assert "seccomp" in text
    assert "Brieven" not in text
