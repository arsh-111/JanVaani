import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { OfficialForm, type FormInfo } from "./OfficialForm";

const info = (over: Partial<FormInfo> = {}): FormInfo => ({
  version: "pdf-abc", title: { en: "CBAC" }, uploaded: false,
  source: { filename: "cbac_official.pdf", page_count: 4, form_pages: [2, 3] },
  scoring: { high_risk_above: 4 }, warnings: [],
  questions: [
    { id: "a2_tobacco", section: "Part A: Risk Assessment", type: "choice", label: "2. Do you smoke…", page: 3, generated: false,
      prompt: { en: "Do you smoke?", mr: "तुम्ही धूम्रपान करता का?" }, applies_if: null,
      options: [{ label: "Never", score: 0, on_pdf: true }, { label: "Daily", score: 2, on_pdf: true }] },
    { id: "b2_breast_lump", section: "B2: Women only", type: "yesno", label: "Lump in the breast", page: 4, generated: false,
      prompt: { en: "Lump?" }, applies_if: { field: "sex", equals: "F" }, applies_text: { en: "Sex = Female" }, options: [] },
    { id: "b1_chest_pain", section: "B1: Women and Men", type: "yesno", label: "Chest pain", page: 4, generated: true,
      prompt: { en: "Do you have chest pain?" }, applies_if: null, options: [] },
  ],
  ...over,
});

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const body = handler(String(url), init);
    const status = (body as any)?.__status ?? 200;
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

describe("OfficialForm (questionnaire read from the official PDF)", () => {
  it("shows what was read from the PDF, grouped by section, with scores and skip logic", async () => {
    mockFetch(() => info());
    render(<OfficialForm lang="en" />);
    expect(await screen.findByTestId("questions-read")).toHaveTextContent("3 questions read from 2 form pages");
    fireEvent.click(screen.getByRole("button", { name: /▸ 3/ }));
    const list = screen.getByTestId("question-list");
    expect(list).toHaveTextContent("Part A: Risk Assessment");
    expect(list).toHaveTextContent("Daily = 2");
    expect(list).toHaveTextContent("only if Sex = Female"); // the form's own condition, not a fixed "women only"
    expect(list).toHaveTextContent("new: not in the lexicon");
    expect(screen.getByRole("link", { name: "Alignment overlay" }).getAttribute("href")).toContain("/api/forms/official/overlay.pdf");
  });

  it("uploads a PDF as the raw body and opens it as a draft to review", async () => {
    const calls = mockFetch((url, init) => (init?.method === "POST" ? info({ uploaded: true, draft: true, source: { filename: "new.pdf", form_pages: [0] } })
      : url === "/api/forms/draft" ? { __status: 404, detail: "No draft form" } : info()));
    render(<OfficialForm lang="mr" />);
    await screen.findByTestId("questions-read");
    const file = new File(["%PDF-1.5"], "new.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByTestId("pdf-input"), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("3 प्रश्न वाचले"));
    expect(screen.getByTestId("form-draft")).toHaveTextContent("new.pdf"); // review before it is used
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(post.url).toBe("/api/forms/official");
    expect((post.init!.headers as Record<string, string>)["X-Filename"]).toBe("new.pdf");
    expect(post.init!.body).toBe(file);
  });

  it("explains a rejected PDF (e.g. a scan without text)", async () => {
    mockFetch((_url, init) => (init?.method === "POST" ? { __status: 422, detail: "No questions found in this PDF. Its pages are scanned images" } : info()));
    render(<OfficialForm lang="en" />);
    await screen.findByTestId("questions-read");
    fireEvent.change(screen.getByTestId("pdf-input"), { target: { files: [new File(["x"], "scan.pdf")] } });
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("scanned images"));
  });
});
