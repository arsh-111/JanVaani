import { render, screen } from "@testing-library/react";
import { LoginActivity, type Login } from "./LoginActivity";

const at = (daysAgo: number, h: number) => { const d = new Date(); d.setDate(d.getDate() - daysAgo); d.setHours(h, 5, 0, 0); return d.toISOString(); };

function serve(rows: Login[]) {
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(rows), { status: 200, headers: { "content-type": "application/json" } })) as any;
}

describe("supervisor Activity: sign-ins only", () => {
  it("groups by day and shows name, login ID, role, method icon and time", async () => {
    serve([
      { id: 3, name: "Kavita Pawar", login_id: "kavita.pawar", role: "asha", method: "google", at: at(0, 10) },
      { id: 2, name: "Demo Supervisor", login_id: "supervisor", role: "supervisor", method: "password", at: at(0, 9) },
      { id: 1, name: "Sunita Demo", login_id: "asha", role: "asha", method: "password", at: at(1, 18) },
    ]);
    render(<LoginActivity lang="en" />);
    const rows = await screen.findAllByTestId("login-row");
    expect(rows).toHaveLength(3);
    expect(screen.getByRole("region", { name: "Today" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Yesterday" })).toBeTruthy();
    expect(rows[0].textContent).toContain("Kavita Pawar");
    expect(rows[0].textContent).toContain("kavita.pawar · ASHA");
    expect(rows[0].querySelector('[data-testid="login-via-google"] svg')).toBeTruthy(); // Google G
    expect(rows[1].querySelector('[data-testid="login-via-password"]')?.textContent).toContain("Login ID and password");
    expect(rows[1].textContent).toContain("supervisor · Supervisor");
    expect(rows[0].querySelector("time")?.getAttribute("dateTime")).toBe(at(0, 10));
    expect(screen.queryByText(/session_start|asha_email_added|User 2/)).toBeNull();
  });

  it("says so when nobody has signed in", async () => {
    serve([]);
    render(<LoginActivity lang="en" />);
    expect((await screen.findByTestId("login-activity")).textContent).toBe("No sign-ins yet.");
  });
});
