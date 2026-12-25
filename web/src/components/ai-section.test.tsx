import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { AiSection } from "./ai-section";

it.each([true, false])("starts open: %s, and a new default later changes nothing", (start) => {
  const { rerender } = render(
    <AiSection title="Waar" summary="Mistral" defaultOpen={start}>
      <p>Inhoud</p>
    </AiSection>,
  );
  const block = screen.getByRole("heading", { name: "Waar", level: 2 }).closest("details");
  expect(block?.open).toBe(start);
  expect(screen.getByText("Mistral")).toBeVisible();
  rerender(
    <AiSection title="Waar" summary="Mistral" defaultOpen={!start}>
      <p>Inhoud</p>
    </AiSection>,
  );
  expect(block?.open).toBe(start);
});

it("opens and closes, and stays so when the page renders again", async () => {
  const user = userEvent.setup();
  const section = (summary: string) => (
    <AiSection title="Waar" summary={summary}>
      <p>Inhoud</p>
    </AiSection>
  );
  const { rerender } = render(section("Mistral"));
  expect(screen.getByText("Inhoud")).not.toBeVisible();
  await user.click(screen.getByText("Mistral"));
  await waitFor(() => expect(screen.getByText("Inhoud")).toBeVisible());
  rerender(section("OpenAI"));
  expect(screen.getByText("Inhoud")).toBeVisible();
  await user.click(screen.getByText("OpenAI"));
  await waitFor(() => expect(screen.getByText("Inhoud")).not.toBeVisible());
});
