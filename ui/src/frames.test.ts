import { describe, expect, it } from "vitest";
import { ago, sideBySide, splitName } from "./frames";

const match = (n: number, k: number) => ({
  frame: "",
  new_position: n,
  known_position: k,
  weight: 0.5,
});

describe("sideBySide", () => {
  it("puts shared frames on one row and keeps every other frame", () => {
    const rows = sideBySide(["a", "x", "b", "c"], ["a", "b", "y", "z"], [match(2, 1), match(0, 0)]);
    expect(rows.map((r) => [r.left, r.right, r.weight])).toEqual([
      ["a", "a", 0.5],
      ["x", null, null],
      ["b", "b", 0.5],
      ["c", "y", null],
      [null, "z", null],
    ]);
  });

  it("works without shared frames", () => {
    expect(sideBySide(["a"], [], [])).toEqual([{ left: "a", right: null, weight: null }]);
  });
});

describe("splitName", () => {
  it("separates the part people read", () => {
    expect(splitName("com.shop.Cart.total")).toEqual(["com.shop.", "Cart.total"]);
    expect(splitName("app/cart.py:total")).toEqual(["app/cart.py:", "total"]);
    expect(splitName("main")).toEqual(["", "main"]);
  });
});

it("shows how long ago", () => {
  const now = Date.parse("2026-01-02T00:00:00Z");
  expect(ago("2026-01-01T00:00:00Z", now)).toBe("1 d ago");
  expect(ago("2026-01-01T23:58:30Z", now)).toBe("1 min ago");
  expect(ago("2026-01-02T00:00:09Z", now)).toBe("just now");
});
