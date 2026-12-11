import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ExportPanel } from "./ExportPanel";
import { ReaderNotes } from "./FormDraft";
import { FormLibrary, type FormInfo, type LibraryForm } from "./FormLibrary";
import { PAGE, Supervisor } from "./Supervisor";

const draftOnly: LibraryForm = {
  form_id: "se", version: null, title: { en: "SE" }, short_title: { en: "SE" }, status: "active", question_count: 244, builtin: false,
  groups: [], versions: [{ form_id: "se", version: 1, status: "draft", builtin: false, filename: "se.pdf", question_count: 244 }],
};
const draftInfo: FormInfo = {
  version: "pdf-se", title: { en: "SE household listing" }, uploaded: true, draft: true, status: "draft", form_id: "se", library_version: 1,
  source: { filename: "se.pdf" }, scoring: { enabled: false }, warnings: [], questions: [],
};

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(handler(String(url), init) ?? []), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

afterEach(() => { location.hash = ""; });

describe("Supervisor workspace", () => {
  it("shows one section at a time, follows the URL and counts what needs review", async () => {
    mockFetch((url) => (url === "/api/records/counts" ? { review: 1, all: 1, drafts: 0 }
      : url.startsWith("/api/records") ? [{ id: "r1", status: "review", flags: [], name: "Kavita", asha: "Sunita",
        score: 0, created_at: "2026-12-10T10:00:00Z", locked: false, to_review: 2 }] : []));
    render(<Supervisor lang="en" />);
    expect(await screen.findByTestId("section-interviews")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("nav-interviews")).toHaveTextContent("1"));
    expect(screen.getByTestId("nav-interviews")).toHaveAttribute("aria-current", "page");
    expect(screen.queryByTestId("export-panel")).toBeNull();
    act(() => { location.hash = "#export"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
    expect(await screen.findByTestId("export-panel")).toBeInTheDocument();
    expect(screen.queryByTestId("record-row")).toBeNull();
    expect(screen.getByTestId("nav-export")).toHaveAttribute("aria-current", "page");
  });

  it("keeps Remove behind a 'more actions' menu on each interview", async () => {
    mockFetch((url) => (url.startsWith("/api/records") ? [{ id: "r1", status: "review", flags: [], name: "Kavita", asha: "Sunita",
      score: 0, created_at: "2026-12-10T10:00:00Z", locked: false }] : []));
    render(<Supervisor lang="en" />);
    const row = await screen.findByTestId("record-row");
    expect(within(row).getByLabelText("More actions: Kavita")).toBeInTheDocument();
    fireEvent.click(within(row).getByTestId("remove-record"));
    expect(screen.getByTestId("remove-dialog")).toBeInTheDocument();
  });
});

describe("Interview list paging", () => {
  it("asks for one page and fetches the next after the last row on Show more", async () => {
    const row = (i: number) => ({ id: `r${String(i).padStart(3, "0")}`, status: "submitted", flags: [], name: `P${i}`, asha: "Sunita",
      score: 0, created_at: `2026-12-10T10:${String(59 - (i % 60)).padStart(2, "0")}:00+00:00`, locked: true, to_review: 0 });
    const calls = mockFetch((url) => {
      if (url === "/api/records/counts") return { review: 0, all: PAGE + 1, drafts: 0 };
      if (url.includes("before=")) return [row(PAGE)];
      return Array.from({ length: PAGE }, (_, i) => row(i));
    });
    render(<Supervisor lang="en" />);
    fireEvent.click(await screen.findByTestId("view-all"));
    await waitFor(() => expect(screen.getAllByTestId("record-row")).toHaveLength(PAGE));
    fireEvent.click(screen.getByTestId("load-more"));
    await waitFor(() => expect(screen.getAllByTestId("record-row")).toHaveLength(PAGE + 1));
    const next = calls.map((c) => c.url).find((u) => u.includes("before="))!;
    expect(next).toContain(`limit=${PAGE}`);
    expect(next).toContain(`before_id=r${String(PAGE - 1).padStart(3, "0")}`);
    expect(screen.queryByTestId("load-more")).toBeNull();  // a short page: nothing more
  });
});

describe("Forms section", () => {
  it("a draft-only form can be archived from the list", async () => {
    const calls = mockFetch((url) => (url === "/api/forms" ? [draftOnly] : { form_id: "se", status: "archived" }));
    render(<FormLibrary lang="en" />);
    fireEvent.click(await screen.findByTestId("archive-form"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/forms/se/archive")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url === "/api/forms/se/archive")!.init!.body))).toEqual({ archived: true });
  });

  it("opens a draft as a screen of its own, with Back and Archive", async () => {
    let status = "active";
    const calls = mockFetch((url) => {
      if (url === "/api/forms") return [{ ...draftOnly, status }];
      if (url.endsWith("/archive")) { status = "archived"; return { form_id: "se", status }; }
      return draftInfo;
    });
    render(<FormLibrary lang="en" />);
    fireEvent.click(await screen.findByTestId("review-draft"));
    expect(await screen.findByTestId("form-draft")).toHaveTextContent("SE household listing");
    expect(screen.queryByTestId("form-list")).toBeNull(); // the list makes way for the form being reviewed
    fireEvent.click(screen.getByTestId("archive-form"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/forms/se/archive")).toBe(true));
    expect(await screen.findByText("archived")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("back-to-forms"));
    expect(await screen.findByTestId("form-list")).toBeInTheDocument();
  });

  it("folds the PDF reader's notes, each once, with links shortened", () => {
    const err = "translation to mr failed: Client error '429' for url 'https://api.example.org/translate' see https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/429";
    render(<ReaderNotes lang="en" warnings={[err, err, "Fillable PDF: check the labels"]} />);
    expect(screen.getByTestId("reader-notes")).toHaveTextContent("3 notes from reading the PDF (2 different)");
    const notes = screen.getAllByTestId("reader-note");
    expect(notes).toHaveLength(2);
    expect(notes[0]).toHaveTextContent("api.example.org");
    expect(notes[0]).not.toHaveTextContent("/en-US/docs");
    expect(notes[0]).toHaveTextContent("×2");
  });
});

describe("Export section", () => {
  it("lists recent exports from the audit trail", async () => {
    mockFetch((url) => (url === "/api/exports/log" ? [
      { id: 2, user_id: 2, record_id: null, created_at: "2026-12-10T10:00:00Z", detail: { format: "abdm", records: 4, skipped: { no_consent: 1 } } },
      { id: 1, user_id: 2, record_id: "abcdef123456", created_at: "2026-12-09T10:00:00Z", detail: { format: "csv", records: 1 } },
    ] : []));
    render(<ExportPanel lang="en" />);
    const rows = await screen.findAllByTestId("export-log-row");
    expect(rows[0]).toHaveTextContent("ABDM (NRCeS)");
    expect(rows[0]).toHaveTextContent("4 records · 1 skipped");
    expect(rows[1]).toHaveTextContent("#abcdef12");
  });
});
