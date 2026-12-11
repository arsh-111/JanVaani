import { describe, expect, it } from "vitest";
import { Segmenter } from "../src/recorder";

const BLOCK = 0.1; // seconds per RMS value in these tests

function run(levels: number[]) {
  const s = new Segmenter(BLOCK);
  const out: [number, number][] = [];
  for (const v of levels) { const seg = s.push(v); if (seg) out.push(seg); }
  const last = s.flush();
  if (last) out.push(last);
  return out;
}
const quiet = (n: number) => Array(n).fill(0.002);
const loud = (n: number) => Array(n).fill(0.2);

describe("Segmenter", () => {
  it("cuts a phrase at the pause after it, with a short lead-in", () => {
    expect(run([...quiet(10), ...loud(10), ...quiet(10)])).toEqual([[7, 22]]); // 0.2 s of the pause, not all 0.5 s
  });

  it("splits two phrases separated by a pause, but not by a short breath", () => {
    const segs = run([...quiet(5), ...loud(8), ...quiet(3), ...loud(8), ...quiet(10), ...loud(6), ...quiet(10)]);
    expect(segs).toHaveLength(2);
  });

  it("drops a click or cough shorter than the minimum speech", () => {
    expect(run([...quiet(10), ...loud(4), ...quiet(10)])).toEqual([]);
  });

  it("hands over the phrase still being spoken when recording stops", () => {
    expect(run([...quiet(5), ...loud(6)])).toEqual([[2, 11]]);
  });

  it("never lets one phrase run past the maximum length", () => {
    const segs = run(loud(450));
    expect(segs.length).toBeGreaterThanOrEqual(2);
    for (const [a, b] of segs) expect((b - a) * BLOCK).toBeLessThanOrEqual(10);
  });

  it("follows a noisy room instead of treating the hum as speech", () => {
    expect(run(Array(100).fill(0.02))).toEqual([]);
  });
});
