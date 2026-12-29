"""JavaScript stack traces from V8 (Node, Chrome) and from Firefox and Safari."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..trace import ExceptionInfo, Frame, StackTrace

_V8 = re.compile(
    r"^\s*at (?:(?P<function>.+?) \()?(?P<file>[^()]*?)(?::(?P<line>\d+))?(?::\d+)?\)?$"
)
_V8_LOCATION = re.compile(r":\d+:\d+\)?$|\((?:native|<anonymous>|index \d+)\)$")
_GECKO = re.compile(r"^\s*(?P<function>[^@\s]*)@(?P<file>\S+?):(?P<line>\d+)(?::\d+)?$")
_HEADER = re.compile(
    r"(?:^|\s)(?:Uncaught )?(?:\(in promise\) )?"
    r"(?P<type>(?:[A-Za-z_$][\w$.]*)?(?:Error|Exception|Warning))"
    r"(?: \[[\w]+\])?(?::\s?(?P<message>.*))?$"
)
_CAUSE = re.compile(r"^\s*\[cause\]: (?P<rest>.*)$")
_CALL_PREFIX = re.compile(r"^(?:async |new )+")
_ALIAS = re.compile(r" \[as [^\]]+\]$")


def _frame(line: str) -> Frame | None:
    # Node prints " {" after the last frame when the error has more fields, such as a cause.
    line = line.removesuffix(" {")
    match = _V8.match(line) if _V8_LOCATION.search(line) else None
    match = match or _GECKO.match(line)
    if match is None:
        return None
    function = _ALIAS.sub("", _CALL_PREFIX.sub("", match["function"] or "")) or "<anonymous>"
    number = match["line"]
    return Frame(function, match["file"].removeprefix("async "), int(number) if number else None)


def parse_at(lines: Sequence[str], i: int) -> tuple[StackTrace, int] | None:
    header = _HEADER.search(lines[i])
    if header is None:
        return None
    chain: list[ExceptionInfo] = []
    while header is not None:
        start = i + 1
        while start < len(lines) and start < i + 10 and _frame(lines[start]) is None:
            if _HEADER.search(lines[start]):
                break
            start += 1
        frames: list[Frame] = []
        end = start
        while end < len(lines) and (frame := _frame(lines[end])) is not None:
            frames.append(frame)
            end += 1
        if not frames:
            break
        message = "\n".join([header["message"] or "", *lines[i + 1 : start]]).strip()
        chain.append(ExceptionInfo(header["type"], message, tuple(frames)))
        i = end
        cause = _CAUSE.match(lines[i]) if i < len(lines) else None
        header = _HEADER.search(cause["rest"]) if cause else None
    if not chain:
        return None
    return StackTrace("javascript", tuple(reversed(chain))), i
