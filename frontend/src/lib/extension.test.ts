import { auth } from "./api";

describe("hand the login to the browser extension", () => {
  afterEach(() => { delete (globalThis as any).chrome; auth.clear(); });

  it("sends the token on sign-in and a logout on sign-out, to the JanVaani extension only", () => {
    const sendMessage = vi.fn((_id: string, _msg: unknown, cb: () => void) => cb());
    (globalThis as any).chrome = { runtime: { sendMessage } };
    auth.save("tok-1", { id: 1, username: "kavita", role: "asha", full_name: "Kavita", profile: {} });
    auth.clear();
    expect(sendMessage.mock.calls.map((c) => [c[0], c[1]])).toEqual([
      ["admccjkmockfdflocgggjfgdacdodkdf", { type: "session", token: "tok-1" }],
      ["admccjkmockfdflocgggjfgdacdodkdf", { type: "logout" }],
    ]);
  });

  it("does nothing when no extension is installed", () => {
    expect(() => auth.save("tok-2", { id: 1, username: "k", role: "asha", full_name: "K", profile: {} })).not.toThrow();
    (globalThis as any).chrome = { runtime: { sendMessage: () => { throw new Error("no extension"); } } };
    expect(() => auth.clear()).not.toThrow();
  });
});
