import { fireEvent, render, screen } from "@testing-library/react";
import { Collapsible } from "./Collapsible";

describe("Collapsible panels (conversation, form view)", () => {
  it("is closed by default and opens/closes when the header is tapped", () => {
    render(<Collapsible title="Conversation" testId="conv" badge={3}
      actions={<a href="#x">Open ↗</a>}><p>hello</p></Collapsible>);
    const toggle = screen.getByTestId("conv-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("3");
    expect(screen.queryByText("hello")).toBeNull();
    expect(screen.queryByText("Open ↗")).toBeNull();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(screen.getByText("Open ↗")).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.queryByText("hello")).toBeNull();
  });
});
