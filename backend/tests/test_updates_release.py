"""The release rules of ./brievie update: pure functions, no database, no Django but text."""

import json
from pathlib import Path

import pytest

from apps.common.version import server_version
from apps.updates.release import (
    BUILD_RESERVE_BYTES,
    REASONS,
    Decision,
    Release,
    ReleaseError,
    Version,
    parse_release,
    refusal_message,
    space_needed,
)

ROOT = Path(__file__).resolve().parents[2]


def v(text: str) -> Version:
    return Version.parse(text)


def r(version: str, minimum: str, postgres_major: int = 18) -> Release:
    return Release(v(version), v(minimum), postgres_major)


def release_text(**fields: object) -> str:
    data: dict[str, object] = {
        "format": 1,
        "version": "0.3.0",
        "min_upgrade_from": "0.2.0",
        "postgres_major": 18,
    }
    data.update(fields)
    return json.dumps({key: value for key, value in data.items() if value is not None})


def test_version_order_is_numeric() -> None:
    assert v("0.10.0") > v("0.9.9")
    assert v("1.0.0") > v("0.99.99")
    assert str(v("v1.2.3")) == "1.2.3"
    assert v("v1.2.3") == v("1.2.3")


@pytest.mark.parametrize(
    "text",
    [
        "latest",
        "0.3",
        "v0.3.0-rc.1",
        "0.3.0;rm -rf x",
        "../x",
        " 0.3.0",
        "0.3.0\n",
        "01.2.3",
        "",
        "V0.3.0",
        "0.3.0.0",
        "12345.0.0",
        "٣.0.0",
    ],
)
def test_malformed_versions_are_refused(text: str) -> None:
    with pytest.raises(ReleaseError) as caught:
        Version.parse(text)
    assert caught.value.code == "version_invalid"


def test_parse_release_accepts_the_committed_file() -> None:
    release = parse_release((ROOT / "deploy" / "release.json").read_text())
    assert release.version == v(server_version())
    assert release.min_upgrade_from <= release.version


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (release_text(format=2), "release_format_unknown"),
        (release_text(format=True), "release_format_unknown"),
        (release_text(format="1"), "release_format_unknown"),
        (release_text(format=None), "release_invalid"),
        (release_text(postgres_major=None), "release_invalid"),
        (release_text(extra="x"), "release_invalid"),
        (release_text(min_upgrade_from="0.4.0"), "release_invalid"),
        (release_text(postgres_major="18"), "release_invalid"),
        (release_text(postgres_major=True), "release_invalid"),
        (release_text(postgres_major=9), "release_invalid"),
        (release_text(version="latest"), "release_invalid"),
        (release_text(version=3), "release_invalid"),
        ("[]", "release_invalid"),
        ("not json", "release_invalid"),
    ],
)
def test_parse_release_refuses(text: str, code: str) -> None:
    with pytest.raises(ReleaseError) as caught:
        parse_release(text)
    assert caught.value.code == code


def test_space_needed() -> None:
    assert space_needed(documents_bytes=10, database_bytes=5, fallback=True) == (
        BUILD_RESERVE_BYTES + 15
    )
    assert space_needed(documents_bytes=10, database_bytes=5, fallback=False) == (
        BUILD_RESERVE_BYTES
    )


def test_every_refusal_has_a_dutch_sentence_that_says_nothing_changed() -> None:
    for code in REASONS:
        message = refusal_message(
            Decision("refused", code, go_first=v("0.3.1")),
            installed=v("0.2.0"),
            target=v("0.4.0"),
            postgres_major=18,
        )
        assert message.endswith("Er is niets veranderd."), code


def test_no_sentence_names_the_removed_wrapper() -> None:
    """0.7.0 removed ./brievie and `./brievie update` (Task 11, final review I4 cut 1)."""
    for code, sentence in REASONS.items():
        assert "./brievie" not in str(sentence), code


def test_jump_too_large_names_a_step_the_person_can_take() -> None:
    """Final review M16: from 0.5.x the step is 0.6.0, whose image refuses the one-container
    file; the sentence sends the person to that version's own file and instructions."""
    message = refusal_message(
        Decision("refused", "jump_too_large", v("0.6.0")),
        installed=v("0.5.0"),
        target=v("0.7.0"),
        postgres_major=18,
    )
    assert message == (
        "Van versie 0.5.0 kun je niet in één keer naar 0.7.0. Werk eerst bij naar versie "
        "0.6.0, met het compose-bestand en de uitleg van versie 0.6.0. Start daarna versie "
        "0.7.0. Er is niets veranderd."
    )
    assert "Zet eerst versie" not in message
