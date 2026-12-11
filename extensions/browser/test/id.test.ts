// The website sends its login to the extension by ID, so the ID it uses must be the one the manifest key gives.
import { describe, expect, it } from "vitest";
import website from "../../../frontend/src/lib/extension.ts?raw";
import manifest from "../static/manifest.json?raw";

describe("extension ID", () => {
  it("matches the manifest key, and the website uses it", async () => {
    const der = Uint8Array.from(atob(JSON.parse(manifest).key), (c) => c.charCodeAt(0));
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", der));
    const hex = [...hash].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
    const id = [...hex].map((h) => String.fromCharCode(97 + parseInt(h, 16))).join("");
    expect(id).toBe("apkmpfpmjmajiafdaidbjiloddjmbmhg");
    expect(website).toContain(`"${id}"`);
  });
});
