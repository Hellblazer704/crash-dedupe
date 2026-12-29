"""A pytest plugin that breaks one line of a package and records the crashes that follow.

FAULT_TARGET is "module:line". The return statement on that line returns None instead. That is how
many real bugs look: the mistake is in one place, and the program falls over somewhere else.

With an empty FAULT_TARGET nothing is broken. That run writes the tests that fail anyway to
FAULT_KNOWN, and later runs leave them out. Their crashes would be blamed on the wrong line.
"""

from __future__ import annotations

import ast
import importlib.abc
import importlib.machinery
import json
import os
import sys
import traceback
from pathlib import Path

MODULE, _, LINE = os.environ["FAULT_TARGET"].partition(":")
PACKAGE = Path(os.environ["FAULT_PACKAGE"]).resolve()
TESTS = Path(os.environ["FAULT_TESTS"]).resolve()
OUT = os.environ["FAULT_OUT"]
KNOWN = Path(os.environ["FAULT_KNOWN"])


class _Break(ast.NodeTransformer):
    def visit_Return(self, node: ast.Return) -> ast.Return:
        if node.lineno == int(LINE):
            node.value = ast.copy_location(ast.Constant(None), node)
        return node


_broken = []


class _Loader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname: str):
        _broken.append(fullname)
        path = self.get_filename(fullname)
        tree = _Break().visit(ast.parse(self.get_data(path)))
        return compile(tree, path, "exec", dont_inherit=True)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname != MODULE:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        spec.loader = _Loader(fullname, spec.origin)
        return spec


sys.meta_path.insert(0, _Finder())

_without_fault = {"passed": 0, "failed": [], "not_loaded": {}}


def pytest_collection_modifyitems(items):
    if MODULE:
        failing = set(json.loads(KNOWN.read_text())["failed"])
        items[:] = [item for item in items if item.nodeid not in failing]


def pytest_collectreport(report):
    if report.failed:
        _without_fault["not_loaded"][report.nodeid] = str(report.longrepr)


def pytest_runtest_logreport(report):
    if report.failed:
        _without_fault["failed"].append(report.nodeid)
    elif report.when == "call" and report.passed:
        _without_fault["passed"] += 1


def pytest_sessionfinish():
    if MODULE in sys.modules and not _broken:
        raise RuntimeError(f"{MODULE} was imported before its fault could be injected")
    if not MODULE:
        KNOWN.write_text(json.dumps(_without_fault, indent=1))


def pytest_exception_interact(node, call, report):
    if not MODULE:
        return
    error = call.excinfo.value
    # Leave out the test runner's own frames. A deployed program doesn't have them.
    entry = error.__traceback__
    while entry and not Path(entry.tb_frame.f_code.co_filename).is_relative_to(TESTS):
        entry = entry.tb_next
    if entry is None:
        return
    files = [Path(f.filename) for f in traceback.extract_tb(entry)]
    # A failed check in a test isn't a crash. Keep errors that were raised past the package.
    inside = [f.is_relative_to(PACKAGE) and not f.is_relative_to(TESTS) for f in files]
    if files[-1].is_relative_to(TESTS) or not any(inside):
        return
    text = "".join(traceback.format_exception(type(error), error, entry, chain=False))
    with open(OUT, "a") as out:
        out.write(json.dumps({"fault": os.environ["FAULT_TARGET"], "trace": text}) + "\n")
