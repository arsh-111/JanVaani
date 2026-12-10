import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ConsentDialog, NOTICE_VERSION } from "./ConsentDialog";
import { StandardsMap } from "./StandardsMap";

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: any, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(handler(String(url), init)), { status: 200, headers: { "content-type": "application/json" } });
  }) as any;
  return calls;
}

describe("ConsentDialog", () => {
  it("cannot start without the family's agreement; sharing is a separate choice", () => {
    const onAgree = vi.fn();
    render(<ConsentDialog lang="mr" onAgree={onAgree} onCancel={vi.fn()} />);
    expect(screen.getByTestId("consent-agree")).toBeDisabled();
    expect(screen.getByTestId("consent-share")).toBeDisabled();
    fireEvent.click(screen.getByTestId("consent-screening"));
    fireEvent.click(screen.getByTestId("consent-agree"));
    expect(onAgree).toHaveBeenCalledWith({ screening: true, share: false, notice_version: NOTICE_VERSION, language: "mr" });
  });

  it("records sharing when ticked", () => {
    const onAgree = vi.fn();
    render(<ConsentDialog lang="en" onAgree={onAgree} onCancel={vi.fn()} />);
    fireEvent.click(screen.getByTestId("consent-screening"));
    fireEvent.click(screen.getByTestId("consent-share"));
    fireEvent.click(screen.getByTestId("consent-agree"));
    expect(onAgree.mock.calls[0][0].share).toBe(true);
  });
});

describe("StandardsMap", () => {
  const std = (fields = {}) => ({
    health: true, fields, roles: { patient_name: "Name of the person", observation: "Health observation" },
    sections: { body: "Body Measurement" }, questions: [{ id: "waist", label: { en: "Waist (cm)" }, type: "number" }],
  });

  it("maps a question to a coded observation", async () => {
    const calls = mockFetch((_url, init) => (init?.method === "PUT"
      ? std({ waist: { role: "observation", section: "body", code: { system: "http://loinc.org", code: "8280-0", display: "Waist" } } })
      : std()));
    render(<StandardsMap base="/api/forms/x/versions/1" lang="en" />);
    fireEvent.click(await screen.findByTestId("map-edit"));
    fireEvent.change(screen.getByTestId("map-role"), { target: { value: "observation" } });
    fireEvent.change(screen.getByTestId("map-section"), { target: { value: "body" } });
    fireEvent.change(screen.getByTestId("map-code"), { target: { value: "8280-0" } });
    fireEvent.change(screen.getByTestId("map-display"), { target: { value: "Waist" } });
    fireEvent.click(screen.getByTestId("map-save"));
    await waitFor(() => expect(screen.getByTestId("map-summary")).toHaveTextContent("8280-0"));
    const put = calls.find((c) => c.init?.method === "PUT")!;
    expect(JSON.parse(String(put.init!.body))).toEqual({ fields: { waist: {
      role: "observation", section: "body", code: { system: "http://loinc.org", code: "8280-0", display: "Waist" } } } });
  });
});
