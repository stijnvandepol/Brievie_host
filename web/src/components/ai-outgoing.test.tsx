/** The verdict of "Wat ziet de AI?" for a letter kept back as private. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { OutgoingView, type RequestPreview } from "./ai-outgoing";

const kept: RequestPreview = {
  mode: "external",
  preset: "masked",
  sends: false,
  kept: "excluded_private",
  text: "",
};

describe("OutgoingView for a letter kept back as private", () => {
  it("calls a private letter private", () => {
    render(<OutgoingView preview={kept} level={3} isPrivate />);
    expect(
      screen.getByText(
        /^Deze brief is privé\. Brievie stuurt hem niet naar een AI-dienst op internet/,
      ),
    ).toBeInTheDocument();
  });

  it("does not call a letter private that a rule would only make so", () => {
    render(<OutgoingView preview={kept} level={3} isPrivate={false} />);
    expect(
      screen.getByText(/^Deze brief is nu niet privé\. Een regel maakt hem waarschijnlijk privé/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Deze brief is privé\./)).not.toBeInTheDocument();
  });

  it.each([true, false])(
    "names the label or the switch on the own network (private: %s)",
    (now) => {
      // An AI on the own network may read a private letter: that is not the reason there.
      render(<OutgoingView preview={{ ...kept, mode: "local" }} level={3} isPrivate={now} />);
      expect(
        screen.getByText(
          "Deze brief staat op Niet naar AI, heeft een label dat op Nooit naar AI staat, of krijgt zo'n label van een regel. Brievie stuurt hem naar geen enkele AI, ook niet naar de AI op je eigen netwerk. Er gaat niets weg.",
        ),
      ).toBeInTheDocument();
      expect(screen.queryByText(/privé|internet/)).not.toBeInTheDocument();
    },
  );
});
