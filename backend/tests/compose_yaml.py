"""A strict reader of the YAML the two-container compose files use, for tests only.

No YAML parser is a dependency (DECISIONS, "Tests without PyYAML"). This reads the small
subset deploy/brievie/*.yml are written in: block mappings and `- item` sequences by
two-space indentation, flow `[...]` and `{...}`, double-quoted and plain scalars, and
comments. Anything else (an anchor, a tag, a block scalar, a single quote, a tab) raises
`ValueError` rather than being guessed. Plain integers and `true`/`false` are typed as YAML
reads them, so `"443"` and `443` stay different.

The CI job `two-oldest` compares both files with Compose's own reader as well.
"""

import re

type Value = str | int | bool | list[Value] | dict[str, Value]

_KEY = re.compile(r"[A-Za-z_][\w.-]*")
_PLAIN_STOP = ",[]{}"
_INT = re.compile(r"-?(0|[1-9]\d*)")


def strip_comment(line: str) -> str:
    """The line without its comment: a `#` at the start or after a space, outside quotes."""
    quoted = False
    for i, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == "#" and not quoted and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    if quoted:
        raise ValueError(f"an open quote: {line!r}")
    return line.rstrip()


def _scalar(text: str) -> Value:
    if not text:
        raise ValueError("an empty value")
    if text[0] in "'&*!|>%@`":
        raise ValueError(f"not in the subset: {text!r}")
    if text in ("true", "false"):
        return text == "true"
    if _INT.fullmatch(text):
        return int(text)
    return text


class _Flow:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def _space(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] == " ":
            self.pos += 1

    def _peek(self) -> str:
        self._space()
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def _expect(self, char: str) -> None:
        if self._peek() != char:
            raise ValueError(f"expected {char!r} at {self.pos} in {self.text!r}")
        self.pos += 1

    def value(self) -> Value:
        char = self._peek()
        if char == "[":
            self.pos += 1
            items: list[Value] = []
            while self._peek() != "]":
                items.append(self.value())
                if self._peek() == ",":
                    self.pos += 1
            self._expect("]")
            return items
        if char == "{":
            self.pos += 1
            mapping: dict[str, Value] = {}
            while self._peek() != "}":
                key = self._plain(stop=_PLAIN_STOP + ":")
                if not isinstance(key, str) or key in mapping:
                    raise ValueError(f"a bad or repeated key {key!r} in {self.text!r}")
                self._expect(":")
                mapping[key] = self.value()
                if self._peek() == ",":
                    self.pos += 1
            self._expect("}")
            return mapping
        if char == '"':
            end = self.text.index('"', self.pos + 1)
            word = self.text[self.pos + 1 : end]
            if "\\" in word:
                raise ValueError(f"an escape is not in the subset: {self.text!r}")
            self.pos = end + 1
            return word
        return self._plain(stop=_PLAIN_STOP)

    def _plain(self, stop: str) -> Value:
        self._space()
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] not in stop:
            # `a: b` ends a key; `host:port` inside a plain scalar does not.
            if self.text[self.pos] == ":" and ":" in stop:
                break
            self.pos += 1
        return _scalar(self.text[start : self.pos].strip())

    def done(self) -> bool:
        return self._peek() == ""


def _inline(text: str) -> Value:
    flow = _Flow(text)
    value = flow.value()
    if not flow.done():
        raise ValueError(f"text after the value: {text!r}")
    return value


def _split_key(text: str) -> tuple[str, str]:
    match = _KEY.match(text)
    if not match or text[match.end() : match.end() + 1] != ":":
        raise ValueError(f"not a `key:` line: {text!r}")
    rest = text[match.end() + 1 :]
    if rest and rest[0] != " ":
        raise ValueError(f"no space after the colon: {text!r}")
    return match.group(0), rest.strip()


def load(text: str) -> dict[str, Value]:
    """The data of a compose file of the subset, as `docker compose` would read its YAML."""
    if "\t" in text:
        raise ValueError("a tab")
    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        line = strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent % 2:
            raise ValueError(f"an odd indentation: {raw!r}")
        lines.append((indent, line.strip()))
    value, end = _block(lines, 0, 0)
    if end != len(lines) or not isinstance(value, dict):
        raise ValueError("the file is not one mapping")
    return value


def _block(lines: list[tuple[int, str]], start: int, indent: int) -> tuple[Value, int]:
    if lines[start][0] != indent:
        raise ValueError(f"unexpected indentation: {lines[start][1]!r}")
    if lines[start][1].startswith("- "):
        items: list[Value] = []
        i = start
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
            items.append(_inline(lines[i][1][2:]))
            i += 1
        return items, i
    mapping: dict[str, Value] = {}
    i = start
    while i < len(lines) and lines[i][0] == indent:
        key, rest = _split_key(lines[i][1])
        if key in mapping:
            raise ValueError(f"a repeated key: {key}")
        i += 1
        if rest:
            mapping[key] = _inline(rest)
        elif i < len(lines) and lines[i][0] > indent:
            mapping[key], i = _block(lines, i, lines[i][0])
        elif i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
            mapping[key], i = _block(lines, i, indent)
        else:
            raise ValueError(f"no value for {key}")
    if i < len(lines) and lines[i][0] > indent:
        raise ValueError(f"unexpected indentation: {lines[i][1]!r}")
    return mapping, i
