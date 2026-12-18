import { describe, expect, it } from "vitest";

import { diffLines, diffStats, foldUnchanged, toSideBySide } from "./diff";

describe("diffLines", () => {
  it("returns only unchanged lines for identical text", () => {
    const d = diffLines("a\nb\nc", "a\nb\nc");
    expect(d.every((l) => l.kind === "same")).toBe(true);
    expect(d).toHaveLength(3);
  });

  it("marks an added line with its new line number", () => {
    const d = diffLines("a\nc", "a\nb\nc");
    expect(d.map((l) => l.kind)).toEqual(["same", "add", "same"]);
    expect(d[1]).toMatchObject({ text: "b", newNo: 2 });
    expect(d[1].oldNo).toBeUndefined();
  });

  it("marks a removed line with its old line number", () => {
    const d = diffLines("a\nb\nc", "a\nc");
    expect(d.map((l) => l.kind)).toEqual(["same", "del", "same"]);
    expect(d[1]).toMatchObject({ text: "b", oldNo: 2 });
  });

  it("shows a replaced line as one removal and one addition", () => {
    const d = diffLines("one\ntwo\nthree", "one\n2\nthree");
    expect(diffStats(d)).toEqual({ added: 1, removed: 1 });
  });

  it("treats an empty old text as all additions (a proposed new page)", () => {
    const d = diffLines("", "# Title\n\nBody");
    expect(d.map((l) => l.kind)).toEqual(["add", "add", "add"]);
  });

  it("treats an empty new text as all removals", () => {
    expect(diffStats(diffLines("x\ny", ""))).toEqual({ added: 0, removed: 2 });
  });

  it("finds the minimal change when lines move around", () => {
    const d = diffLines("a\nb\nc\nd", "a\nc\nd\ne");
    expect(diffStats(d)).toEqual({ added: 1, removed: 1 });
  });

  it("ignores CRLF versus LF", () => {
    expect(diffStats(diffLines("a\r\nb", "a\nb"))).toEqual({ added: 0, removed: 0 });
  });
});

describe("toSideBySide", () => {
  it("pairs a removed line with the line that replaced it", () => {
    const rows = toSideBySide(diffLines("a\nold\nz", "a\nnew\nz"));
    expect(rows).toHaveLength(3);
    expect(rows[1].left?.text).toBe("old");
    expect(rows[1].right?.text).toBe("new");
  });

  it("leaves the other side empty for a pure addition", () => {
    const rows = toSideBySide(diffLines("a", "a\nb"));
    expect(rows[1].left).toBeUndefined();
    expect(rows[1].right?.text).toBe("b");
  });
});

describe("foldUnchanged", () => {
  it("folds long unchanged runs into a gap and keeps context", () => {
    const old = Array.from({ length: 20 }, (_, i) => `line ${i}`).join("\n");
    const next = old.replace("line 10", "changed");
    const items = foldUnchanged(diffLines(old, next), 2);
    expect(items.filter((i) => i.type === "gap")).toHaveLength(2);
    const kept = items.filter((i) => i.type === "line");
    expect(kept).toHaveLength(6); // two lines of context, the removed and added line, two lines of context
  });
});
