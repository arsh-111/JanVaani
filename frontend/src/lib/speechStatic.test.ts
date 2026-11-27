import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { t } from "./i18n";

// The server caches the fixed sentences the browser speaks itself; keep its list in sync with the screen strings.
describe("fixed browser-spoken sentences are cacheable", () => {
  it("backend spoken_static.json contains the 'could not hear' line in every language", () => {
    const file = resolve(__dirname, "../../../backend/app/i18n/spoken_static.json");
    const fixed = JSON.parse(readFileSync(file, "utf-8")) as Record<string, string[]>;
    for (const lang of ["mr", "hi", "en"] as const) expect(fixed[lang]).toContain(t(lang, "silence"));
  });
});
