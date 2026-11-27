import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SupervisorReview, type ReviewItem } from "./SupervisorReview";

const item = (over: Partial<ReviewItem>): ReviewItem => ({
  field_id: "x", section: "personal", label: "X", type: "text", value: null, display: "", transcript: "", confidence: null,
  status: "ok", sensitive: false, options: [], needs_look: null, reviewed_by: null, ...over,
});
const record = (items: ReviewItem[]) => ({ id: "r1", status: "submitted", locked: true, items });

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; body?: any }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return new Response(JSON.stringify(handler(String(url), init)), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

describe("SupervisorReview", () => {
  it("lists only the answers that need a look, with what was heard and a translated reason", async () => {
    mockFetch(() => record([
      item({ field_id: "name", label: "नाव", value: "सुनीता", display: "सुनीता", transcript: "माझं नाव सुनीता", confidence: 0.7, needs_look: "low_confidence" }),
      item({ field_id: "age", label: "वय", needs_look: "missing" }),
      item({ field_id: "sex", label: "लिंग", value: "F", display: "स्त्री", confidence: 0.95 }),
    ]));
    render(<SupervisorReview recordId="r1" title="सुनीता" lang="mr" onClose={vi.fn()} onChanged={vi.fn()} />);
    await screen.findByText("नाव");
    expect(screen.getAllByTestId("review-item")).toHaveLength(2);
    expect(screen.getByText(/माझं नाव सुनीता/)).toBeInTheDocument();
    expect(screen.getAllByTestId("look-reason").map((e) => e.textContent)).toEqual(["अस्पष्ट रेकॉर्डिंग", "उत्तर नाही"]);
    // a missing answer cannot be "confirmed", only corrected
    expect(screen.getAllByTestId("confirm-item")).toHaveLength(1);
  });

  it("confirms and corrects through the review endpoint, then reports the change", async () => {
    let items = [item({ field_id: "name", label: "Name", value: "Sunita", display: "Sunita", confidence: 0.7, needs_look: "low_confidence" }),
      item({ field_id: "age", label: "Age", type: "int", needs_look: "missing" })];
    const calls = mockFetch((url, init) => {
      if (init?.method === "POST") {
        const b = JSON.parse(String(init.body));
        items = items.map((i) => (i.field_id === b.field_id ? { ...i, needs_look: null, status: "reviewed", value: b.value ?? i.value, display: String(b.value ?? i.display) } : i));
      }
      return record(items);
    });
    const onChanged = vi.fn();
    render(<SupervisorReview recordId="r1" title="Sunita" lang="en" onClose={vi.fn()} onChanged={onChanged} />);
    fireEvent.click(await screen.findByTestId("confirm-item"));
    await waitFor(() => expect(screen.getAllByTestId("review-item")).toHaveLength(1));
    fireEvent.click(screen.getByTestId("correct-item"));
    fireEvent.change(screen.getByRole("textbox", { name: "Age" }), { target: { value: "52" } });
    fireEvent.click(screen.getByTestId("save-correction"));
    await screen.findByTestId("all-reviewed");
    const posts = calls.filter((c) => c.body);
    expect(posts.map((c) => [c.url, c.body.field_id, c.body.action, c.body.value])).toEqual([
      ["/api/records/r1/review", "name", "confirm", undefined], ["/api/records/r1/review", "age", "correct", "52"]]);
    expect(onChanged).toHaveBeenCalledTimes(2);
  });
});
