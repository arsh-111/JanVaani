import { describe, expect, it } from "vitest";
import { audioParts } from "./offline";

const buf = (n: number) => new ArrayBuffer(n);

describe("audioParts", () => {
  it("groups consecutive chunks into parts no larger than the limit", () => {
    const parts = audioParts([buf(4), buf(4), buf(4), buf(1)], 8);
    expect(parts.map((p) => p.map((c) => c.byteLength))).toEqual([[4, 4], [4, 1]]);
  });

  it("keeps a single oversized chunk as its own part and drops nothing", () => {
    const parts = audioParts([buf(3), buf(20), buf(3)], 8);
    expect(parts.map((p) => p.map((c) => c.byteLength))).toEqual([[3], [20], [3]]);
  });

  it("returns no parts for no audio", () => {
    expect(audioParts([], 8)).toEqual([]);
  });
});
