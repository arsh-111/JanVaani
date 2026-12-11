// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

/** A recorder the test drives: each say() is one piece of audio cut at a pause. */
const rec = vi.hoisted(() => ({ current: undefined as undefined | { onSegment?: (b: Blob) => void }, splits: 0 }));
vi.mock("../src/recorder", () => ({
  Recorder: class {
    onSegment?: (b: Blob) => void; onPhrase?: (t: string) => void; onLimit?: () => void;
    constructor() { rec.current = this; }
    async start() {}
    async stop() { return { wav: new Blob(), browserText: "" }; }
    cancel() {} level() { return 0; } stopBrowserSpeech() {} resumeBrowserSpeech() {}
    split() { rec.splits++; this.onSegment?.(new Blob(["cut"])); } // the words said up to the click
  },
}));

describe("dictation while recording", () => {
  it("writes into the box the person clicked last, without stopping and starting again", async () => {
    document.body.innerHTML = `
      <label for="a">Why do you want to work with us?</label><textarea id="a"></textarea>
      <label for="b">Describe a project you are proud of and what you learned from it</label><textarea id="b"></textarea>`;
    const heard: string[] = ["I like the mission", "I built a voice form filler"];
    (globalThis as any).chrome = {
      storage: { local: { get: async () => ({ lang: "en" }) } },
      runtime: { sendMessage: async (m: { type: string }) => (m.type === "transcribe"
        ? { ok: true, data: { transcript: heard.shift() } } : { ok: false, error: "server" }) },
    };
    const a = document.getElementById("a") as HTMLTextAreaElement, b = document.getElementById("b") as HTMLTextAreaElement;
    a.focus();
    await import("../src/content");
    const app = (globalThis as any).__janvaani;
    await app.onMic();
    const settle = () => app.session.chain.then(() => new Promise((r) => setTimeout(r, 0)));

    rec.current!.onSegment!(new Blob(["x"]));
    await settle();
    expect(a.value).toBe("I like the mission");

    // mid-sentence, no pause: "and the team | I built ..." -> the click cuts the speech there
    heard.unshift("and the team");
    b.focus(); // a real click on the next box (jsdom marks it trusted, as a browser does)
    rec.current!.onSegment!(new Blob(["y"]));
    await settle();
    expect(rec.splits).toBe(1);
    expect([a.value, b.value]).toEqual(["I like the mission. and the team", "I built a voice form filler"]);

    b.focus(); // the same box again: nothing to cut
    expect(rec.splits).toBe(1);
  });
});
