import { render, screen, waitFor } from "@testing-library/react";
import { googleReturn } from "../lib/api";
import { LoginDialog } from "./LoginDialog";

const providers = (google: boolean) => {
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ google }), { status: 200, headers: { "content-type": "application/json" } })) as any;
};

describe("Continue with Google", () => {
  it("is a plain link to the server's flow, shown only when the server has it set up", async () => {
    providers(true);
    render(<LoginDialog lang="en" onDone={() => {}} onClose={() => {}} />);
    const link = await screen.findByTestId("google-button");
    expect(link.getAttribute("href")).toBe("/api/auth/google/start");
    expect(link.textContent).toBe("Continue with Google");
    expect(link.querySelector("svg")).toBeTruthy(); // the G logo
    // below the Log in button, and no demo shortcuts or role wording
    expect(screen.getByTestId("login-submit").compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId("login-dialog").textContent).not.toMatch(/ASHA|Demo|asha123|super123/);
    expect(screen.getByTestId("login-password")).toBeTruthy(); // password login stays
  });

  it("is hidden when the server has no Google keys", async () => {
    providers(false);
    render(<LoginDialog lang="en" onDone={() => {}} onClose={() => {}} />);
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    expect(screen.queryByTestId("google-button")).toBeNull();
  });

  it("shows why a Google sign-in was refused", () => {
    providers(false);
    render(<LoginDialog lang="en" onDone={() => {}} onClose={() => {}} initialError="This Google account is not registered." />);
    expect(screen.getByRole("alert").textContent).toContain("not registered");
  });

  it("reads the one-time code from the address once and removes it", () => {
    history.replaceState(null, "", "/#google_code=abc123");
    expect(googleReturn()).toEqual({ code: "abc123", error: undefined });
    expect(location.hash).toBe("");
    expect(googleReturn()).toBeNull();
    history.replaceState(null, "", "/#google_error=google_not_registered");
    expect(googleReturn()).toEqual({ code: undefined, error: "google_not_registered" });
  });
});
