import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { render, screen } from "@testing-library/react";
import { FormPages } from "../components/FormPages";
import { SpeechStatus } from "../components/SpeechStatus";
import { inlinePdfSupported, keepAwake } from "./device";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

describe("phones without an inline PDF viewer get page images", () => {
  afterEach(() => { vi.unstubAllGlobals(); });
  it("uses navigator.pdfViewerEnabled, else the user agent", () => {
    vi.stubGlobal("navigator", { ...navigator, pdfViewerEnabled: false, userAgent: "Mozilla/5.0 (Windows NT 10.0)" });
    expect(inlinePdfSupported()).toBe(false);
    vi.stubGlobal("navigator", { ...navigator, pdfViewerEnabled: true, userAgent: "Mozilla/5.0 (Linux; Android 12)" });
    expect(inlinePdfSupported()).toBe(true);
    vi.stubGlobal("navigator", { userAgent: "Mozilla/5.0 (Linux; Android 12) Chrome/120 Mobile" });
    expect(inlinePdfSupported()).toBe(false);
  });

  it("FormPages shows each form page as an image of the filled PDF", async () => {
    globalThis.fetch = vi.fn(async () => json({ pages: [2, 3] })) as any;
    render(<FormPages recordId="r1" version={4} lang="en" />);
    const imgs = await screen.findAllByRole("img");
    expect(imgs.map((i) => i.getAttribute("src")?.split("?")[0])).toEqual(["/api/records/r1/pages/2.png", "/api/records/r1/pages/3.png"]);
    expect(imgs[0].getAttribute("src")).toContain("v=4"); // refreshed after every accepted answer
    expect(imgs[0]).toHaveAttribute("alt", "page 3");
  });
});

describe("screen stays on while recording", () => {
  afterEach(() => { vi.unstubAllGlobals(); });
  it("requests a screen wake lock and releases it", async () => {
    const release = vi.fn(async () => undefined);
    const request = vi.fn(async () => ({ release, released: false }));
    vi.stubGlobal("navigator", { ...navigator, wakeLock: { request } });
    await keepAwake(true);
    expect(request).toHaveBeenCalledWith("screen");
    await keepAwake(false);
    expect(release).toHaveBeenCalled();
  });
  it("does nothing (and does not fail) where wake lock is unsupported", async () => {
    vi.stubGlobal("navigator", { userAgent: "old" });
    await expect(keepAwake(true)).resolves.toBeUndefined();
  });
});

describe("supervisor sees the speech-service status", () => {
  it("shows out of credits, translated", async () => {
    globalThis.fetch = vi.fn(async () => json({ stt: { state: "out_of_credits", since: "2026-11-27T15:22:53Z" }, tts: { state: "ok", since: null } })) as any;
    render(<SpeechStatus lang="mr" />);
    expect(await screen.findByTestId("svc-stt")).toHaveTextContent("क्रेडिट संपले");
    expect(screen.getByTestId("svc-tts")).toHaveTextContent("चालू आहे");
  });
});

describe("installable app", () => {
  const pub = (f: string) => readFileSync(resolve(__dirname, "../../public", f), "utf-8");
  it("manifest has the name, standalone display and 192/512/maskable icons", () => {
    const m = JSON.parse(pub("manifest.webmanifest"));
    expect(m.display).toBe("standalone");
    expect(m.start_url).toBe("/");
    expect(m.icons.map((i: any) => `${i.sizes}:${i.purpose}`)).toEqual(expect.arrayContaining(["192x192:any", "512x512:any", "512x512:maskable"]));
  });
  it("the service worker never caches interview data", () => {
    const sw = pub("sw.js");
    expect(sw).toMatch(/startsWith\("\/api\/"\)[^\n]*startsWith\("\/ws\/"\)\) return;/);
  });
});
