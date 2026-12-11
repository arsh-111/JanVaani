// The website hands its login to the extension: accepted only after the server confirms it, from the site it came
// from; a logout from that site signs the extension out.
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

type Listener = (msg: unknown, sender: { origin?: string; url?: string }, reply: (x: unknown) => void) => boolean;
let external: Listener;
const session: Record<string, unknown> = {};
const local: Record<string, unknown> = {};
const area = (store: Record<string, unknown>) => ({
  get: async (keys: string | string[]) => Object.fromEntries([keys].flat().filter((k) => k in store).map((k) => [k, store[k]])),
  set: async (o: Record<string, unknown>) => { Object.assign(store, o); },
  remove: async (keys: string | string[]) => { [keys].flat().forEach((k) => delete store[k]); },
});

beforeAll(async () => {
  (globalThis as any).chrome = {
    runtime: { id: "me", onMessage: { addListener: () => {} }, onMessageExternal: { addListener: (f: Listener) => { external = f; } } },
    action: { onClicked: { addListener: () => {} } },
    storage: { session: area(session), local: area(local) },
    tabs: { create: vi.fn() },
  };
  await import("../src/background");
});

beforeEach(() => {
  Object.keys(session).forEach((k) => delete session[k]);
  Object.keys(local).forEach((k) => delete local[k]);
  globalThis.fetch = vi.fn(async (_url: unknown, init?: RequestInit) => {
    const ok = (init?.headers as Record<string, string>)?.Authorization === "Bearer good.token";
    return new Response(JSON.stringify({ full_name: "Kavita Pawar" }), { status: ok ? 200 : 401 });
  }) as any;
});

const send = (msg: unknown, origin: string) => new Promise((r) => external(msg, { origin }, r));

describe("signing the extension in through the website", () => {
  it("takes the website's login after the server accepts it, and follows that site", async () => {
    expect(await send({ type: "session", token: "good.token" }, "http://localhost:8080")).toEqual({ ok: true });
    expect(session).toEqual({ token: "good.token", who: "Kavita Pawar" });
    expect(local.server).toBe("http://localhost:8080");
    expect((globalThis.fetch as any).mock.calls[0][0]).toBe("http://localhost:8080/api/auth/me");
  });

  it("refuses a token the server does not accept", async () => {
    expect(await send({ type: "session", token: "forged.token" }, "http://localhost:8080")).toEqual({ ok: false });
    expect(session).toEqual({});
  });

  it("signs out when the same site logs out, not when another one does", async () => {
    await send({ type: "session", token: "good.token" }, "http://localhost:8080");
    await send({ type: "logout" }, "https://frontend-production-25a39ee5.up.railway.app");
    expect(session.token).toBe("good.token");
    await send({ type: "logout" }, "http://localhost:8080");
    expect(session).toEqual({});
  });

  it("ignores anything else", async () => {
    expect(await send({ type: "session", token: 42 }, "http://localhost:8080")).toEqual({ ok: false });
    expect(await send({ type: "transcribe" }, "http://localhost:8080")).toEqual({ ok: false });
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
