import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  documentDetail,
  documentHandlers,
  documentSummary,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

const path = `/w/${workspace.id}/post/${documentSummary.id}`;
const [payTask] = documentDetail.tasks;
if (!payTask) throw new Error("the fixture has a task");

describe("the card Wat moet je doen?", () => {
  it("reads in order: explanation, tasks, then Bewaren tot", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        retain_until: "2031-12-31",
        retain_until_source: "default",
      }),
    );
    renderApp(path);
    const card = await screen.findByRole("region", { name: "Wat moet je doen?" });
    const found = within(card).getAllByRole("heading");
    expect(found.map((heading) => heading.textContent)).toEqual([
      "Wat moet je doen?",
      "Uitleg",
      "Taken",
    ]);
    expect(within(card).getByRole("region", { name: "Bewaren tot" })).toHaveTextContent(
      "Bewaren tot 31 dec 2031 (bewaartermijn van deze werkruimte)",
    );
    // DOM order is reading order: explanation before tasks before retention.
    const text = card.textContent ?? "";
    expect(text.indexOf("Je krijgt een aanslag")).toBeLessThan(text.indexOf("Betaal de aanslag"));
    expect(text.indexOf("Betaal de aanslag")).toBeLessThan(text.indexOf("Bewaren tot"));
  });

  it("says Uitleg door AI in words, and only for an AI explanation", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    renderApp(path);
    const card = await screen.findByRole("region", { name: "Wat moet je doen?" });
    expect(within(card).getByText("Uitleg door AI")).toBeVisible();
  });

  it("shows no AI label on the user's own explanation", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, summary_by_ai: false }),
    );
    renderApp(path);
    const card = await screen.findByRole("region", { name: "Wat moet je doen?" });
    expect(within(card).queryByText("Uitleg door AI")).not.toBeInTheDocument();
  });

  it("says where a date comes from and shows the quote on Waar staat dit?", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        tasks: [{ ...payTask, deadline_source: "in_document" }],
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByText("Staat in de brief")).toBeVisible();
    const where = screen.getByRole("button", { name: "Waar staat dit?" });
    expect(where).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("uiterlijk 1 december")).not.toBeInTheDocument();
    await user.click(where);
    expect(where).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("uiterlijk 1 december")).toBeVisible();
    await user.click(where);
    expect(screen.queryByText("uiterlijk 1 december")).not.toBeInTheDocument();
  });

  it("says Zelf ingevuld for a date typed by hand, without a quote button", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        tasks: [{ ...payTask, deadline_source: "manual", deadline_quote: "" }],
      }),
    );
    renderApp(path);
    expect(await screen.findByText("Zelf ingevuld")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Waar staat dit?" })).not.toBeInTheDocument();
  });

  it("says nothing about the source of a task without a date", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        tasks: [{ ...payTask, deadline: null, deadline_source: "in_document" }],
      }),
    );
    renderApp(path);
    await screen.findByRole("checkbox", { name: "Betaal de aanslag" });
    expect(screen.queryByText("Staat in de brief")).not.toBeInTheDocument();
  });

  it.each([
    ["manual", "Bewaren tot 31 dec 2031 (zelf ingevuld)"],
    ["label", "Bewaren tot 31 dec 2031 (bewaartermijn van een label)"],
    ["", "Bewaren tot 31 dec 2031"],
  ])("names the source '%s' of Bewaren tot", async (source, sentence) => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        retain_until: "2031-12-31",
        retain_until_source: source,
      }),
    );
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Bewaren tot" });
    expect(block.textContent?.trim()).toBe(sentence);
  });

  it("has no Bewaren tot block without a date", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    renderApp(path);
    await screen.findByRole("region", { name: "Wat moet je doen?" });
    expect(screen.queryByRole("region", { name: "Bewaren tot" })).not.toBeInTheDocument();
  });

  it("is not on a letter in review", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, status: "needs_review" }),
    );
    renderApp(path);
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: "Wat moet je doen?" })).not.toBeInTheDocument();
  });
});
