import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Supervisor } from "./Supervisor";
import { SupervisorReview } from "./SupervisorReview";

const rec = (id: string, name: string | null, to_review = 0) =>
  ({ id, status: "submitted", flags: [], name, asha: "Sunita Demo (User)", score: 2, created_at: "2026-11-28T10:00:00Z", locked: true, to_review, draft: false });

function mockFetch(handler: (url: string, method: string) => [number, unknown]) {
  const calls: { url: string; method: string }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url: String(url), method });
    const [status, body] = handler(String(url), method);
    return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

describe("supervisor: remove an interview", () => {
  it("every record has Remove; it asks first, Cancel keeps it, confirming deletes and refreshes", async () => {
    let rows = [rec("aaaa1111", "Kavita Pawar", 3), rec("bbbb2222", null)];
    const calls = mockFetch((url, method) => {
      if (url.startsWith("/api/records/aaaa1111") && method === "DELETE") { rows = rows.filter((r) => r.id !== "aaaa1111"); return [204, null]; }
      if (url.startsWith("/api/records?")) return [200, rows];
      return url.startsWith("/api/audit") || url.startsWith("/api/asha-emails") ? [200, []] : [404, { detail: "not mocked" }];
    });
    render(<Supervisor lang="en" />);
    await screen.findByText(/Kavita Pawar/);
    const removeButtons = screen.getAllByTestId("remove-record");
    expect(removeButtons).toHaveLength(2); // on every record, next to Review / Open PDF
    expect(within(screen.getAllByTestId("record-row")[0]).getByText("Open PDF")).toBeInTheDocument();
    fireEvent.click(removeButtons[0]);
    expect(screen.getByTestId("remove-dialog")).toHaveTextContent("permanently deletes the interview (Kavita Pawar)");
    fireEvent.click(screen.getByTestId("cancel-remove"));
    expect(screen.queryByTestId("remove-dialog")).toBeNull();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(screen.getAllByTestId("remove-record")[0]);
    fireEvent.click(screen.getByTestId("confirm-remove"));
    await waitFor(() => expect(screen.getAllByTestId("record-row")).toHaveLength(1));
    expect(calls.filter((c) => c.method === "DELETE").map((c) => c.url)).toEqual(["/api/records/aaaa1111"]);
    expect(screen.getAllByTestId("record-row")).toHaveLength(1);
  });

  it("explains when the interview is still open on another user's phone", async () => {
    mockFetch((url, method) => {
      if (method === "DELETE") return [409, { detail: { code: "record_in_use" } }];
      if (url.startsWith("/api/records?")) return [200, [rec("aaaa1111", "Kavita Pawar")]];
      return url.startsWith("/api/audit") || url.startsWith("/api/asha-emails") ? [200, []] : [404, { detail: "not mocked" }];
    });
    render(<Supervisor lang="mr" />);
    fireEvent.click(await screen.findByTestId("remove-record"));
    fireEvent.click(screen.getByTestId("confirm-remove"));
    expect(await screen.findByRole("alert")).toHaveTextContent("दुसऱ्या वापरकर्त्याच्या फोनवर उघडी आहे");
  });

  it("the review panel has no 'Show all answers' toggle", async () => {
    mockFetch(() => [200, { id: "r1", status: "submitted", locked: true, items: [] }]);
    render(<SupervisorReview recordId="r1" title="x" lang="en" onClose={vi.fn()} onChanged={vi.fn()} />);
    await screen.findByTestId("all-reviewed");
    expect(screen.queryByText(/Show all answers/)).toBeNull();
  });
});
