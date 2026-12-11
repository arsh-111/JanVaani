// The browser extension offered in Settings is served from public/: it must be a real zip of the built extension
// (Railway builds the frontend from the repository alone, so a missing file would ship the app page instead).
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

describe("extension download", () => {
  it("is a real zip with the built extension inside", () => {
    const zip = readFileSync(resolve(__dirname, "../public/janvaani-extension.zip"));
    expect(zip.subarray(0, 4).toString("binary")).toBe("PK\x03\x04");
    expect(zip.length).toBeGreaterThan(10_000);
    const names = zip.toString("latin1");
    for (const f of ["manifest.json", "background.js", "content.js", "options.html"]) expect(names).toContain(f);
  });
});
