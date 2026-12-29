"""Collect crashes whose cause is known, by injecting faults into real packages.

    pip install -r evaluation/faults/requirements.txt
    python evaluation/faults/collect.py data/faults

For each package: pick return statements at random, break one at a time, run the package's own
test suite and keep the tracebacks. The injected line is the true bug behind each of them.

Tests that fail without a fault are found first and left out. If a package's tests can't be loaded
because a module is missing, this stops, since the crashes would be too few without a word.

The packages in TEST are never trained on.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import random
import subprocess
import sys
import tarfile
import tempfile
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


def run(root: Path, package: Path, tests: Path, target: str, out: Path, known: Path) -> str:
    """Run the tests with one fault, or with none if the target is empty."""
    env = {
        **os.environ,
        "PYTHONPATH": f"{HERE}:{package.parent}",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "FAULT_TARGET": target,
        "FAULT_PACKAGE": str(package),
        "FAULT_TESTS": str(tests),
        "FAULT_OUT": str(out),
        "FAULT_KNOWN": str(known),
    }
    # The plugin comes before pytest itself. Some packages name their own classes in their pytest
    # settings, so pytest imports them before any plugin, and the fault would come too late.
    start = "import sys, plugin, pytest; sys.exit(pytest.main(sys.argv[1:]))"
    command = [sys.executable, "-c", start, "-q", "-p", "plugin", "-p", "no:cacheprovider"]
    command += ["--tb=no", "-W", "ignore", str(tests), "--continue-on-collection-errors"]
    # Werkzeug's tests with this mark start real servers and wait for them without a limit.
    command += ["-m", "not dev_server"]
    if target:
        command.append("--maxfail=40")
    # A fault can cause an endless loop. Keep what was recorded before it. The limit is far above
    # what any package needs, so that a slow machine doesn't change the result.
    try:
        done = subprocess.run(
            command, cwd=root, env=env, capture_output=True, text=True, timeout=180
        )
    except subprocess.TimeoutExpired:
        return "stopped after 180 seconds"
    output = done.stdout + done.stderr
    if "before its fault could be injected" in output:
        raise RuntimeError(output[-1000:])
    return output


def without_fault(name: str, root: Path, package: Path, tests: Path, known: Path) -> str:
    known.unlink(missing_ok=True)
    output = run(root, package, tests, "", known, known)
    if not known.exists():
        raise SystemExit(f"{name}: its tests can't run\n{output[-3000:]}")
    result = json.loads(known.read_text())
    missing = [e for e in result["not_loaded"].values() if "ModuleNotFoundError" in e]
    if missing or not result["passed"]:
        raise SystemExit(f"{name}: its tests can't run\n" + "\n".join(missing)[-3000:])
    return (
        f"{result['passed']} tests pass without a fault, {len(result['failed'])} fail and are "
        f"left out, {len(result['not_loaded'])} files can't be loaded"
    )


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    names = sys.argv[2:] or list(PACKAGES)
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        version, package, tests = PACKAGES[name]
        root = fetch(folder, name, version)
        places = root, root / package, root / tests
        known = folder / f"{name}.without_fault.json"
        print(f"{name}: {without_fault(name, *places, known)}", flush=True)
        chosen = targets(root / package)
        chosen = random.Random(0).sample(chosen, min(FAULTS, len(chosen)))
        with tempfile.TemporaryDirectory() as temporary:
            parts = [Path(temporary) / str(i) for i in range(len(chosen))]
            with ThreadPoolExecutor(os.cpu_count()) as threads:
                jobs = [
                    threads.submit(run, *places, target, part, known)
                    for target, part in zip(chosen, parts, strict=True)
                ]
            stopped = sum(job.result().startswith("stopped") for job in jobs)
            text = "".join(part.read_text() for part in parts if part.exists())
        (folder / f"{name}.jsonl").write_text(text)
        print(
            f"{name}: {len(text.splitlines())} crashes from {len(chosen)} faults, "
            f"{stopped} runs stopped at the time limit",
            flush=True,
        )


if __name__ == "__main__":
    main()
