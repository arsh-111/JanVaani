import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { FormDraft } from "./FormDraft";
import type { FormInfo } from "./FormLibrary";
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

const STD = { health: false, fields: {}, roles: { patient_name: "Name of the person" }, sections: { body: "Body Measurement" }, questions: [] };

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
    const calls = mockFetch((url) => (url.endsWith("/publish") ? { ...draft(), draft: false } : url.endsWith("/standards") ? STD : draft()));
    const onDraft = vi.fn(), onPublished = vi.fn();
    render(<FormDraft draft={draft()} lang="en" base="/api/forms/ration/versions/1" onDraft={onDraft} onPublished={onPublished} onDiscarded={vi.fn()} />);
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
    expect(patch.url).toBe("/api/forms/ration/versions/1/fields/form_full_name");
    const body = JSON.parse(String(patch.init!.body));
    expect(body.label.en).toBe("Applicant's full name");
    expect(body.prompts.mr).toBe("अर्जदाराचे पूर्ण नाव काय आहे?");
    expect(body.required).toBe(true);
    expect(body.include).toBe(true);
    fireEvent.click(screen.getByTestId("to-translate"));
    fireEvent.click(screen.getByTestId("to-standards"));
    fireEvent.click(screen.getByTestId("to-publish"));
    expect(screen.getByTestId("publish-summary")).toHaveTextContent("3 questions will be asked");
    fireEvent.click(screen.getByTestId("publish-form"));
    await waitFor(() => expect(onPublished).toHaveBeenCalled());
    expect(calls.some((c) => c.url === "/api/forms/ration/versions/1/publish" && c.init?.method === "POST")).toBe(true);
  });

  it("choice options can be added; scored questions keep the PDF's type and options", () => {
    mockFetch(() => draft());
    render(<FormDraft draft={draft()} lang="en" base="/api/forms/ration/versions/1" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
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

describe("FormDraft: one-time translation, through this app's server", () => {
  it("translates from the printed language and says what is left", async () => {
    const calls = mockFetch((url) => (url.endsWith("/translate")
      ? { ...draft(), untranslated: 1, translation: { from_memory: 2, machine: 0, remaining: 3, model_installed: false } } : draft()));
    const onDraft = vi.fn();
    render(<FormDraft draft={draft({ untranslated: 3, source_lang: "mr" })} lang="en" base="/api/forms/ration/versions/1" onDraft={onDraft}
      onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    expect(screen.getByTestId("step-translate")).toHaveTextContent("3"); // the step shows what is left
    fireEvent.click(screen.getByTestId("step-translate"));
    expect(screen.getByTestId("untranslated-count")).toHaveTextContent("3 questions still need");
    expect(screen.getByTestId("panel-translate")).toHaveTextContent("into English + Hindi"); // printed in Marathi
    fireEvent.click(screen.getByTestId("translate-local"));
    await waitFor(() => expect(screen.getByTestId("translate-note")).toHaveTextContent("2 from earlier forms"));
    expect(screen.getByTestId("translate-note")).toHaveTextContent("local translation model is not installed");
    expect(calls.every((c) => c.url.startsWith("/api/"))).toBe(true); // only this app's own server is called
  });

  it("household blocks: per-person questions are marked and the member limit can be changed", async () => {
    const calls = mockFetch(() => draft());
    const d = draft({ groups: [{ id: "member", max: 8, rows: 8, count_field: "household_size" }],
      questions: [{ id: "q2_name", section: "Members", type: "text", label: "Name of the person", prompt: { en: "Name?" }, page: 1,
        generated: true, group: "member", needs_review: true, applies_if: null, options: [], untranslated: ["hi", "mr"] }] });
    render(<FormDraft draft={d} lang="en" base="/api/forms/census/versions/1" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    const row = screen.getByTestId("draft-question");
    expect(row).toHaveTextContent("asked for each person");
    expect(row).toHaveTextContent("check: read by OCR");
    expect(row).toHaveTextContent("needs hi, mr");
    fireEvent.change(screen.getByTestId("group-max"), { target: { value: "16" } });
    fireEvent.click(screen.getByText("Save"));
    await waitFor(() => expect(calls.some((c) => c.init?.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.init?.method === "PATCH")!;
    expect(patch.url).toBe("/api/forms/census/versions/1");
    expect(JSON.parse(String(patch.init!.body))).toEqual({ group_max: { member: 16 } });
  });
});

describe("FormDraft: what the reader missed", () => {
  it("adds a question in the form's own language, with options", async () => {
    const calls = mockFetch(() => draft());
    const onDraft = vi.fn();
    render(<FormDraft draft={draft({ source_lang: "mr" })} lang="en" base="/api/forms/ration/versions/1" onDraft={onDraft}
      onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    fireEvent.click(screen.getByTestId("add-question"));
    expect(screen.getByTestId("new-lang")).toHaveValue("mr");
    fireEvent.change(screen.getByTestId("new-label"), { target: { value: "रेशन कार्डचा रंग" } });
    fireEvent.change(screen.getByTestId("new-type"), { target: { value: "choice" } });
    expect(screen.getByTestId("add-question-save")).toBeDisabled(); // a choice needs two options
    const [a, b] = screen.getAllByTestId("new-option");
    fireEvent.change(a, { target: { value: "पिवळा" } });
    fireEvent.change(b, { target: { value: "केशरी" } });
    fireEvent.click(screen.getByTestId("add-question-save"));
    await waitFor(() => expect(onDraft).toHaveBeenCalled());
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(post.url).toBe("/api/forms/ration/versions/1/fields");
    expect(JSON.parse(String(post.init!.body))).toEqual({ label: { mr: "रेशन कार्डचा रंग" }, type: "choice", required: false,
      options: [{ label: { mr: "पिवळा" } }, { label: { mr: "केशरी" } }] });
  });

  it("marks added questions and lets the supervisor see only those to check", () => {
    mockFetch(() => draft());
    const d = draft({ questions: [
      { ...draft().questions[0], needs_review: true },
      { ...draft().questions[1], id: "added_colour", added: true },
    ] });
    render(<FormDraft draft={d} lang="en" base="/b" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    expect(screen.getByTestId("read-summary")).toHaveTextContent("2 questions read · 1 to check · 1 added by you · 0 left out");
    expect(screen.getByTestId("added-tag")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("only-check"));
    expect(screen.getAllByTestId("draft-question")).toHaveLength(1);
  });

  it("the supervisor can say which language the PDF is printed in", async () => {
    const calls = mockFetch(() => draft({ source_lang: "hi" }));
    render(<FormDraft draft={draft()} lang="en" base="/b" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    fireEvent.click(screen.getByTestId("step-translate"));
    fireEvent.change(screen.getByTestId("source-lang"), { target: { value: "hi" } });
    await waitFor(() => expect(calls.some((c) => c.init?.method === "PATCH")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.init?.method === "PATCH")!.init!.body))).toEqual({ source_lang: "hi" });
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
