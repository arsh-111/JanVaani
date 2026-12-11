import { fireEvent, render, screen, within } from "@testing-library/react";
import { RemainingQuestions } from "./RemainingQuestions";

const titles = { personal: { en: "Personal Details", mr: "वैयक्तिक तपशील" }, A: { en: "Part A: Risk Assessment", mr: "भाग A: जोखीम मूल्यांकन" } };
const remaining = [
  { field_id: "name", section: "personal", labels: { en: "Name", mr: "नाव" } },
  { field_id: "telephone", section: "personal", labels: { en: "Telephone", mr: "दूरध्वनी क्रमांक" } },
  { field_id: "a2_tobacco", section: "A", labels: { en: "A2. Tobacco", mr: "A2. धूम्रपान" } },
];
const sections = [{ id: "personal", answered: 3, total: 5 }, { id: "A", answered: 0, total: 6 }];

describe("RemainingQuestions (grouped, translated, searchable)", () => {
  it("groups by translated section with per-section progress, no section codes on chips", () => {
    const onPick = vi.fn();
    render(<RemainingQuestions remaining={remaining} sections={sections} sectionTitles={titles} lang="mr" onPick={onPick} />);
    fireEvent.click(screen.getByRole("button", { name: /\(\d+\)/ }));
    const groups = screen.getAllByTestId("question-group");
    expect(groups.map((g) => within(g).getByRole("heading").textContent)).toEqual(["वैयक्तिक तपशील", "भाग A: जोखीम मूल्यांकन"]);
    expect(groups[0]).toHaveTextContent("5 पैकी 3 उत्तरे");
    expect(within(groups[0]).getAllByTestId("remaining-item").map((b) => b.textContent)).toEqual(["नाव", "दूरध्वनी क्रमांक"]);
    expect(screen.queryByText(/personal ·/)).toBeNull();
    fireEvent.click(screen.getByText("A2. धूम्रपान"));
    expect(onPick).toHaveBeenCalledWith("a2_tobacco");
  });

  it("filters by search text", () => {
    render(<RemainingQuestions remaining={remaining} sections={sections} sectionTitles={titles} lang="en" onPick={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /\(\d+\)/ }));
    fireEvent.change(screen.getByTestId("question-search"), { target: { value: "tele" } });
    expect(screen.getAllByTestId("remaining-item").map((b) => b.textContent)).toEqual(["Telephone"]);
    expect(screen.getAllByTestId("question-group")).toHaveLength(1);
  });
});
