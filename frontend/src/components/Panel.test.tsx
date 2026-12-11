import { fireEvent, render, screen } from "@testing-library/react";
import { Panel } from "./Panel";
import { Settings } from "./Settings";
import { Welcome } from "./Welcome";

describe("Panel (dialogs, drawers)", () => {
  it("focuses inside, traps Tab, closes on Escape and on backdrop click", () => {
    const onClose = vi.fn();
    render(<Panel label="Box" onClose={onClose} testId="box"><button>one</button><button>two</button></Panel>);
    const [one, two] = screen.getAllByRole("button");
    expect(one).toHaveFocus();
    fireEvent.keyDown(two, { key: "Tab" }); two.focus(); fireEvent.keyDown(two, { key: "Tab" });
    expect(one).toHaveFocus();
    fireEvent.keyDown(one, { key: "Escape" });
    fireEvent.click(screen.getByTestId("box-backdrop"));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("without onClose (re-ask) Escape and backdrop do nothing", () => {
    render(<Panel label="Box" testId="box"><button>one</button></Panel>);
    fireEvent.keyDown(screen.getByRole("button"), { key: "Escape" });
    fireEvent.click(screen.getByTestId("box-backdrop"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("Settings", () => {
  it("drives the existing language / mode / logout handlers", () => {
    const h = { setLang: vi.fn(), onConvMode: vi.fn(), onMode: vi.fn(), onLogout: vi.fn(), onClose: vi.fn() };
    render(<Settings lang="en" convMode="auto" mode="manual" running={false} activeLang="mr"
      user={{ id: 1, username: "asha", full_name: "Demo ASHA", role: "asha" } as never} {...h} />);
    fireEvent.change(screen.getByTestId("screen-lang"), { target: { value: "hi" } });
    fireEvent.change(screen.getByTestId("conv-lang"), { target: { value: "mr" } });
    fireEvent.click(screen.getByTestId("mode-auto"));
    fireEvent.click(screen.getByTestId("logout"));
    expect(h.setLang).toHaveBeenCalledWith("hi");
    expect(h.onConvMode).toHaveBeenCalledWith("mr");
    expect(h.onMode).toHaveBeenCalledWith("auto");
    expect(h.onLogout).toHaveBeenCalled();
  });

  it("supervisors only get screen language and log out", () => {
    render(<Settings lang="en" convMode="auto" mode="manual" running={false} activeLang="mr" setLang={vi.fn()} onConvMode={vi.fn()}
      onMode={vi.fn()} onLogout={vi.fn()} onClose={vi.fn()} user={{ id: 2, username: "s", full_name: "S", role: "supervisor" } as never} />);
    expect(screen.getByTestId("screen-lang")).toBeInTheDocument();
    expect(screen.queryByTestId("conv-lang")).toBeNull();
    expect(screen.queryByTestId("mode-select")).toBeNull();
  });

  it("offers the browser extension download with developer-mode steps", () => {
    render(<Settings lang="en" convMode="auto" mode="manual" running={false} activeLang="mr" setLang={vi.fn()} onConvMode={vi.fn()}
      onMode={vi.fn()} onLogout={vi.fn()} onClose={vi.fn()} user={null} />);
    fireEvent.click(screen.getByTestId("install-extension-toggle"));
    expect(screen.getByTestId("install-extension-download")).toHaveAttribute("href", "/janvaani-extension.zip");
    expect(screen.getByText(/chrome:\/\/extensions/)).toBeInTheDocument();
    expect(screen.getByText(/while you are signed in here, the extension is signed in too/)).toBeInTheDocument();
  });
});

describe("Welcome", () => {
  it("is translated and opens the login modal", () => {
    const onLogin = vi.fn();
    render(<Welcome lang="mr" setLang={vi.fn()} onLogin={onLogin} />);
    expect(screen.getByText("प्रत्येक आवाज, काळजीपूर्वक नोंदवलेला.")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("welcome-login"));
    expect(onLogin).toHaveBeenCalled();
  });
});
