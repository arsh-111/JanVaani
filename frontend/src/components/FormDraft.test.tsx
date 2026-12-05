import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { FormDraft } from "./FormDraft";
import type { FormInfo } from "./OfficialForm";
import { ReviewModal } from "./ReviewModal";

const draft = (over: Partial<FormInfo> = {}): FormInfo => ({
  version: "pdf-x", title: { en: "Household Ration Card Application" }, uploaded: true, draft: true,
  source: { filename: "ration.pdf", form_pages: [0] }, scoring: { enabled: false }, warnings: ["Fillable PDF: check the labels"],
  questions: [
    { id: "form_full_name", section: "form", type: "text", kind: "person_name", label: "Full name", labels: { en: "Full name" },
      prompt: { en: "What is the full name?" }, page: 1, generated: true, required: false, fillable: true, options: [], applies_if: null },
    { id: "form_category", section: "form", type: "choice", label: "Category", labels: { en: "Category" }, prompt: { en: "Category?" },
      page: 1, generated: true, fillable: true, applies_if: null,
      options: [{ value: "apl", label: "APL", labels: { en: "APL" }, score: null, on_pdf: true },
        { value: "bpl", label: "BPL", labels: { en: "BPL" }, score: null, on_pdf: true }] },
    { id: "a2_tobacco", section: "A", type: "choice", label: "Tobacco", prompt: { en: "Tobacco?" }, page: 1, generated: false,
      scored: true, applies_if: null, options: [{ value: "never", label: "Never", score: 0, on_pdf: true }] },
  ],
  ...over,
});

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(handler(String(url), init)), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

describe("FormDraft: review a newly read form before publishing", () => {
  it("edits a question's wording, type, required and inclusion, then publishes", async () => {
    const calls = mockFetch((url) => (url.endsWith("/publish") ? { ...draft(), draft: false } : draft()));
    const onDraft = vi.fn(), onPublished = vi.fn();
    render(<FormDraft draft={draft()} lang="en" onDraft={onDraft} onPublished={onPublished} onDiscarded={vi.fn()} />);
    expect(screen.getByTestId("form-draft")).toHaveTextContent("Fillable PDF: check the labels");
    fireEvent.click(screen.getAllByTestId("edit-question")[0]);
    fireEvent.change(screen.getByTestId("label-en"), { target: { value: "Applicant's full name" } });
    fireEvent.change(screen.getByTestId("prompt-mr"), { target: { value: "अर्जदाराचे पूर्ण नाव काय आहे?" } });
    fireEvent.change(screen.getByTestId("type-select"), { target: { value: "text" } });
    fireEvent.change(screen.getByTestId("kind-select"), { target: { value: "person_name" } });
    fireEvent.click(screen.getByTestId("required-check"));
    fireEvent.click(screen.getByTestId("save-question"));
    await waitFor(() => expect(onDraft).toHaveBeenCalled());
    const patch = calls.find((c) => c.init?.method === "PATCH")!;
    expect(patch.url).toBe("/api/forms/draft/fields/form_full_name");
    const body = JSON.parse(String(patch.init!.body));
    expect(body.label.en).toBe("Applicant's full name");
    expect(body.prompts.mr).toBe("अर्जदाराचे पूर्ण नाव काय आहे?");
    expect(body.required).toBe(true);
    expect(body.include).toBe(true);
    fireEvent.click(screen.getByTestId("publish-form"));
    await waitFor(() => expect(onPublished).toHaveBeenCalled());
    expect(calls.some((c) => c.url === "/api/forms/draft/publish" && c.init?.method === "POST")).toBe(true);
  });

  it("choice options can be added; scored questions keep the PDF's type and options", () => {
    mockFetch(() => draft());
    render(<FormDraft draft={draft()} lang="en" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    fireEvent.click(screen.getAllByTestId("edit-question")[1]);
    expect(screen.getAllByTestId("option-input")).toHaveLength(2);
    fireEvent.click(screen.getByTestId("add-option"));
    expect(screen.getAllByTestId("option-input")).toHaveLength(3);
    fireEvent.click(screen.getByText("Cancel"));
    fireEvent.click(screen.getAllByTestId("edit-question")[2]);
    expect(screen.queryByTestId("type-select")).toBeNull();
    expect(screen.queryByTestId("option-input")).toBeNull();
    expect(screen.getAllByTestId("draft-question")[2]).toHaveTextContent("scored: from the PDF");
  });
});

describe("Review: forms without scoring", () => {
  it("shows no score card, and action texts come from the form", async () => {
    const rec = (score: Record<string, unknown>) => ({
      id: "r1", locked: false, items: [], issues: [], flags: [], warnings: [{ field_id: "age", message: "Age below 18: not eligible" }],
      score: { items: {}, total: 0, high_risk: false, actions: [], symptom_yes: [], ...score },
    });
    mockFetch(() => rec({ enabled: false }));
    const { unmount } = render(<ReviewModal recordId="r1" lang="en" onClose={vi.fn()} onPdf={vi.fn()} onSubmitted={vi.fn()} />);
    expect(await screen.findByText(/Age below 18: not eligible/)).toBeInTheDocument();
    expect(screen.queryByTestId("score-card")).toBeNull();
    unmount();
    mockFetch(() => rec({ enabled: true, total: 5, high_risk: true, actions: ["refer"], action_texts: { refer: { en: "Refer to the PHC", mr: "PHC कडे पाठवा" } } }));
    render(<ReviewModal recordId="r1" lang="mr" onClose={vi.fn()} onPdf={vi.fn()} onSubmitted={vi.fn()} />);
    expect(await screen.findByTestId("score-card")).toHaveTextContent("PHC कडे पाठवा");
  });
});
