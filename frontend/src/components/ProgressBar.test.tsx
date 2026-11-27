import { render, screen } from "@testing-library/react";
import { ProgressBar } from "./ProgressBar";

describe("ProgressBar", () => {
  it("shows answered / total / remaining and percentage (English)", () => {
    render(<ProgressBar lang="en" progress={{ answered: 12, total: 38, remaining: 26, percent: 32 }} />);
    expect(screen.getByTestId("progress-text")).toHaveTextContent("12 of 38 questions answered, 26 remaining");
    expect(screen.getByTestId("progress-pct")).toHaveTextContent("32%");
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "32");
  });

  it("renders Marathi text", () => {
    render(<ProgressBar lang="mr" progress={{ answered: 5, total: 36, remaining: 31, percent: 14 }} />);
    expect(screen.getByTestId("progress-text")).toHaveTextContent("36 पैकी 5 प्रश्नांची उत्तरे मिळाली, 31 बाकी");
  });

  it("clamps the bar width", () => {
    const { container } = render(<ProgressBar lang="en" progress={{ answered: 1, total: 1, remaining: 0, percent: 140 }} />);
    expect((container.querySelector("[role=progressbar] > div") as HTMLElement).style.width).toBe("100%");
  });
});
