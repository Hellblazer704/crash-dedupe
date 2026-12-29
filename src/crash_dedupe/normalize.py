"""Reduce a stack trace to the parts that stay the same each time one bug happens.

Line numbers, compiler-generated names, bundle hashes and install paths differ between builds and
machines. They are removed here, once, so that fingerprints, similarity and the learned model all
see the same thing.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .trace import Frame, StackTrace

# Bump this when a change below would give an old trace a new fingerprint.
FINGERPRINT_VERSION = 1

_JAVA_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\$\$Lambda.*?(?=\.[^.]*$)"), "$$Lambda"),
    (re.compile(r"\$\$(?:EnhancerBy|FastClassBy)\w+\$\$[0-9a-f]+"), "$$Proxy"),
    (re.compile(r"\$\$SpringCGLIB\$\$\d+"), "$$Proxy"),
    (re.compile(r"\$Proxy\d+"), "$Proxy"),
    (re.compile(r"(Generated(?:Method|Constructor)Accessor)\d+"), r"\1"),
    (re.compile(r"\blambda\$(\w+)\$\d+"), r"lambda$\1"),
    # Anonymous classes and synthetic accessors are numbered in source order.
    (re.compile(r"\$\d+"), "$#"),
)
# How reflection reaches a method changes with the JDK version and with how warm the JVM is.
_JAVA_REFLECTION = re.compile(
    r"^(?:sun\.reflect\.|jdk\.internal\.reflect\.|java\.lang\.reflect\.Method\.invoke)"
)
_PYTHON_ROOT = re.compile(r"^.*(?:site-packages|dist-packages)/|^.*?lib/python\d(?:\.\d+)?/")
_BUNDLE_HASH = re.compile(r"[.\-_](?=[0-9a-f]*\d)[0-9a-f]{6,}(?=\.)", re.IGNORECASE)
_RELEASE_FOLDER = re.compile(r"-v?\d+(?:\.\d+)+(?=/)")
_URL = re.compile(r"^(?:[a-z][a-z+.\-]*://[^/]*/|file://|webpack:/+)", re.IGNORECASE)

_VOLATILE_TEXT: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.IGNORECASE), "<uuid>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.IGNORECASE), "<hex>"),
    (re.compile(r"@[0-9a-f]{5,8}\b"), "@<id>"),
    (re.compile(r"\d+"), "<n>"),
)


@dataclass(frozen=True, slots=True)
class Signature:
    """What two reports of the same failure have in common, and what the matchers compare."""

    types: tuple[str, ...]
    """Exception types, root cause first."""
    frames: tuple[str, ...]
    """Normalised frame keys, starting at the failing call of the root cause."""
    message: str
    """The root cause's message without numbers, addresses and ids."""

    @property
    def fingerprint(self) -> str:
        # Without frames the message is all there is to tell two errors apart.
        parts = [str(FINGERPRINT_VERSION), *self.types, "", *(self.frames or (self.message,))]
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]


def _tail(path: str, parts: int) -> str:
    return "/".join(path.split("/")[-parts:])


def frame_key(frame: Frame, language: str) -> str | None:
    """A name for the called function that survives rebuilds. None if the frame is noise."""
    if language == "java":
        name = frame.function
        if _JAVA_REFLECTION.match(name):
            return None
        for pattern, replacement in _JAVA_REWRITES:
            name = pattern.sub(replacement, name)
        return name
    path = (frame.file or "").replace("\\", "/")
    if language == "python":
        library = _PYTHON_ROOT.sub("", path)
        # Outside a library the install root is unknown, so keep only the end of the path.
        path = library if library != path else _tail(path, 2)
    else:
        path = _URL.sub("", path).split("?")[0]
        if "node_modules/" in path:
            path = path.rsplit("node_modules/", 1)[1]
        elif not path.startswith("node:"):
            path = _tail(path, 2)
        path = _BUNDLE_HASH.sub("", path)
    path = _RELEASE_FOLDER.sub("", path)
    return f"{path}:{frame.function}" if path else frame.function


def collapse_recursion(keys: Sequence[str], max_period: int = 8) -> list[str]:
    """Keep one copy of a run that repeats, so recursion depth doesn't change the result."""
    out: list[str] = []
    for key in keys:
        out.append(key)
        for period in range(1, max_period + 1):
            if len(out) >= 2 * period and out[-period:] == out[-2 * period : -period]:
                del out[-period:]
                break
    return out


def normalize_message(message: str, limit: int = 200) -> str:
    text = message.strip().split("\n", 1)[0][: 2 * limit]
    for pattern, replacement in _VOLATILE_TEXT:
        text = pattern.sub(replacement, text)
    return text[:limit]


def signature(trace: StackTrace, max_frames: int = 200) -> Signature:
    keys = [k for f in trace.frames() if (k := frame_key(f, trace.language)) is not None]
    return Signature(
        types=tuple(e.type for e in trace.exceptions),
        frames=tuple(collapse_recursion(keys)[:max_frames]),
        message=normalize_message(trace.root.message),
    )
