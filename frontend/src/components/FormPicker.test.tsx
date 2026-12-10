import { fireEvent, render, screen } from "@testing-library/react";
import { FormPicker } from "./FormPicker";
import type { LibraryForm } from "./FormLibrary";

const form = (id: string, en: string, extra: Partial<LibraryForm> = {}): LibraryForm => ({
  form_id: id, version: 1, title: { en: `${en} (full title)` }, short_title: { en }, status: "active",
  question_count: 10, builtin: false, groups: [], ...extra,
});
const cbac = form("cbac", "CBAC", { default: true, builtin: true, title: { en: "Community Based Assessment Checklist", mr: "समुदाय आधारित मूल्यांकन तपासणी सूची" }, short_title: { en: "CBAC", mr: "सीबॅक" }, question_count: 42 });
const census = form("census", "Census household", { groups: [{ id: "members", max: 8 }] });

describe("FormPicker", () => {
  it("shows the form that will be filled, without Change when there is only one", () => {
    render(<FormPicker forms={[cbac]} formId="cbac" onChange={vi.fn()} lang="en" />);
    expect(screen.getByTestId("form-current")).toHaveTextContent("CBAC");
    expect(screen.getByText("42 questions")).toBeInTheDocument();
    expect(screen.queryByTestId("form-change")).toBeNull();
  });

  it("opens a sheet listing every form and picks one", () => {
    const onChange = vi.fn();
    render(<FormPicker forms={[cbac, census]} formId="cbac" onChange={onChange} lang="en" />);
    fireEvent.click(screen.getByTestId("form-change"));
    expect(screen.getByTestId("form-sheet")).toBeInTheDocument();
    expect(screen.getByTestId("pick-cbac")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByTestId("pick-census")).toHaveTextContent("up to 8 people");
    expect(screen.getByText("Default")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("pick-census"));
    expect(onChange).toHaveBeenCalledWith("census");
    expect(screen.queryByTestId("form-sheet")).toBeNull();
  });

  it("closes on Escape without changing the form", () => {
    const onChange = vi.fn();
    render(<FormPicker forms={[cbac, census]} formId="census" onChange={onChange} lang="en" />);
    expect(screen.getByTestId("form-current")).toHaveTextContent("Census household");
    fireEvent.click(screen.getByTestId("form-change"));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("form-sheet")).toBeNull();
    expect(onChange).not.toHaveBeenCalled();
  });

  it("searches any language's wording once the library is long", () => {
    const many = [cbac, census, ...["a", "b", "c", "d"].map((x) => form(x, `Form ${x.toUpperCase()}`))];
    render(<FormPicker forms={many} formId="cbac" onChange={vi.fn()} lang="mr" />);
    expect(screen.getByTestId("form-current")).toHaveTextContent("सीबॅक");
    fireEvent.click(screen.getByTestId("form-change"));
    fireEvent.change(screen.getByTestId("form-search"), { target: { value: "census" } });
    expect(screen.getByTestId("pick-census")).toBeInTheDocument();
    expect(screen.queryByTestId("pick-cbac")).toBeNull();
    fireEvent.change(screen.getByTestId("form-search"), { target: { value: "zzz" } });
    expect(screen.getByRole("status")).toHaveTextContent("zzz");
  });

  it("has no search box for a short list", () => {
    render(<FormPicker forms={[cbac, census]} formId="cbac" onChange={vi.fn()} lang="en" />);
    fireEvent.click(screen.getByTestId("form-change"));
    expect(screen.queryByTestId("form-search")).toBeNull();
  });
});
