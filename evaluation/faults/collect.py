"""Collect crashes whose cause is known, by injecting faults into real packages.

    python evaluation/faults/collect.py data/faults

For each package: pick return statements at random, break one at a time, run the package's own
test suite and keep the tracebacks. The injected line is the true bug behind each of them.

The packages in TEST are never trained on.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import random
import subprocess
import sys
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# name: (version, package folder in the source archive, tests folder)
TEST = {
    "jinja2": ("3.1.6", "src/jinja2", "tests"),
    "networkx": ("3.4.2", "networkx", "networkx/algorithms/tests"),
    "sqlparse": ("0.5.3", "sqlparse", "tests"),
    "werkzeug": ("3.1.3", "src/werkzeug", "tests"),
}
TRAIN = {
    "babel": ("2.16.0", "babel", "tests"),
    "click": ("8.1.8", "src/click", "tests"),
    "h11": ("0.14.0", "h11", "h11/tests"),
    "jsonschema": ("4.23.0", "jsonschema", "jsonschema/tests"),
    "lark": ("1.2.2", "lark", "tests"),
    "markdown": ("3.7", "markdown", "tests"),
    "marshmallow": ("3.26.1", "src/marshmallow", "tests"),
    "mistune": ("3.0.2", "src/mistune", "tests"),
    "parso": ("0.8.4", "parso", "test"),
    "pyparsing": ("3.2.0", "pyparsing", "tests"),
    "tomlkit": ("0.13.2", "tomlkit", "tests"),
    "toolz": ("1.0.0", "toolz", "toolz/tests"),
}
PACKAGES = {**TRAIN, **TEST}
FAULTS = 60
HERE = Path(__file__).resolve().parent


def fetch(folder: Path, name: str, version: str) -> Path:
    """Download and unpack a source archive from PyPI, after checking its hash."""
    target = folder / f"{name}-{version}"
    if not target.exists():
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json") as reply:
            files = json.load(reply)["urls"]
        source = next(f for f in files if f["packagetype"] == "sdist")
        with urllib.request.urlopen(source["url"]) as reply:
            archive = reply.read()
        if hashlib.sha256(archive).hexdigest() != source["digests"]["sha256"]:
            raise SystemExit(f"{name}: wrong checksum")
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(folder, filter="data")
    return target


def targets(package: Path) -> list[str]:
    """Every return statement that returns something other than a constant."""
    found = []
    for path in sorted(package.rglob("*.py")):
        if "tests" in path.parts or path.name == "conftest.py":
            continue
        module = ".".join(path.relative_to(package.parent).with_suffix("").parts)
        module = module.removesuffix(".__init__")
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Return) and not isinstance(node.value, ast.Constant | None):
                found.append(f"{module}:{node.lineno}")
    return found


def run(root: Path, package: Path, tests: Path, target: str, out: Path) -> None:
    env = {
        **os.environ,
        "PYTHONPATH": f"{HERE}:{package.parent}",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "FAULT_TARGET": target,
        "FAULT_PACKAGE": str(package),
        "FAULT_TESTS": str(tests),
        "FAULT_OUT": str(out),
    }
    command = [sys.executable, "-m", "pytest", "-q", "-x", "--maxfail=40", "-p", "plugin"]
    command += ["-p", "no:cacheprovider", "--tb=no", "-W", "ignore", str(tests)]
    # Werkzeug's tests with this mark start real servers and wait for them without a limit.
    command += ["-m", "not dev_server", "--continue-on-collection-errors"]
    # A fault can cause an endless loop. Keep what was recorded before it.
    with contextlib.suppress(subprocess.TimeoutExpired):
        subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=30)


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    names = sys.argv[2:] or list(PACKAGES)
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        version, package, tests = PACKAGES[name]
        root = fetch(folder, name, version)
        out = folder / f"{name}.jsonl"
        out.unlink(missing_ok=True)
        chosen = targets(root / package)
        chosen = random.Random(0).sample(chosen, min(FAULTS, len(chosen)))
        with ThreadPoolExecutor(os.cpu_count()) as threads:
            for target in chosen:
                threads.submit(run, root, root / package, root / tests, target, out)
        count = sum(1 for _ in out.open()) if out.exists() else 0
        print(f"{name}: {count} crashes from {len(chosen)} faults", flush=True)


if __name__ == "__main__":
    main()
