"""Load the public NetBeans bug reports as stack traces labelled with the bug they belong to.

The figshare record states no licence, so this repository holds a download command and no data:

    python evaluation/netbeans.py data/
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from crash_dedupe import ExceptionInfo, Frame, StackTrace

URL = "https://ndownloader.figshare.com/files/26653739"
MD5 = "81667c76b723631bf348067e25413a74"
RAW = "netbeans_stacktraces.json"
COMPACT = "netbeans.jsonl.gz"

# Log text is sometimes glued to the front of the type, as in "2001java.lang.Error".
_TYPE = re.compile(r"(?:[a-z_]\w*\.)*[A-Z][\w$]*$")


@dataclass(frozen=True, slots=True)
class Report:
    id: int
    bug: int
    """The first report of this bug. Reports with the same value are duplicates."""
    created: float
    traces: tuple[StackTrace, ...]
    """A report often holds a pasted log, so there can be more than one trace."""


def download(folder: Path) -> None:
    raw = folder / RAW
    if not raw.exists():
        folder.mkdir(parents=True, exist_ok=True)
        print(f"downloading 1.2 GB to {raw}")
        part = raw.with_suffix(".part")
        urllib.request.urlretrieve(URL, part)
        part.rename(raw)
    digest = hashlib.md5()
    with raw.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != MD5:
        raise SystemExit(f"{raw} has the wrong checksum. Delete it and try again.")


def compact(folder: Path) -> None:
    """Keep only the fields we use: 1.2 GB becomes a file that loads in seconds."""
    records = json.loads((folder / RAW).read_bytes())
    parent = {r["bug_id"]: r["dup_id"] for r in records if r["dup_id"] is not None}

    def original(bug: int) -> int:
        seen = {bug}
        while (up := parent.get(bug)) is not None and up not in seen:
            seen.add(up)
            bug = up
        return bug

    with gzip.open(folder / COMPACT, "wt") as out:
        for r in records:
            traces = [
                [
                    m[0] if (m := _TYPE.search(t["exception"] or "")) else (t["exception"] or ""),
                    (t["message"] or "")[:300],
                    [f["function"] for f in t["frames"]],
                ]
                for t in r["stacktrace"]
                if t["frames"]
            ]
            if traces:
                row = [r["bug_id"], original(r["bug_id"]), r["creation_ts"], traces]
                out.write(json.dumps(row) + "\n")


def load(folder: Path) -> Iterator[Report]:
    with gzip.open(folder / COMPACT, "rt") as lines:
        for line in lines:
            key, bug, created, traces = json.loads(line)
            yield Report(
                key,
                bug,
                created,
                tuple(
                    StackTrace(
                        "java", (ExceptionInfo(kind, message, tuple(map(Frame, functions))),)
                    )
                    for kind, message, functions in traces
                ),
            )


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
    download(target)
    compact(target)
