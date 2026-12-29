import json

import pytest

from conftest import CHECKOUT, SEARCH, java
from crash_dedupe import parse
from crash_dedupe.cli import main
from crash_dedupe.grouper import Grouper


def run(capsys, *args):
    with pytest.raises(SystemExit) as stop:
        main(args)
    out = capsys.readouterr()
    return stop.value.code, out.out, out.err


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "app.log"
    traces = [java(*CHECKOUT), java(*CHECKOUT, "com.shop.Main.run"), java(*SEARCH)]
    path.write_text("\nstarted\n".join([*traces, traces[0]]) + "\n")
    return str(path)


def test_group_a_log(capsys, log):
    code, out, _ = run(capsys, "group", "--scorer", "tracesim", "--explain", log)
    assert code == 0
    assert "4 stack traces, 3 distinct, 2 bugs" in out
    assert "3x  java.lang.IllegalStateException: x" in out
    assert "com.shop.Checkout.total" in out


def test_group_as_json(capsys, log):
    _, out, _ = run(capsys, "group", "--scorer", "tracesim", "--json", log)
    groups = json.loads(out)
    assert [g["count"] for g in groups] == [3, 1]
    assert groups[0]["variants"][1]["shared_frames"]


def test_nothing_to_group(capsys, tmp_path):
    (tmp_path / "x").write_text("all good\n")
    code, _, err = run(capsys, "group", str(tmp_path / "x"))
    assert code == 1 and "No Python" in err
    code, _, err = run(capsys, "group", str(tmp_path / "missing"))
    assert code == 2 and "missing" in err


def test_compare(capsys, tmp_path):
    for name, frames in {"a": CHECKOUT, "b": [*CHECKOUT, "com.shop.Main.run"], "c": SEARCH}.items():
        (tmp_path / name).write_text(java(*frames))
    a, b, c = (str(tmp_path / n) for n in "abc")
    code, out, _ = run(capsys, "compare", "--scorer", "tracesim", a, b)
    assert code == 0 and out.startswith("same bug")
    code, out, _ = run(capsys, "compare", "--scorer", "tracesim", a, c)
    assert code == 1 and out.startswith("different bugs")
    assert run(capsys, "compare", a, a)[1].startswith("identical")


def test_a_bug_with_many_variants_keeps_matching():
    """Frame rarity counts groups. If it counted variants, this bug would drift apart."""
    grouper = Grouper()
    for i in range(40):
        grouper.add(parse(java(*CHECKOUT[:4], f"com.shop.V{i}.run")))
        grouper.add(parse(java(*SEARCH[:4], f"com.shop.V{i}.run")))
    assert len(grouper.groups) == 2
