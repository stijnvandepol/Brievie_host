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
});
