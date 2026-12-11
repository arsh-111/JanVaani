import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { FormLibrary, type FormInfo, type LibraryForm } from "./FormLibrary";

const lib: LibraryForm[] = [
  { form_id: "cbac", version: 1, title: { en: "CBAC" }, short_title: { en: "CBAC" }, status: "active", question_count: 44, builtin: true,
    groups: [], default: true, versions: [{ form_id: "cbac", version: 1, status: "published", builtin: true, filename: "cbac.pdf", question_count: 44 }] },
  { form_id: "census", version: null, title: { en: "Census" }, short_title: { en: "Census of India 2011" }, status: "active", question_count: 40,
    builtin: false, groups: [], versions: [{ form_id: "census", version: 1, status: "draft", builtin: false, filename: "census.pdf", question_count: 40 }] },
];
const version = (over: Partial<FormInfo> = {}): FormInfo => ({
  version: "pdf-x", title: { en: "CBAC" }, uploaded: false, source: { filename: "cbac.pdf", form_pages: [2, 3] },
  scoring: { high_risk_above: 4 }, warnings: [], form_id: "cbac", library_version: 1, status: "published",
  questions: [{ id: "a2_tobacco", section: "Part A", type: "choice", label: "Do you smoke", page: 3, generated: false, prompt: { en: "Smoke?" },
    applies_if: null, options: [{ label: "Daily", score: 2, on_pdf: true }] }],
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

describe("FormLibrary (supervisor)", () => {
  it("lists published forms and drafts; opens a published version with its PDFs", async () => {
    mockFetch((url) => (url === "/api/forms" ? lib : version()));
    render(<FormLibrary lang="en" />);
    const rows = await screen.findAllByTestId("form-row");
    expect(rows[0]).toHaveTextContent("published v1");
    expect(rows[1]).toHaveTextContent("draft v1");
    fireEvent.click(screen.getByTestId("open-form"));
    expect(await screen.findByTestId("published-form")).toHaveTextContent("Do you smoke");
    expect(screen.getByRole("link", { name: "Alignment overlay" }).getAttribute("href")).toContain("/api/forms/cbac/versions/1/overlay.pdf");
  });

  it("uploads a PDF as the raw body and opens the new draft for review", async () => {
    const calls = mockFetch((url, init) => (init?.method === "POST"
      ? version({ form_id: "census", status: "draft", draft: true, title: { en: "Census" }, source: { filename: "census.pdf" } })
      : url === "/api/forms" ? lib : version()));
    render(<FormLibrary lang="en" />);
    await screen.findAllByTestId("form-row");
    const file = new File(["%PDF-1.5"], "census.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByTestId("pdf-input"), { target: { files: [file] } });
    expect(await screen.findByTestId("form-draft")).toHaveTextContent("census.pdf");
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(post.url).toBe("/api/forms?ai=0");
    expect(screen.getByTestId("upload-progress")).toHaveTextContent("1 questions read");
    expect(screen.queryByTestId("prog-ai")).toBeNull(); // form AI off: no AI step
    expect((post.init!.headers as Record<string, string>)["X-Filename"]).toBe("census.pdf");
    expect(post.init!.body).toBe(file);
  });

  it("shows each step of reading a PDF, then the AI tidy, in a progress window", async () => {
    const draft = version({ form_id: "census", status: "draft", draft: true, form_ai: true, source: { filename: "census.pdf" } });
    const calls = mockFetch((url, init) => (init?.method === "POST"
      ? (url.endsWith("/tidy") ? { ...draft, ai: { asked: 1, dropped: 0, worker: 0 } } : draft)
      : url === "/api/forms" ? lib : version()));
    render(<FormLibrary lang="en" />);
    await screen.findAllByTestId("form-row");
    fireEvent.change(screen.getByTestId("pdf-input"), { target: { files: [new File(["%PDF"], "census.pdf")] } });
    expect(await screen.findByTestId("prog-note")).toHaveTextContent("AI looked at 1 questions");
    expect(screen.getByTestId("prog-read")).toHaveAttribute("data-state", "done");
    expect(screen.getByTestId("prog-ai")).toHaveAttribute("data-state", "done");
    expect(calls.map((c) => c.url)).toContain("/api/forms/census/versions/1/tidy");
    fireEvent.click(screen.getByTestId("prog-review"));
    expect(screen.queryByTestId("upload-progress")).toBeNull();
    expect(screen.getByTestId("form-draft")).toBeInTheDocument();
  });

  it("explains a rejected PDF", async () => {
    mockFetch((url, init) => (init?.method === "POST" ? { __status: 422, detail: "No questions found in this PDF. Its pages are scanned images" }
      : url === "/api/forms" ? lib : version()));
    render(<FormLibrary lang="en" />);
    await screen.findAllByTestId("form-row");
    fireEvent.change(screen.getByTestId("pdf-input"), { target: { files: [new File(["x"], "scan.pdf")] } });
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("scanned images"));
  });
});
