import { describe, expect, it } from "vitest";

import { formatBytes, formatCount, formatDuration, formatPublicId, formatRelative, formatUsd } from "@/lib/format";

const now = new Date(2026, 11, 1, 14, 2, 0); // 1 Dec 2026, 14:02 local
const ago = (ms: number) => new Date(now.getTime() - ms);
const MIN = 60_000;

describe("formatRelative", () => {
  it("covers the short ranges", () => {
    expect(formatRelative(ago(10_000), now)).toBe("just now");
    expect(formatRelative(ago(4 * MIN), now)).toBe("4 min ago");
    expect(formatRelative(ago(3 * 60 * MIN), now)).toBe("3 h ago");
    expect(formatRelative(new Date(now.getTime() + 5 * MIN), now)).toBe("in 5 min");
  });

  it("names yesterday with a time, then days, then a date", () => {
    expect(formatRelative(new Date(2026, 10, 30, 9, 15), now)).toBe("yesterday 09:15");
    expect(formatRelative(new Date(2026, 10, 27, 12, 0), now)).toBe("4 days ago");
    expect(formatRelative(new Date(2026, 9, 3, 12, 0), now)).toBe("3 Oct");
    expect(formatRelative(new Date(2025, 9, 3, 12, 0), now)).toBe("3 Oct 2025");
  });

  it("returns empty text for invalid input", () => {
    expect(formatRelative("not a date", now)).toBe("");
  });
});

describe("formatDuration", () => {
  it("scales units", () => {
    expect(formatDuration(850)).toBe("850 ms");
    expect(formatDuration(4_200)).toBe("4.2 s");
    expect(formatDuration(42_000)).toBe("42 s");
    expect(formatDuration(185_000)).toBe("3 min 05 s");
    expect(formatDuration((2 * 60 + 14) * MIN)).toBe("2 h 14 min");
    expect(formatDuration(76 * 60 * MIN)).toBe("3 d 4 h");
    expect(formatDuration(-1)).toBe("");
  });
});

describe("numbers", () => {
  it("formats counts, bytes and money", () => {
    expect(formatCount(1, "agent")).toBe("1 agent");
    expect(formatCount(1204, "record")).toBe("1,204 records");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(3_400_000)).toBe("3.2 MB");
    expect(formatUsd(0.0042)).toBe("$0.0042");
    expect(formatUsd(1.2)).toBe("$1.20");
    expect(formatUsd(null)).toBe("");
  });
});

describe("formatPublicId", () => {
  it("uppercases and hyphenates", () => {
    expect(formatPublicId("ho_0042")).toBe("HO-0042");
    expect(formatPublicId("src_01_p01")).toBe("SRC-01-P01");
    expect(formatPublicId("SRC-01-P01")).toBe("SRC-01-P01");
    expect(formatPublicId(undefined)).toBe("");
  });
});
