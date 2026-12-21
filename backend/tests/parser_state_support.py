"""The parser's state files as the real check reads them, under `tmp_path`: the built-in
parser's word, and the parser container's mount and word (review of PR #180, B-2)."""

import os
from pathlib import Path

import pytest

from apps import parser
from apps.common import ids
from apps.parser import client


class ParserFiles:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.state = tmp_path / "parser-state"
        self.external = tmp_path / "parser-io"
        monkeypatch.setattr(parser, "STATE", str(self.state))
        monkeypatch.setattr(parser, "EXTERNAL", str(self.external))
        monkeypatch.setattr(parser, "EXTERNAL_STATE", str(self.external / "state"))
        # The files are this test's own: they count as the parser's and the container's.
        monkeypatch.setattr(ids, "PARSER", os.getuid())
        monkeypatch.setattr(client, "EXTERNAL_UID", os.getuid())
        monkeypatch.setenv("BRIEVIE_LAYOUT", "one")

    def builtin(self, word: str, *, age: float = 0.0) -> None:
        self.state.write_text(f"{word}\n")
        if age:
            when = self.state.stat().st_mtime - age
            os.utime(self.state, (when, when))

    def container(self, word: str) -> None:
        self.external.mkdir(exist_ok=True)
        (self.external / "state").write_text(f"{word}\n")
