"""The `crash-dedupe` command."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
from collections.abc import Iterator, Sequence
from dataclasses import asdict
from typing import Any, TextIO

from . import __version__
from .grouper import Group, Grouper
from .matcher import decide
from .model import load_scorer
from .normalize import signature
from .parse import ParseError, extract, parse
from .similarity import FrameStats
from .trace import StackTrace


def _open(path: str) -> TextIO:
    if path == "-":
        return sys.stdin
    return open(path, encoding="utf-8", errors="replace")


def _read(paths: Sequence[str]) -> Iterator[StackTrace]:
    for path in paths:
        with _open(path) as file:
            yield from extract(file)


def _summary(group: Group) -> dict[str, Any]:
    main = max(group.variants, key=lambda v: v.count)
    return {
        "group": group.id,
        "count": group.count,
        "similar_to": group.similar_to,
        "similarity": group.similarity,
        "type": main.signature.types[0],
        "message": main.signature.message,
        "frames": list(main.signature.frames[:10]),
        "variants": [
            {
                "fingerprint": v.signature.fingerprint,
                "count": v.count,
                "score": v.decision.score if v.decision else None,
                "shared_frames": [asdict(s) for s in v.decision.shared] if v.decision else [],
            }
            for v in group.variants
        ],
    }


def _group(args: argparse.Namespace) -> int:
    grouper = Grouper(load_scorer(args.scorer, attach=args.threshold))
    total = 0
    for trace in _read(args.files or ["-"]):
        grouper.add(trace)
        total += 1
    groups = sorted(grouper.groups, key=lambda g: (-g.count, g.id))
    if args.json:
        json.dump([_summary(g) for g in groups], sys.stdout, indent=2)
        print()
        return 0
    if not total:
        print("No Python, Java or JavaScript stack traces found.", file=sys.stderr)
        return 1
    variants = sum(len(g.variants) for g in groups)
    print(f"{total} stack traces, {variants} distinct, {len(groups)} bugs\n")
    for g in groups[: args.top]:
        main = max(g.variants, key=lambda v: v.count)
        text = f": {main.signature.message}" if main.signature.message else ""
        print(f"#{g.id:<4}{g.count:>5}x  {main.signature.types[0]}{text}"[:110])
        if main.signature.frames:
            print(f"             at {main.signature.frames[0]}")
        if g.similar_to:
            print(f"             maybe the same bug as #{g.similar_to}, score {g.similarity:.2f}")
        merged = [v for v in g.variants if v.decision]
        if merged and not args.explain:
            print(f"             {len(g.variants)} variants (use --explain to see why)")
        for v in merged if args.explain else ():
            assert v.decision is not None
            print(f"             + {v.count}x variant, score {v.decision.score:.2f}, shares")
            for s in v.decision.shared[:4]:
                print(f"                 {s.weight:>4.0%}  {s.frame}")
    if len(groups) > args.top:
        print(f"\n{len(groups) - args.top} more, use --top to see them")
    return 0


def _compare(args: argparse.Namespace) -> int:
    traces = []
    for path in (args.first, args.second):
        with _open(path) as file:
            traces.append(signature(parse(file.read())))
    decision = decide(traces[0], [traces[1]], FrameStats(), load_scorer(args.scorer))
    verdict = {"attach": "same bug", "suggest": "maybe the same bug", "new": "different bugs"}
    if traces[0].fingerprint == traces[1].fingerprint:
        print("identical after normalisation")
        return 0
    print(f"{verdict[decision.kind]}, score {decision.score:.2f}")
    for s in decision.shared:
        print(f"  {s.weight:>4.0%}  {s.frame}")
    return 0 if decision.kind == "attach" else 1


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .service.api import create_app

    uvicorn.run(create_app(), host=args.host, port=args.port)
    return 0


def _worker(args: argparse.Namespace) -> int:
    from redis import Redis

    from .service.config import settings
    from .service.db import migrate, open_pool
    from .service.queue import Queue
    from .service.worker import Worker

    config = settings()
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    redis = Redis.from_url(config.redis_url, decode_responses=True)
    with open_pool(config.database_url, 2) as pool:
        migrate(pool)
        Worker(
            pool,
            Queue(redis, config.stream, config.max_backlog),
            load_scorer(config.scorer),
            consumer=config.consumer,
            batch_size=config.batch_size,
            claim_after_ms=config.claim_after_ms,
            max_deliveries=config.max_deliveries,
        ).run(stop)
    redis.close()
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="crash-dedupe", description="Group stack traces into distinct bugs."
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-v", "--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)

    group = commands.add_parser("group", help="group the traces found in log files")
    group.add_argument("files", nargs="*", help="log files, or - for standard input")
    group.add_argument("--scorer", choices=("auto", "tracesim", "model"), default="auto")
    group.add_argument("--threshold", type=float, help="merge at or above this score (0 to 1)")
    group.add_argument("--explain", action="store_true", help="show the frames behind each merge")
    group.add_argument("--json", action="store_true")
    group.add_argument("--top", type=int, default=20)
    group.set_defaults(run=_group)

    compare = commands.add_parser("compare", help="compare two traces and show what they share")
    compare.add_argument("first")
    compare.add_argument("second")
    compare.add_argument("--scorer", choices=("auto", "tracesim", "model"), default="auto")
    compare.set_defaults(run=_compare)

    serve = commands.add_parser("serve", help="run the HTTP API and web page")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(run=_serve)

    worker = commands.add_parser("worker", help="run a queue worker")
    worker.set_defaults(run=_worker)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        code = args.run(args)
    except (OSError, ParseError) as error:
        print(f"crash-dedupe: {error}", file=sys.stderr)
        code = 2
    except BrokenPipeError:
        code = 0
    sys.exit(code)
