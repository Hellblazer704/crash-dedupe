import pytest
from hypothesis import given
from hypothesis import strategies as st

from crash_dedupe import ExceptionInfo, Frame, StackTrace, signature
from crash_dedupe.normalize import collapse_recursion, frame_key, normalize_message


@pytest.mark.parametrize(
    ("language", "first", "second"),
    [
        ("java", Frame("a.B$1.run"), Frame("a.B$27.run")),
        ("java", Frame("a.B.lambda$save$0"), Frame("a.B.lambda$save$3")),
        ("java", Frame("a.B$$Lambda$14/0x0008.run"), Frame("a.B$$Lambda/0x77f.run")),
        ("java", Frame("com.sun.proxy.$Proxy12.x"), Frame("com.sun.proxy.$Proxy9.x")),
        (
            "java",
            Frame("a.S$$EnhancerBySpringCGLIB$$ab12.go"),
            Frame("a.S$$EnhancerBySpringCGLIB$$ff.go"),
        ),
        (
            "python",
            Frame("get", "/usr/lib/python3.11/site-packages/requests/api.py", 5),
            Frame("get", "C:\\env\\Lib\\site-packages\\requests\\api.py", 9),
        ),
        ("python", Frame("f", "/srv/shop-1.2.0/a.py"), Frame("f", "/srv/shop-1.10.3/a.py")),
        (
            "javascript",
            Frame("t", "https://cdn.a.test/js/main.8f3a2c1d.js", 1),
            Frame("t", "https://b.test/js/main.99ab0c4e.js?v=2", 7),
        ),
    ],
)
def test_build_differences_are_removed(language, first, second):
    assert frame_key(first, language) == frame_key(second, language)


def test_different_functions_stay_different():
    assert frame_key(Frame("a.B.x"), "java") != frame_key(Frame("a.B.y"), "java")
    assert frame_key(Frame("f", "/a/x.py"), "python") != frame_key(Frame("f", "/a/y.py"), "python")
    # A word that happens to use only hex letters is not a build hash.
    assert frame_key(Frame("f", "a/my-facade.js"), "javascript") == "a/my-facade.js:f"


def test_reflection_frames_are_dropped():
    assert (
        frame_key(Frame("jdk.internal.reflect.DirectMethodHandleAccessor.invoke"), "java") is None
    )


@given(st.lists(st.sampled_from("abc"), max_size=6), st.integers(2, 30), st.integers(2, 30))
def test_recursion_depth_does_not_matter(cycle, m, n):
    assert collapse_recursion(["x", *cycle * m, "y"]) == collapse_recursion(["x", *cycle * n, "y"])


def test_fingerprint_ignores_message_and_lines_but_not_type_or_frames():
    def fp(kind="E", message="m", function="f", line=1):
        frames = (Frame(function, "a.py", line),)
        return signature(StackTrace("python", (ExceptionInfo(kind, message, frames),))).fingerprint

    assert fp() == fp(message="other", line=9)
    assert len({fp(), fp(kind="F"), fp(function="g")}) == 3


def test_message_separates_reports_without_frames():
    def fp(message):
        return signature(StackTrace("python", (ExceptionInfo("E", message),))).fingerprint

    assert fp("user 1 missing") == fp("user 22 missing")
    assert fp("user 1 missing") != fp("disk full")


def test_normalize_message():
    raw = "id 3f2b8c1e-aaaa-bbbb-cccc-0123456789ab at 0x7ffe obj@1b2c3d4 took 12ms\nmore"
    assert normalize_message(raw) == "id <uuid> at <hex> obj@<id> took <n>ms"
