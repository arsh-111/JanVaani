// The app is not ASHA-specific and should look professional: no emojis in the interface, no "ASHA" in its texts.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

const SRC = resolve(__dirname);
const files = (dir: string): string[] => readdirSync(dir).flatMap((f) => {
  const p = join(dir, f);
  return statSync(p).isDirectory() ? files(p) : /\.tsx?$/.test(f) && !/\.test\./.test(f) ? [p] : [];
});
// plain text marks ✓ ✗ ❚ (check, cross, pause bars) are allowed; pictographs are not
const EMOJI = /(?![\u{2713}\u{2717}\u{275A}])[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{23F0}-\u{23FA}]/u;

describe("interface wording", () => {
  it("uses no emojis", () => {
    const hits = files(SRC).flatMap((p) => readFileSync(p, "utf8").split("\n").map((l, i) => [p, i + 1, l] as const)
      .filter(([, , l]) => EMOJI.test(l) && !/^\s*(\/\/|\*)/.test(l) && !l.includes("//")).map(([p, n]) => `${p}:${n}`));
    expect(hits).toEqual([]);
  });

  it("says user, not ASHA, in every language", () => {
    const values = readFileSync(join(SRC, "lib", "i18n.ts"), "utf8").split("\n").filter((l) => /^\s+\w+: "/.test(l))
      .map((l) => l.slice(l.indexOf('"')));
    expect(values.filter((v) => /ASHA|आशा/.test(v))).toEqual([]);
  });
});
