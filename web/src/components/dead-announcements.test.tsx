/** What React Aria reads out for a button goes when that button is gone. */
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { NoDeadAnnouncements } from "./dead-announcements";

/** As React Aria announces a pending button: an image that is named by the button. */
function announce(id: string): HTMLElement {
  const region = document.createElement("div");
  region.dataset.liveAnnouncer = "true";
  const spoken = document.createElement("div");
  spoken.setAttribute("role", "img");
  spoken.setAttribute("aria-labelledby", id);
  region.append(spoken);
  document.body.prepend(region);
  return spoken;
}

afterEach(() => {
  for (const region of document.querySelectorAll("[data-live-announcer]")) region.remove();
});

describe("NoDeadAnnouncements", () => {
  it("drops on opening what points at nothing, and keeps the rest", () => {
    const dead = announce("weg");
    const alive = announce("knop");
    render(
      <>
        <button type="button" id="knop">
          Pauze
        </button>
        <NoDeadAnnouncements />
      </>,
    );
    expect(dead).not.toBeInTheDocument();
    expect(alive).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Pauze" })).toBe(alive);
  });

  it("drops the announcement of its own button when the dialog closes", () => {
    const { unmount } = render(
      <>
        <button type="button" id="akkoord">
          Akkoord
        </button>
        <NoDeadAnnouncements />
      </>,
    );
    const spoken = announce("akkoord");
    unmount();
    expect(spoken).not.toBeInTheDocument();
  });
});
