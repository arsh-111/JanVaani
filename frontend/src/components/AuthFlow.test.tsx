import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ApiError } from "../lib/api";
import { authError, checkPassword, passwordOk } from "../lib/password";
import { AshaEmails } from "./AshaEmails";
import { AuthFlow } from "./AuthFlow";
import { LoginDialog } from "./LoginDialog";

function mockFetch(handler: (url: string, body: any) => [number, unknown]) {
  const calls: { url: string; body: any }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url: String(url), body });
    const [status, out] = handler(String(url), body);
    return new Response(JSON.stringify(out), { status, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}
const type = (id: string, v: string) => fireEvent.change(screen.getByTestId(id), { target: { value: v } });

describe("password rules (live checklist)", () => {
  it("mirrors the server rules", () => {
    expect(passwordOk(checkPassword("Shivapur#2026", "Shivapur#2026", "kavita.p", "kavita.pawar@gmail.com"))).toBe(true);
    const c = checkPassword("password123", "password12", "", "");
    expect(c.common).toBe(false);
    expect(c.match).toBe(false);
    expect(checkPassword("kavita.p2026", "kavita.p2026", "kavita.p").personal).toBe(false);
    expect(checkPassword("XKavita.Pawar9", "XKavita.Pawar9", "", "kavita.pawar@gmail.com").personal).toBe(false);
    expect(checkPassword("abcdefgh", "abcdefgh").digit).toBe(false);
  });
  it("turns server codes into the screen language", () => {
    expect(authError("en", new ApiError(400, { code: "otp_wrong", attempts_left: 3 }))).toBe("Wrong code. 3 tries left.");
    expect(authError("mr", new ApiError(403, { code: "email_not_registered" }))).toContain("पर्यवेक्षकांना");
    expect(authError("en", new ApiError(401, "Wrong username or password"))).toBe("Wrong login ID or password.");
  });
});

describe("sign up with ONE emailed code", () => {
  it("email -> code -> login ID + password + confirm -> done", async () => {
    const calls = mockFetch((url, b) => {
      if (url === "/api/auth/otp") return [200, { sent: true, resend_after: 45, email: "k***r@gmail.com" }];
      if (url === "/api/auth/otp/verify") return b.code === "123456" ? [200, { ticket: "T" }] : [400, { detail: { code: "otp_wrong", attempts_left: 4 } }];
      if (url === "/api/auth/signup") return [200, { ok: true, login_id: b.login_id }];
      return [404, {}];
    });
    const onDone = vi.fn();
    render(<AuthFlow purpose="signup" lang="en" onDone={onDone} onBack={vi.fn()} />);
    type("auth-email", "Kavita.Pawar@gmail.com");
    fireEvent.click(screen.getByTestId("send-otp"));
    expect(await screen.findByTestId("otp-sent")).toHaveTextContent("k***r@gmail.com");
    expect(screen.getByTestId("resend-otp")).toBeDisabled(); // wait before resending
    type("auth-otp", "000000");
    fireEvent.click(screen.getByTestId("verify-otp"));
    expect(await screen.findByTestId("auth-error")).toHaveTextContent("Wrong code. 4 tries left.");
    type("auth-otp", "123456");
    fireEvent.click(screen.getByTestId("verify-otp"));
    await screen.findByTestId("auth-login-id");
    type("auth-login-id", "Kavita.P");
    type("auth-password", "Shivapur#2026");
    type("auth-confirm", "Shivapur#2025");
    expect(screen.getByTestId("auth-save")).toBeDisabled(); // passwords do not match yet
    type("auth-confirm", "Shivapur#2026");
    expect(screen.getAllByTestId("password-rules")[0].querySelectorAll("[data-ok=true]")).toHaveLength(6);
    fireEvent.click(screen.getByTestId("auth-save"));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith("kavita.p"));
    expect(calls.map((c) => c.url)).toEqual(["/api/auth/otp", "/api/auth/otp/verify", "/api/auth/otp/verify", "/api/auth/signup"]);
    expect(calls[3].body).toEqual({ ticket: "T", login_id: "kavita.p", password: "Shivapur#2026", confirm: "Shivapur#2026" });
    expect(calls.filter((c) => c.url === "/api/auth/otp")).toHaveLength(1); // no second OTP
  });
});

describe("forgot password from the login dialog", () => {
  it("email -> code -> new password -> back to log in with a notice", async () => {
    mockFetch((url) => {
      if (url === "/api/auth/otp") return [200, { sent: true, resend_after: 45, email: "k***r@gmail.com" }];
      if (url === "/api/auth/otp/verify") return [200, { ticket: "T" }];
      if (url === "/api/auth/password-reset") return [200, { ok: true }];
      return [404, {}];
    });
    render(<LoginDialog lang="en" onDone={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(screen.getByTestId("forgot-password"));
    type("auth-email", "kavita.pawar@gmail.com");
    fireEvent.click(screen.getByTestId("send-otp"));
    type("auth-otp", await screen.findByTestId("auth-otp").then(() => "123456"));
    fireEvent.click(screen.getByTestId("verify-otp"));
    await screen.findByTestId("auth-password");
    expect(screen.queryByTestId("auth-login-id")).toBeNull(); // the login ID is not changed
    type("auth-password", "Wadgaon@4455");
    type("auth-confirm", "Wadgaon@4455");
    fireEvent.click(screen.getByTestId("auth-save"));
    expect(await screen.findByTestId("auth-notice")).toHaveTextContent("Password changed");
    expect(screen.getByTestId("login-id")).toBeInTheDocument();
  });
});

describe("supervisor: ASHA email addresses", () => {
  it("adds an address and shows who has signed up", async () => {
    let rows: any[] = [{ id: 1, email: "kavita.pawar@gmail.com", full_name: "Kavita Pawar", profile: { village: "Shivapur" }, login_id: "kavita.p", registered: true }];
    const calls = mockFetch((url, b) => {
      if (b) { rows = [{ id: 2, email: "meena.j@gmail.com", full_name: b.full_name, profile: {}, login_id: null, registered: false }, ...rows]; return [201, rows[0]]; }
      return [200, rows];
    });
    render(<AshaEmails lang="en" />);
    expect(await screen.findByText("Account: kavita.p")).toBeInTheDocument();
    type("new-email", "meena.j@gmail.com");
    type("new-name", "Meena Jadhav");
    fireEvent.click(screen.getByTestId("add-email"));
    expect(await screen.findByText("Waiting for sign-up")).toBeInTheDocument();
    expect(calls.find((c) => c.body)?.body).toEqual({ email: "meena.j@gmail.com", full_name: "Meena Jadhav", village: null, district: null, badge_no: null });
  });
});
