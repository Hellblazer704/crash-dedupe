"""Python tracebacks, including chained exceptions."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..trace import ExceptionInfo, Frame, StackTrace

_START = "Traceback (most recent call last):"
_FRAME = re.compile(r'^\s*File "(?P<file>[^"]*)", line (?P<line>\d+)(?:, in (?P<function>.+))?$')
_FINAL = re.compile(r"^(?P<type>[A-Za-z_][\w.]*)(?::\s?(?P<message>.*))?$")
_CHAIN = (
    "During handling of the above exception, another exception occurred:",
    "The above exception was the direct cause of the following exception:",
)


def _one(lines: Sequence[str], i: int) -> tuple[ExceptionInfo, int] | None:
    # Log formatters may prefix every line, so remember how far in the traceback starts.
    indent = lines[i].find(_START)
    if indent < 0:
        return None
    prefix = lines[i][:indent] if not lines[i][:indent].strip() else ""
    frames: list[Frame] = []
    i += 1
    while i < len(lines):
        line = lines[i].removeprefix(prefix)
        frame = _FRAME.match(line)
        if frame:
            frames.append(Frame(frame["function"] or "<module>", frame["file"], int(frame["line"])))
        elif line[:1] not in (" ", "\t"):
            break
        i += 1
    if not frames or i >= len(lines):
        return None
    final = _FINAL.match(lines[i].removeprefix(prefix))
    if final is None:
        return None
    frames.reverse()
    return ExceptionInfo(final["type"], final["message"] or "", tuple(frames)), i + 1


def parse_at(lines: Sequence[str], i: int) -> tuple[StackTrace, int] | None:
    found = _one(lines, i)
    if found is None:
        return None
    exception, i = found
    chain = [exception]
    while True:
        # Between linked tracebacks: the rest of a multi-line message, then blank lines.
        j = i
        while j < len(lines) and j < i + 20 and lines[j].strip() not in _CHAIN:
            if _START in lines[j]:
                return StackTrace("python", tuple(chain)), i
            j += 1
        if j >= len(lines) or lines[j].strip() not in _CHAIN:
            break
        j += 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        following = _one(lines, j) if j < len(lines) else None
        if following is None:
            break
        exception, i = following
        chain.append(exception)
    return StackTrace("python", tuple(chain)), i
