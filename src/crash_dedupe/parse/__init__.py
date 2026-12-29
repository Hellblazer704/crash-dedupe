"""Find and parse stack traces in raw text such as log files."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence

from ..trace import StackTrace
from . import java, javascript, python

# A parser looks at lines[i:]. If a trace starts there it returns the trace and the index of the
# first line after it.
Parser = Callable[[Sequence[str], int], "tuple[StackTrace, int] | None"]

_PARSERS: tuple[Parser, ...] = (python.parse_at, java.parse_at, javascript.parse_at)


class ParseError(ValueError):
    """The text holds no stack trace that we recognise."""


def extract(text: str | Iterable[str]) -> Iterator[StackTrace]:
    """Yield every stack trace found in a log, in order. Other lines are skipped."""
    lines = text.splitlines() if isinstance(text, str) else [line.rstrip("\r\n") for line in text]
    i = 0
    while i < len(lines):
        for parser in _PARSERS:
            found = parser(lines, i)
            if found is not None:
                trace, i = found
                yield trace
                break
        else:
            i += 1


def parse(text: str) -> StackTrace:
    """Parse text holding one stack trace. If it holds several, the first is returned."""
    for trace in extract(text):
        return trace
    raise ParseError("no Python, Java or JavaScript stack trace found")
