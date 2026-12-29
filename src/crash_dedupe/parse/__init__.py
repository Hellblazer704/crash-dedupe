"""Find and parse stack traces in raw text such as log files."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence

from ..trace import StackTrace
from . import java, javascript, python

# A parser looks at lines[i:]. If a trace starts there it returns the trace and the index of the
# first line after it.
Parser = Callable[[Sequence[str], int], "tuple[StackTrace, int] | None"]

_PARSERS: tuple[Parser, ...] = (python.parse_at, java.parse_at, javascript.parse_at)

# What `docker compose logs` and `kubectl logs --prefix` put before every line, and the time that
# both add with --timestamps. A name alone at the start of a line is never enough: indented text,
# such as the source code in a Python traceback, doesn't match.
_SOURCE = re.compile(r"^(?P<name>[\w][\w.\-]* *\||\[pod/[^\]\s]+\])(?: |$)")
_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d) ")


# Compose colours its prefixes, and Python 3.13 colours whole tracebacks when it has a terminal.
_COLOR = re.compile(r"\x1b\[[\d;]*m")


class ParseError(ValueError):
    """The text holds no stack trace that we recognise."""


def _by_source(lines: list[str]) -> list[tuple[list[int], list[str]]]:
    """Take prefixes off, and separate containers whose lines are mixed.

    Returns, for each source, the original line numbers and the text of its lines.
    """
    lines = [_COLOR.sub("", line) if "\x1b" in line else line for line in lines]
    names = [m["name"] if (m := _SOURCE.match(line)) else "" for line in lines]
    seen: dict[str, int] = defaultdict(int)
    for name in names:
        seen[name] += 1
    sources: dict[str, tuple[list[int], list[str]]] = defaultdict(lambda: ([], []))
    for i, (name, line) in enumerate(zip(names, lines, strict=True)):
        # No trace fits on one line. A single "a | b" is more likely part of a message.
        if name and seen[name] > 1:
            line = _SOURCE.sub("", line, count=1)
        else:
            name = ""
        numbers, texts = sources[name]
        numbers.append(i)
        texts.append(_TIME.sub("", line, count=1))
    return list(sources.values())


def _find(lines: Sequence[str]) -> Iterator[tuple[int, StackTrace]]:
    i = 0
    while i < len(lines):
        for parser in _PARSERS:
            found = parser(lines, i)
            if found is not None:
                yield i, found[0]
                i = found[1]
                break
        else:
            i += 1


def extract(text: str | Iterable[str]) -> Iterator[StackTrace]:
    """Yield every stack trace found in a log, in order. Other lines are skipped."""
    lines = text.splitlines() if isinstance(text, str) else [line.rstrip("\r\n") for line in text]
    found = [(numbers[i], t) for numbers, texts in _by_source(lines) for i, t in _find(texts)]
    for _, trace in sorted(found, key=lambda item: item[0]):
        yield trace


def parse(text: str) -> StackTrace:
    """Parse text holding one stack trace. If it holds several, the first is returned."""
    for trace in extract(text):
        return trace
    raise ParseError("no Python, Java or JavaScript stack trace found")
