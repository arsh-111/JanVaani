import { fireEvent, render, screen } from "@testing-library/react";
import { StopDialog } from "./StopDialog";

describe("StopDialog", () => {
  it("shows the real unanswered count and offers Review now / Continue", () => {
    const h = { onReviewNow: vi.fn(), onContinue: vi.fn() };
    render(<StopDialog lang="en" remaining={12} {...h} />);
    expect(screen.getByTestId("stop-summary")).toHaveTextContent("12 questions are not answered yet");
    fireEvent.click(screen.getByTestId("review-now"));
    expect(h.onReviewNow).toHaveBeenCalled();
    fireEvent.keyDown(document, { key: "Escape" }); // Escape = keep interviewing
    expect(h.onContinue).toHaveBeenCalled();
  });

  it("is translated", () => {
    render(<StopDialog lang="mr" remaining={0} onReviewNow={vi.fn()} onContinue={vi.fn()} />);
    expect(screen.getByText("सर्व प्रश्नांची उत्तरे मिळाली आहेत.")).toBeInTheDocument();
    expect(screen.getByTestId("review-now")).toHaveTextContent("आता तपासा");
  });
});
