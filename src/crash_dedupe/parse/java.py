"""Java, Kotlin and Scala stack traces."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..trace import ExceptionInfo, Frame, StackTrace

# "at java.base/java.util.List.get(List.java:12)". There is never a space before the bracket,
# which is what tells these lines apart from V8's "at fn (file.js:1:2)". A slash also occurs in
# the names of lambda classes, "a.B$$Lambda$2/110027.run", and there it is part of the name.
_FRAME = re.compile(r"^\s*at\s+(?:[\w.\-@]*/)*(?P<function>[^\s()]+)\((?P<where>[^()]*)\)")
_WHERE = re.compile(r"^(?P<file>[^:]+)(?::(?P<line>\d+))?$")
_TYPE = r"(?:[A-Za-z_]\w*\.)+[A-Za-z_$][\w$]*"
# Logging prefixes and `Exception in thread "main"` may come before the type.
_HEADER = re.compile(rf"(?:^|[\s\]:>\"])(?P<type>{_TYPE})(?::\s?(?P<message>.*))?$")
_NESTED = re.compile(
    rf"^\s*(?P<kind>Caused by|Suppressed):\s+(?P<type>{_TYPE}|\w+)(?::\s?(?P<message>.*))?$"
)
_MORE = re.compile(r"^\s*\.\.\. \d+ (?:more|common frames omitted)")

_MAX_MESSAGE_LINES = 20


def _frames(lines: Sequence[str], i: int) -> tuple[list[Frame], int]:
    frames: list[Frame] = []
    while i < len(lines):
        match = _FRAME.match(lines[i])
        if match:
            where = _WHERE.match(match["where"])
            known = where is not None and match["where"] not in ("Unknown Source", "Native Method")
            frames.append(
                Frame(
                    match["function"],
                    where["file"] if known and where else None,
                    int(where["line"]) if known and where and where["line"] else None,
                )
            )
        elif not _MORE.match(lines[i]):
            break
        i += 1
    return frames, i


def _find_frames(lines: Sequence[str], i: int) -> int | None:
    """Skip the rest of a multi-line message. Returns where the frames start."""
    for j in range(i, min(i + _MAX_MESSAGE_LINES, len(lines))):
        if _FRAME.match(lines[j]):
            return j
        if _NESTED.match(lines[j]) or (j > i and _HEADER.search(lines[j])):
            return None
    return None


def parse_at(lines: Sequence[str], i: int) -> tuple[StackTrace, int] | None:
    header = _HEADER.search(lines[i])
    if header is None or _FRAME.match(lines[i]) or _NESTED.match(lines[i]):
        return None
    start = _find_frames(lines, i + 1)
    if start is None:
        return None
    message = "\n".join([header["message"] or "", *lines[i + 1 : start]]).strip()
    frames, i = _frames(lines, start)
    chain = [ExceptionInfo(header["type"], message, tuple(frames))]
    while i < len(lines) and (nested := _NESTED.match(lines[i])):
        start_or_none = _find_frames(lines, i + 1)
        if start_or_none is None:
            break
        first_message = nested["message"] or ""
        message = "\n".join([first_message, *lines[i + 1 : start_or_none]]).strip()
        frames, i = _frames(lines, start_or_none)
        # A suppressed exception happened during clean-up. It isn't why the program failed.
        if nested["kind"] == "Caused by":
            chain.append(ExceptionInfo(nested["type"], message, tuple(frames)))
    return StackTrace("java", tuple(reversed(chain))), i
