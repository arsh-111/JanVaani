import { fireEvent, render, screen } from "@testing-library/react";
import { initialState, reducer, type State } from "../lib/sessionMachine";
import { ReviewModal } from "./ReviewModal";

const server = (s: State, event: Record<string, unknown>) => reducer(s, { type: "server", event });

describe("resume after Stop", () => {
  it("'resumed' leaves the review phase so the next question is shown again", () => {
    let s = reducer(initialState, { type: "start", recordId: "r1" });
    s = server(s, { type: "session", stt: { active: "mock" }, mock: true });
    s = server(s, { type: "done", text: "done", texts: {}, issues: [], answers: {}, field_meta: {}, score: {}, warnings: [], flags: [] });
    expect(s.phase).toBe("review");
    // without "resumed" a question would stay hidden behind the finished screen
    expect(server(s, { type: "question", field_id: "age", text: "Age?", lang: "en" }).phase).toBe("review");
    s = server(s, { type: "resumed" });
    expect(s.phase).toBe("listening");
    expect(s.done).toBeNull();
    s = server(s, { type: "question", field_id: "age", text: "Age?", lang: "en" });
    expect(s.phase).toBe("listening");
    expect(s.question?.field_id).toBe("age");
  });
});

function mockRecord(locked: boolean) {
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({
    id: "r1", locked, items: [], issues: [], flags: [], warnings: [],
    score: { total: 0, high_risk: false, actions: [], symptom_yes: [] },
  }), { status: 200, headers: { "content-type": "application/json" } })) as never;
}

describe("Review modal: Resume interview", () => {
  it("is offered while questions are open and calls onResume", async () => {
    mockRecord(false);
    const onResume = vi.fn();
    render(<ReviewModal recordId="r1" lang="en" onClose={vi.fn()} onPdf={vi.fn()} onSubmitted={vi.fn()} onResume={onResume} />);
    const btn = await screen.findByTestId("review-resume");
    expect(btn).toHaveTextContent("Resume interview");
    fireEvent.click(btn);
    expect(onResume).toHaveBeenCalledTimes(1);
  });

  it("is not offered when nothing is left to ask, or after submit", async () => {
    mockRecord(false);
    const { unmount } = render(<ReviewModal recordId="r1" lang="en" onClose={vi.fn()} onPdf={vi.fn()} onSubmitted={vi.fn()} />);
    await screen.findByTestId("confirm-save");
    expect(screen.queryByTestId("review-resume")).toBeNull();
    unmount();
    mockRecord(true);
    render(<ReviewModal recordId="r1" lang="en" onClose={vi.fn()} onPdf={vi.fn()} onSubmitted={vi.fn()} onResume={vi.fn()} />);
    await screen.findByTestId("download-pdf");
    expect(screen.queryByTestId("review-resume")).toBeNull();
  });

  it("is translated", async () => {
    mockRecord(false);
    render(<ReviewModal recordId="r1" lang="mr" onClose={vi.fn()} onPdf={vi.fn()} onSubmitted={vi.fn()} onResume={vi.fn()} />);
    expect(await screen.findByTestId("review-resume")).toHaveTextContent("मुलाखत पुन्हा सुरू करा");
  });
});
