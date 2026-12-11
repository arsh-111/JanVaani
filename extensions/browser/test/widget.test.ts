// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { loudness } from "../src/recorder";
import { Widget } from "../src/widget";

const heights = (w: Widget) =>
  [...(w as unknown as { mic: HTMLElement }).mic.querySelectorAll<HTMLElement>(".wave i")]
    .map((b) => Number(/scaleY\(([\d.]+)\)/.exec(b.style.transform)?.[1] ?? 0));

describe("listening waveform", () => {
  it("maps mic loudness: room noise is silence, speech fills the range", () => {
    expect(loudness(0)).toBe(0);
    expect(loudness(0.008)).toBe(0);
    expect(loudness(0.05)).toBeGreaterThan(0.2);
    expect(loudness(0.5)).toBe(1);
  });

  it("is a flat line in silence and rises with the voice, centre highest, then settles back", () => {
    const w = new Widget(() => undefined, () => undefined);
    w.set("recording");
    expect(heights(w)).toHaveLength(5);
    w.draw(0);
    expect(new Set(heights(w))).toEqual(new Set([0.1]));
    for (let i = 0; i < 5; i++) w.draw(0.8, 0);
    const loud = heights(w);
    expect(Math.min(...loud)).toBeGreaterThan(0.3);
    expect(loud[2]).toBeGreaterThan(loud[0]);
    for (let i = 0; i < 40; i++) w.draw(0, 0);
    expect(Math.max(...heights(w))).toBeLessThan(0.11);
  });

  it("shows no waveform outside recording", () => {
    const w = new Widget(() => undefined, () => undefined);
    w.set("processing");
    expect(heights(w)).toHaveLength(0);
  });
});
