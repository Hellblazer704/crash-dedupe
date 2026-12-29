import json
import subprocess
import sys
import textwrap

import pytest

from crash_dedupe import ParseError, extract, parse


def text(s: str) -> str:
    return textwrap.dedent(s).strip("\n")


JAVA = text("""
    2026-12-29 10:00:01 ERROR [main] c.a.Api - request failed: com.acme.ApiException: lookup
      failed for 17
    \tat com.acme.Api.get(Api.java:40)
    \tat java.base/java.lang.Thread.run(Thread.java:833)
    \tSuppressed: java.io.IOException: close
    \t\tat com.acme.Pool.close(Pool.java:9)
    Caused by: java.lang.NullPointerException
    \tat com.acme.Store.find(Store.java:12)
    \tat com.acme.Api.get(Api.java:38)
    \t... 1 more
    2026-12-29 10:00:02 INFO [main] ok
""")


def test_java_chain_is_root_cause_first_and_ignores_suppressed():
    trace = parse(JAVA)
    assert trace.language == "java"
    assert [e.type for e in trace.exceptions] == [
        "java.lang.NullPointerException",
        "com.acme.ApiException",
    ]
    assert [f.function for f in trace.root.frames] == ["com.acme.Store.find", "com.acme.Api.get"]
    assert trace.root.frames[0].line == 12
    assert trace.exceptions[1].message == "lookup\n  failed for 17"
    assert trace.exceptions[1].frames[1].function == "java.lang.Thread.run"


def test_java_native_and_unknown_source():
    frames = parse(
        "java.lang.Error\n\tat a.B.c(Native Method)\n\tat a.B.d(Unknown Source)"
    ).root.frames
    assert [(f.function, f.file) for f in frames] == [("a.B.c", None), ("a.B.d", None)]


def test_java_modules_class_loaders_and_lambdas():
    frames = [
        ("java.base@17.0.1/java.util.List.get", "java.util.List.get"),
        ("app//com.acme.Api.get", "com.acme.Api.get"),
        ("com.acme.Api$$Lambda$2/1100277623.run", "com.acme.Api$$Lambda$2/1100277623.run"),
        (
            "com.acme.Api$$Lambda/0x0000000800c03000.run",
            "com.acme.Api$$Lambda/0x0000000800c03000.run",
        ),
        ("com.acme.Api.<init>", "com.acme.Api.<init>"),
    ]
    text = "java.lang.Error" + "".join(f"\n\tat {line}(A.java:1)" for line, _ in frames)
    assert [f.function for f in parse(text).root.frames] == [name for _, name in frames]


def test_real_python_traceback(tmp_path):
    script = tmp_path / "app.py"
    script.write_text(
        text("""
        def inner():
            return {}["missing"]

        def outer():
            try:
                inner()
            except KeyError as e:
                raise RuntimeError("no user 42") from e

        outer()
        """)
    )
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    trace = parse(result.stderr)
    assert [e.type for e in trace.exceptions] == ["KeyError", "RuntimeError"]
    assert [f.function for f in trace.root.frames] == ["inner", "outer"]
    assert [f.function for f in trace.exceptions[1].frames] == ["outer", "<module>"]
    assert trace.exceptions[1].message == "no user 42"


def test_real_python_recursion():
    code = "def f(): f()\nf()"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    trace = parse(result.stderr)
    assert trace.root.type == "RecursionError"
    assert trace.root.frames[-1].function == "<module>"


def test_node_trace_with_cause():
    trace = parse(
        text("""
        /srv/app/index.js:10
        Error: save failed
            at new Store (/srv/app/lib/store.js:10:11)
            at async Server.<anonymous> (file:///srv/app/index.js:20:3)
            at node:internal/main/run_main_module:23:47 {
          [cause]: TypeError: Cannot read properties of undefined (reading 'id')
              at save (/srv/app/lib/store.js:4:9)
              at Array.map (<anonymous>)
        }
        """)
    )
    assert [e.type for e in trace.exceptions] == ["TypeError", "Error"]
    assert [f.function for f in trace.root.frames] == ["save", "Array.map"]
    assert [f.function for f in trace.exceptions[1].frames] == [
        "Store",
        "Server.<anonymous>",
        "<anonymous>",
    ]
    assert trace.exceptions[1].frames[0].line == 10


def test_firefox_trace():
    trace = parse(
        "TypeError: x is null\nrender@https://a.test/main.js:3:14\n@https://a.test/main.js:9:1"
    )
    assert [f.function for f in trace.root.frames] == ["render", "<anonymous>"]


def test_extract_finds_every_trace_in_a_mixed_log():
    python_trace = text("""
        Traceback (most recent call last):
          File "/app/a.py", line 1, in f
            g()
        ValueError
    """)
    log = "\n".join(["started", JAVA, python_trace, "INFO done", python_trace, JAVA])
    assert [t.language for t in extract(log)] == ["java", "python", "python", "java"]


@pytest.mark.parametrize(
    "junk",
    [
        "",
        "hello",
        "Traceback (most recent call last):",
        'Traceback (most recent call last):\n  File "a.py", line 1, in f',
        "java.lang.Error: x",
        "Error: x\n    at the station",
        json.dumps({"error": "ValueError"}),
    ],
)
def test_text_without_a_trace_is_rejected(junk):
    with pytest.raises(ParseError):
        parse(junk)


PYTHON = text("""
    Traceback (most recent call last):
      File "/app/shop.py", line 9, in pay
        total = a | b
    ValueError: no
""")
NODE = text("""
    TypeError: x is not a function
        at pay (/app/shop.js:9:3)
        at Object.<anonymous> (/app/shop.js:12:1)
""")


@pytest.mark.parametrize(
    "prefix",
    [
        "app-1  | ",
        "\x1b[36mapp-1  | \x1b[0m",
        "\x1b[36mapp-1  | \x1b[0m2026-12-29T10:00:00.123456789Z ",
        "app-1  | 2026-12-29T10:00:00.123456789Z ",
        "[pod/shop-7d9f/app] ",
        "2026-12-29T10:00:00.123456789Z ",
    ],
)
@pytest.mark.parametrize("log", [PYTHON, JAVA, NODE])
def test_container_log_prefixes(prefix, log):
    prefixed = "\n".join(prefix + line for line in log.splitlines())
    assert parse(prefixed) == parse(log)


def test_mixed_lines_of_two_containers_are_separated():
    a = [f"web-1     | {line}" for line in PYTHON.splitlines()]
    b = [f"worker-1  | {line}" for line in JAVA.splitlines()]
    b += [""] * (len(a) - len(b))
    mixed = [line for pair in zip(b, a + [""] * (len(b) - len(a)), strict=True) for line in pair]
    assert list(extract("\n".join(mixed))) == [parse(JAVA), parse(PYTHON)]


def test_a_message_with_a_bar_is_not_a_prefix():
    trace = parse("java.lang.Error: bad\nleft | right\n\tat a.B.c(B.java:1)")
    assert trace.root.message == "bad\nleft | right"


def test_a_coloured_python_traceback():
    # As Python 3.13 writes it to a terminal, seen through `docker compose --ansi always logs`.
    lines = [
        "Traceback (most recent call last):",
        '  File \x1b[35m"/app/shop.py"\x1b[0m, line \x1b[35m9\x1b[0m, in \x1b[35mpay\x1b[0m',
        "    \x1b[31mint\x1b[0m\x1b[1;31m('x')\x1b[0m",
        "    \x1b[31m~~~\x1b[0m\x1b[1;31m^^^^^\x1b[0m",
        "\x1b[1;35mValueError\x1b[0m: \x1b[35mno\x1b[0m",
    ]
    trace = parse("\r\n".join(f"\x1b[33mweb-1  | \x1b[0m{line}" for line in lines))
    assert (trace.root.type, trace.root.message) == ("ValueError", "no")
    assert [(f.function, f.file) for f in trace.root.frames] == [("pay", "/app/shop.py")]
