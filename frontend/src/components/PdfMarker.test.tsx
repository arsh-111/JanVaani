import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PdfMarker, type Box } from "./PdfMarker";
import type { Question } from "./FormLibrary";

// jsdom has no layout: the overlay is 595 x 842 px for a 595 x 842 pt page (1 px = 1 pt)
beforeAll(() => {
  if (!("PointerEvent" in window)) {
    class PE extends MouseEvent { pointerId: number; constructor(type: string, init: PointerEventInit = {}) { super(type, init); this.pointerId = init.pointerId ?? 1; } }
    (window as any).PointerEvent = PE;
  }
  Object.defineProperty(SVGElement.prototype, "getBoundingClientRect", {
    configurable: true, value: () => ({ left: 0, top: 0, width: 595, height: 842, right: 595, bottom: 842, x: 0, y: 0 }),
  });
});

const village: Box = { field_id: "village", page: 0, kind: "text", movable: true, label: "Village", added: false, rect: [250, 104, 540, 128] };
const widget: Box = { field_id: "full_name", page: 0, kind: "widget", movable: false, label: "Full name", added: false, rect: [220, 90, 470, 108] };
const view = { pages: [{ index: 0, width: 595, height: 842, text_layer: true }], boxes: [village, widget],
  missed: [{ page: 0, rect: [50, 230, 250, 250], text: "Blood group of the applicant" }] };
const questions = [{ id: "village", type: "text", options: [] }] as unknown as Question[];

function mockFetch(read = "Blood group") {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const u = String(url);
    const body = u.endsWith("/pages") ? view : u.endsWith("/read") ? { text: read, ocr: false } : { questions: [] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

const drawBox = (el: Element, [x0, y0, x1, y1]: number[]) => {
  fireEvent.pointerDown(el, { clientX: x0, clientY: y0, pointerId: 1 });
  fireEvent.pointerMove(el, { clientX: x1, clientY: y1, pointerId: 1 });
  fireEvent.pointerUp(el, { clientX: x1, clientY: y1, pointerId: 1 });
};
const body = (c: { init?: RequestInit }) => JSON.parse(String(c.init!.body));

describe("PdfMarker: mark on the PDF what the reader missed", () => {
  it("shows found answer places, fixed places and possibly-missed text on the page image", async () => {
    mockFetch();
    render(<PdfMarker base="/api/forms/s/versions/1" lang="en" source="en" questions={questions} onDraft={vi.fn()} />);
    expect(await screen.findAllByTestId("found-box")).toHaveLength(2);
    expect(screen.getAllByTestId("missed-region")).toHaveLength(1);
    expect(screen.getByRole("img")).toHaveAttribute("src", expect.stringContaining("/api/forms/s/versions/1/pages/0.png?dpi=110"));
    expect(screen.getByTestId("marker-page")).toHaveTextContent("Page 1 of 1");
  });

  it("draws the question box (its words are read in), then the answer box, and saves both", async () => {
    const calls = mockFetch("Blood group of the applicant");
    const onDraft = vi.fn();
    render(<PdfMarker base="/b" lang="en" source="en" questions={questions} onDraft={onDraft} />);
    const svg = await screen.findByTestId("marker-svg");
    fireEvent.click(screen.getByTestId("mark-new"));
    expect(screen.getByTestId("marker-stage")).toHaveTextContent("Draw a box around the question");
    drawBox(svg, [50, 230, 250, 250]);
    await waitFor(() => expect(screen.getByTestId("marker-label")).toHaveValue("Blood group of the applicant"));
    expect(body(calls.find((c) => c.url === "/b/pages/0/read")!)).toEqual({ rect: [50, 230, 250, 250] });
    expect(screen.getByTestId("marker-stage")).toHaveTextContent("Draw the box where the answer is written");
    expect(screen.getByTestId("marker-save")).toBeDisabled();
    drawBox(svg, [260, 232, 520, 250]);
    fireEvent.click(screen.getByTestId("marker-save"));
    await waitFor(() => expect(onDraft).toHaveBeenCalled());
    const post = calls.find((c) => c.url === "/b/fields")!;
    expect(body(post)).toEqual({ label: { en: "Blood group of the applicant" }, type: "text",
      place: { page: 0, label_rect: [50, 230, 250, 250], rect: [260, 232, 520, 250] } });
  });

  it("a tap on an amber area takes it as the question; printed options get one box each", async () => {
    const calls = mockFetch("Bus");
    render(<PdfMarker base="/b" lang="en" source="mr" questions={questions} onDraft={vi.fn()} />);
    const svg = await screen.findByTestId("marker-svg");
    fireEvent.click(screen.getByTestId("mark-new"));
    fireEvent.pointerDown(screen.getByTestId("missed-region"), { clientX: 60, clientY: 240 });
    expect(screen.getByTestId("marker-label")).toHaveValue("Blood group of the applicant");
    fireEvent.change(screen.getByTestId("marker-type"), { target: { value: "choice" } });
    expect(screen.getByTestId("marker-stage")).toHaveTextContent("Draw a box around each printed option");
    drawBox(svg, [148, 270, 170, 283]);
    await waitFor(() => expect(screen.getAllByTestId("marker-option")[0]).toHaveValue("Bus"));
    drawBox(svg, [198, 270, 226, 283]);
    await waitFor(() => expect(screen.getAllByTestId("marker-option")).toHaveLength(2));
    fireEvent.change(screen.getAllByTestId("marker-option")[1], { target: { value: "सायकल" } });
    fireEvent.click(screen.getByTestId("marker-save"));
    await waitFor(() => expect(calls.some((c) => c.url === "/b/fields")).toBe(true));
    const spec = body(calls.find((c) => c.url === "/b/fields")!);
    expect(spec.label).toEqual({ mr: "Blood group of the applicant" }); // written in the form's language by default
    expect(spec.options).toEqual([{ label: { mr: "Bus" } }, { label: { mr: "सायकल" } }]);
    expect(spec.place.option_rects).toEqual([[148, 270, 170, 283], [198, 270, 226, 283]]);
  });

  it("moves and resizes a misplaced answer box", async () => {
    const calls = mockFetch();
    render(<PdfMarker base="/b" lang="en" source="en" questions={questions} onDraft={vi.fn()} />);
    await screen.findAllByTestId("found-box");
    const box = screen.getAllByTestId("found-box").find((g) => g.getAttribute("data-field") === "village")!;
    fireEvent.pointerDown(box, { clientX: 300, clientY: 110 });
    expect(screen.getByTestId("marker-stage")).toHaveTextContent("Drag the box to move it");
    const body0 = screen.getByTestId("edit-rect-answer").querySelector("rect")!;
    act(() => {
      fireEvent.pointerDown(body0, { clientX: 300, clientY: 110 });
      fireEvent.pointerMove(body0, { clientX: 310, clientY: 410 });
      fireEvent.pointerUp(body0, { clientX: 310, clientY: 410 });
    });
    const corner = screen.getAllByTestId("resize-handle")[3]; // bottom right
    act(() => {
      fireEvent.pointerDown(corner, { clientX: 550, clientY: 428 });
      fireEvent.pointerMove(corner, { clientX: 560, clientY: 440 });
      fireEvent.pointerUp(corner, { clientX: 560, clientY: 440 });
    });
    fireEvent.click(screen.getByTestId("marker-save"));
    await waitFor(() => expect(calls.some((c) => c.init?.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.init?.method === "PUT")!;
    expect(put.url).toBe("/b/fields/village/place");
    expect(body(put)).toEqual({ page: 0, rect: [260, 404, 560, 440] });
  });

  it("explains that fixed places cannot be moved", async () => {
    mockFetch();
    render(<PdfMarker base="/b" lang="en" source="en" questions={questions} onDraft={vi.fn()} />);
    await screen.findAllByTestId("found-box");
    fireEvent.pointerDown(screen.getAllByTestId("found-box").find((g) => g.getAttribute("data-field") === "full_name")!);
    expect(screen.getByRole("alert")).toHaveTextContent("fixed by the PDF");
    expect(screen.queryByTestId("marker-panel")).toBeNull();
  });
});
