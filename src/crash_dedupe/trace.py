"""The parsed form of a stack trace, shared by every other module."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Frame:
    """One call. `function` is qualified where the language gives us that (Java)."""

    function: str
    file: str | None = None
    line: int | None = None


@dataclass(frozen=True, slots=True)
class ExceptionInfo:
    """One exception in a chain. `frames` runs from the failing call outwards."""

    type: str
    message: str = ""
    frames: tuple[Frame, ...] = ()


@dataclass(frozen=True, slots=True)
class StackTrace:
    """A chain of exceptions, root cause first.

    Languages print chains in different orders (Python prints the root cause first, Java prints
    it last). Parsers put them in one order so that nothing downstream has to know.
    """

    language: str
    exceptions: tuple[ExceptionInfo, ...]

    @property
    def root(self) -> ExceptionInfo:
        return self.exceptions[0]

    def frames(self) -> Iterator[Frame]:
        for exception in self.exceptions:
            yield from exception.frames
