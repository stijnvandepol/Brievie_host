"""The block of a ready start (0.9.3): where Brievie is, the code, how letters are read here
and the back-up folder; never a secret, never the code line's own word."""

import string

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


def test_how_letters_are_read() -> None:
    assert banner.reading(filter_works=True, parser_container=False) == "container"
    # A kernel with a `Seccomp:` line whose filter still does not install (0.9.5 test report):
    # the real test decides, not the line.
    assert banner.reading(filter_works=False, parser_container=False) == "no_filter"
    # Who already uses the parser container is not told to.
    assert banner.reading(filter_works=False, parser_container=True) == "parser"
    # The built-in parser reads when its filter works, also next to a parser container
    # (`apps.parser.client.choose`; 0.9.7 test report: the block said the parser container).
    assert banner.reading(filter_works=True, parser_container=True) == "container_spare"


def test_a_spare_parser_container_is_named_but_not_said_to_read() -> None:
    text = _text(how="container_spare")
    assert "Brieven lezen: in deze container." in text
    assert "parsercontainer" in text
    assert "via de parsercontainer" not in text
    with translation.override("en"):
        english = "\n".join(
            banner.lines(ENVIRON, version="0.9.8", how="container_spare", folder=READY)
        )
    assert "Reading letters: in this container." in english
    assert "through the parser container" not in english


def test_the_start_reads_in_the_container_next_to_a_parser_container(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.common import mountpoint
    from apps.installer import entry

    monkeypatch.setattr(mountpoint, "is_mount_point", lambda path: True)
    with translation.override("en"):
        entry.banner_step(ENVIRON, works=lambda: True)
    out = capsys.readouterr().out
    assert any(
        line.startswith("Reading letters: in this container.") for line in out.splitlines()
    )
    assert "not needed here" in out
    assert "through the parser container" not in out


NO_OWN_CODE = {k: v for k, v in ENVIRON.items() if k != "BRIEVIE_SETUP_TOKEN"}


def test_the_block_says_the_address_and_how_to_get_a_code() -> None:
    text = _text(NO_OWN_CODE)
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
    assert "Setup code" not in english


def test_port_443_is_left_out_and_the_public_name_is_for_the_app() -> None:
    text = _text(
        {**ENVIRON, "BRIEVIE_HTTPS_PORT": "443", "BRIEVIE_PUBLIC_HOSTNAME": "post.example.nl"}
    )
    found = text.splitlines()
    assert "Webadres: https://nas.local" in found
    assert "Van buiten (alleen de app): https://post.example.nl" in found


def test_a_kernel_without_the_filter_is_sent_to_the_parser_file() -> None:
    text = _text(how="no_filter")
    assert "Brieven lezen: werkt niet met dit bestand" in text
    assert "Brieven lezen: in deze container." not in text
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


UNPREPARED = Folder(uid=ids.KEEPER, gid=ids.KEEPER, mode=0o700, empty=True, marker=False)


def test_the_back_up_hint_names_auto_init_only_while_it_is_off() -> None:
    """0.9.8 (review K4): the compose file has the line on; advising it again is wrong."""
    off = _text({**ENVIRON, "BRIEVIE_BACKUP_AUTO_INIT": "false"}, folder=UNPREPARED)
    assert 'Zet BRIEVIE_BACKUP_AUTO_INIT op "true"' in off
    assert 'Zet BRIEVIE_BACKUP_AUTO_INIT op "true"' in _text(ENVIRON, folder=UNPREPARED)
    on = _text({**ENVIRON, "BRIEVIE_BACKUP_AUTO_INIT": "true"}, folder=UNPREPARED)
    assert 'Zet BRIEVIE_BACKUP_AUTO_INIT op "true"' not in on
    assert "backup_init" in on
    with translation.override("en"):
        english = "\n".join(
            banner.lines(
                {**ENVIRON, "BRIEVIE_BACKUP_AUTO_INIT": "true"},
                version="0.9.8",
                how="container",
                folder=UNPREPARED,
            )
        )
    assert "BRIEVIE_BACKUP_AUTO_INIT to" not in english
    assert "backup_init" in english


def test_a_public_name_of_spaces_is_not_set_and_spaces_around_it_go() -> None:
    blank = _text({**ENVIRON, "BRIEVIE_PUBLIC_HOSTNAME": "   "})
    assert "Van buiten" not in blank
    padded = _text({**ENVIRON, "BRIEVIE_PUBLIC_HOSTNAME": " post.example.nl "})
    assert "Van buiten (alleen de app): https://post.example.nl" in padded.splitlines()


def test_the_english_block_is_english() -> None:
    with translation.override("en"):
        text = "\n".join(banner.lines(ENVIRON, version="0.9.3", how="no_filter", folder=None))
    assert "does not work with this file" in text
    assert "Brieven" not in text


def test_the_start_says_it_in_english_too_when_the_filter_does_not_work(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from apps.installer import entry

    with translation.override("nl"):
        entry.banner_step(ENVIRON, works=lambda: False)
    out, err = capsys.readouterr()
    assert "Brieven lezen: in deze container." not in out
    assert "brievie-compose-parser.yml" in out
    assert entry.NO_FILTER_LINE in err.splitlines()


def test_the_start_says_in_this_container_when_the_filter_works(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from apps.installer import entry

    with translation.override("nl"):
        entry.banner_step(ENVIRON, works=lambda: True)
    out, err = capsys.readouterr()
    assert "Brieven lezen: in deze container." in out.splitlines()
    assert "no socket filter" not in err


def test_a_failing_filter_test_is_said_and_counts_as_not_working(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.common import nosocket
    from apps.installer import entry

    def broken() -> bool:
        raise OSError

    monkeypatch.setattr(nosocket, "available", broken)
    assert entry.filter_works() is False
    assert "the filter test failed (OSError)" in capsys.readouterr().err


@pytest.mark.parametrize("set_up", [False, None])
def test_the_code_lines_while_nobody_has_set_brievie_up(set_up: bool | None) -> None:
    """0.9.7: the code is named while it is needed, or when that is not known."""
    text = _text(NO_OWN_CODE, set_up=set_up)
    assert "De installatiecode staat in dit log." in text
    assert "prepare_setup_token --new" in text


def test_no_code_lines_once_brievie_is_set_up() -> None:
    for environ in (ENVIRON, NO_OWN_CODE):
        text = _text(environ, set_up=True)
        assert "installatiecode" not in text.lower()
        assert "BRIEVIE_SETUP_TOKEN" not in text
        assert "Webadres: https://nas.local:8443" in text.splitlines()


def test_an_own_code_is_not_in_the_log_so_the_block_says_to_use_it() -> None:
    own = string.ascii_lowercase[:20]
    text = _text({**NO_OWN_CODE, "BRIEVIE_SETUP_TOKEN": own})
    assert "Gebruik je eigen code uit BRIEVIE_SETUP_TOKEN." in text
    assert "staat in dit log" not in text
    assert own not in text


def test_an_example_code_is_not_used_so_the_code_is_in_the_log() -> None:
    """0.9.7: `brievie.settings` reads an example value as empty and prints a code."""
    text = _text({**NO_OWN_CODE, "BRIEVIE_SETUP_TOKEN": "x" * 20})
    assert "De installatiecode staat in dit log." in text
    assert "openssl rand -hex 12" in text
