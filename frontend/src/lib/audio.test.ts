import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LevelMonitor } from "./audio";

describe("LevelMonitor silence", () => {
  let now = 0;
  beforeEach(() => { now = 0; vi.spyOn(performance, "now").mockImplementation(() => now); });
  afterEach(() => vi.restoreAllMocks());

  const quietFor = (m: LevelMonitor, ms: number) => { for (let t = 0; t < ms; t += 100) { now += 100; m.feed(0); } };

  it("does not count the time JanVaani spends reading the question aloud", () => {
    const onSilence = vi.fn();
    const m = new LevelMonitor({ onSpeechEnd() {}, onSilence, onNoisy() {} });
    m.hold(true);              // the first question is being spoken (7 s)
    quietFor(m, 7000);
    m.hold(false);             // question finished: the worker now gets a full 5 s to answer
    quietFor(m, 4500);
    expect(onSilence).not.toHaveBeenCalled();
    quietFor(m, 1000);
    expect(onSilence).toHaveBeenCalledTimes(1);
  });

  it("stays quiet once the answer was heard (quiet voice, or the server still working on it)", () => {
    const onSilence = vi.fn();
    const m = new LevelMonitor({ onSpeechEnd() {}, onSilence, onNoisy() {} });
    m.hold(true); quietFor(m, 3000); m.hold(false); // question read out
    quietFor(m, 2000);
    m.heard();                                       // the speech gate / a transcript heard the answer
    quietFor(m, 12000);                              // answer is below the level threshold; then processing
    expect(onSilence).not.toHaveBeenCalled();
    m.hold(true); quietFor(m, 3000); m.hold(false);  // next question: a fresh window
    quietFor(m, 5100);
    expect(onSilence).toHaveBeenCalledTimes(1);
  });

  it("starts the silence window when the mic opens, not when the monitor was made", () => {
    const onSilence = vi.fn();
    const m = new LevelMonitor({ onSpeechEnd() {}, onSilence, onNoisy() {} });
    now += 8000;               // waiting on the mic-permission prompt
    m.reset();                 // mic opened
    quietFor(m, 4500);
    expect(onSilence).not.toHaveBeenCalled();
  });
});
