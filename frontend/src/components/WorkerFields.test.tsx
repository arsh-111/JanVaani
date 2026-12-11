import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { FormDraft } from "./FormDraft";
import type { FormInfo } from "./FormLibrary";
import { MyDetails } from "./MyDetails";
import { WorkerDetails } from "./WorkerDetails";

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(handler(String(url), init)), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}
const body = (c: { init?: RequestInit }) => JSON.parse(String(c.init!.body));

const FIELDS = [
  { field_id: "asha_name", label: { en: "Name of ASHA" }, type: "text", required: true, value: "Sunita Demo", profile_key: "name",
    can_remember: true, options: [] },
  { field_id: "badge", label: { en: "Badge No." }, type: "text", required: true, value: null, profile_key: "badge_no",
    can_remember: false, options: [] },
  { field_id: "date", label: { en: "Date" }, type: "date", required: true, value: "2026-12-11", profile_key: null,
    can_remember: false, options: [] },
];

describe("Before you start: the interviewer's own details", () => {
  it("shows the profile's values, flags an empty required one, and passes on edits to remember", async () => {
    mockFetch(() => ({ form_id: "f", form_version: 1, fields: FIELDS }));
    const onDone = vi.fn();
    render(<WorkerDetails lang="en" formId="f" onDone={onDone} onCancel={vi.fn()} />);
    expect(await screen.findByTestId("worker-asha_name")).toHaveValue("Sunita Demo");
    expect(screen.getByTestId("worker-date")).toHaveValue("2026-12-11");
    expect(screen.getByRole("status")).toHaveTextContent("1 required detail(s) empty");
    expect(screen.queryByTestId("worker-remember")).toBeNull(); // nothing changed yet
    fireEvent.change(screen.getByTestId("worker-asha_name"), { target: { value: "Sunita Patil" } });
    fireEvent.click(screen.getByTestId("worker-remember"));
    fireEvent.click(screen.getByTestId("worker-continue"));
    expect(onDone).toHaveBeenCalledWith({ values: { asha_name: "Sunita Patil", badge: "", date: "2026-12-11" }, remember: true });
  });

  it("goes straight on when the form has no interviewer questions", async () => {
    mockFetch(() => ({ form_id: "f", form_version: 1, fields: [] }));
    const onDone = vi.fn();
    render(<WorkerDetails lang="en" formId={null} onDone={onDone} onCancel={vi.fn()} />);
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(null));
    expect(screen.queryByTestId("worker-details")).toBeNull();
  });
});

describe("Settings > My details", () => {
  it("edits own details; badge number and district are shown, set by the supervisor", async () => {
    const calls = mockFetch((url, init) => init?.method === "PATCH"
      ? { id: 1, profile: { village: "Kothrud", badge_no: "B-7" } }
      : { id: 1, username: "asha", role: "asha", full_name: "S", profile: { village: "Shivapur", badge_no: "B-7" } });
    render(<MyDetails lang="en" />);
    expect(await screen.findByTestId("my-badge_no")).toHaveTextContent("B-7 · Set by your supervisor");
    expect(screen.getByTestId("my-district").tagName).toBe("SPAN"); // not an input
    fireEvent.change(screen.getByTestId("my-village"), { target: { value: "Kothrud" } });
    fireEvent.click(screen.getByTestId("my-details-save"));
    await waitFor(() => expect(screen.getByTestId("my-details-save")).toHaveTextContent("Saved"));
    const patch = calls.find((c) => c.init?.method === "PATCH")!;
    expect(patch.url).toBe("/api/auth/me/profile");
    expect(body(patch)).toEqual({ village: "Kothrud" });
  });
});

describe("Form review: who answers a question", () => {
  const draft = (): FormInfo => ({
    version: "pdf-x", title: { en: "Survey" }, uploaded: true, draft: true, source: { filename: "s.pdf" },
    scoring: { enabled: false }, warnings: [],
    questions: [
      { id: "surveyor", section: "form", type: "text", label: "Name of the Surveyor", prompt: { en: "Surveyor?" }, page: 1,
        generated: true, applies_if: null, options: [], worker: true, prefill: "user.name", worker_suggested: true },
      { id: "badge", section: "form", type: "text", label: "Badge No.", prompt: { en: "Badge?" }, page: 1, generated: true,
        applies_if: null, options: [] },
    ],
  });

  it("marks suggestions, warns before publishing, and saves Interviewer + the profile detail", async () => {
    const calls = mockFetch(() => draft());
    render(<FormDraft draft={draft()} lang="en" base="/api/forms/s/versions/1" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    expect(screen.getAllByTestId("suggested-tag")).toHaveLength(1);
    fireEvent.click(screen.getAllByTestId("edit-question")[1]);
    fireEvent.click(screen.getByTestId("by-worker"));
    fireEvent.change(screen.getByTestId("prefill-select"), { target: { value: "user.badge_no" } });
    fireEvent.click(screen.getByTestId("save-question"));
    await waitFor(() => expect(calls.some((c) => c.init?.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.init?.method === "PATCH")!;
    expect(patch.url).toBe("/api/forms/s/versions/1/fields/badge");
    expect(body(patch)).toMatchObject({ answered_by: "worker", prefill: "user.badge_no" });
    fireEvent.click(screen.getByTestId("to-translate"));
    fireEvent.click(screen.getByTestId("to-standards"));
    fireEvent.click(screen.getByTestId("to-publish"));
    expect(screen.getByTestId("publish-warn-suggested")).toHaveTextContent("1 interviewer question(s)");
  });
});

describe("Form review: delete a question, AI suggestions", () => {
  const draft = (over: Partial<FormInfo> = {}): FormInfo => ({
    version: "pdf-x", title: { en: "Survey" }, uploaded: true, draft: true, source: { filename: "s.pdf" },
    scoring: { enabled: false }, warnings: [], form_ai: true,
    questions: [
      { id: "office", section: "form", type: "text", label: "FOR OFFICE USE ONLY", prompt: { en: "Office?" }, page: 1,
        generated: true, applies_if: null, options: [], excluded: true, ai: true, ai_note: "office-use heading" },
      { id: "name", section: "form", type: "text", label: "Name of the person", prompt: { en: "What is the person's name?" },
        page: 1, generated: true, applies_if: null, options: [], ai: true },
    ],
    ...over,
  });

  it("deletes after a confirmation, shows why AI left a question out, and runs Tidy with AI", async () => {
    const calls = mockFetch((url) => (url.endsWith("/tidy") ? { ...draft(), ai: { asked: 2, dropped: 1, worker: 0 } } : draft()));
    const onDraft = vi.fn();
    render(<FormDraft draft={draft()} lang="en" base="/api/forms/s/versions/1" onDraft={onDraft} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    expect(screen.getAllByTestId("ai-tag")).toHaveLength(2);
    expect(screen.getByTestId("ai-note")).toHaveTextContent("Left out by AI: office-use heading");
    fireEvent.click(screen.getAllByTestId("delete-question")[0]);
    expect(calls.some((c) => c.init?.method === "DELETE")).toBe(false); // asks first
    fireEvent.click(screen.getByTestId("delete-yes"));
    await waitFor(() => expect(calls.some((c) => c.init?.method === "DELETE")).toBe(true));
    expect(calls.find((c) => c.init?.method === "DELETE")!.url).toBe("/api/forms/s/versions/1/fields/office");
    fireEvent.click(screen.getByTestId("tidy-ai"));
    await waitFor(() => expect(screen.getByText(/AI looked at 2 questions: 1 left out/)).toBeInTheDocument());
    expect(calls.some((c) => c.url === "/api/forms/s/versions/1/tidy" && c.init?.method === "POST")).toBe(true);
  });

  it("has no AI button when form AI is off", () => {
    mockFetch(() => draft());
    render(<FormDraft draft={draft({ form_ai: false })} lang="en" base="/api/forms/s/versions/1" onDraft={vi.fn()} onPublished={vi.fn()} onDiscarded={vi.fn()} />);
    expect(screen.queryByTestId("tidy-ai")).toBeNull();
  });
});
