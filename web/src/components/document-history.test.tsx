import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  documentHandlers,
  documentSummary,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  user,
  workspace,
} from "../test-utils";

type Event = components["schemas"]["DocumentEventOut"];

const other = "9a1b2c3d-4e5f-4a6b-8c7d-0e1f2a3b9999";
const bram = "b3333333-3333-4333-8333-333333333333";

function event(id: number, overrides: Partial<Event>): Event {
  return {
    id: `e0000000-0000-4000-8000-00000000000${id}`,
    created_at: `2026-11-1${id}T09:00:00Z`,
    kind: "merged",
    origin: "user",
    actor_id: bram,
    actor_name: "Bram",
    note: "",
    rule_name: "",
    label_name: "",
    person_name: "",
    on_behalf_of_name: "",
    can_undo: false,
    undone: false,
    related_document_id: other,
    ...overrides,
  };
}

function withEvents(events: Event[]) {
  return http.get(`*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}/events`, () =>
    HttpResponse.json(events),
  );
}

const path = `/w/${workspace.id}/post/${documentSummary.id}`;

describe("history of duplicate letters", () => {
  it("history shows the merge lines", async () => {
    server.use(
      withEvents([
        event(1, { kind: "merged" }),
        event(2, { kind: "duplicate_dismissed" }),
        event(3, { kind: "task_moved", origin: "merge" }),
        event(4, { kind: "label_added", origin: "merge", label_name: "Wonen" }),
        event(5, { kind: "task_completed", origin: "merge" }),
        event(6, { kind: "merged", actor_id: user.id, actor_name: "Anna" }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(
      await screen.findByText("Samengevoegd met een dubbele brief door Bram"),
    ).toBeInTheDocument();
    expect(screen.getByText("Gekozen: geen dubbele brief, door Bram")).toBeInTheDocument();
    expect(screen.getByText("Taak verplaatst uit de dubbele brief")).toBeInTheDocument();
    expect(
      screen.getByText("Bram zette het label Wonen erop (uit de dubbele brief)"),
    ).toBeInTheDocument();
    expect(screen.getByText("Bram rondde een taak af (uit de dubbele brief)")).toBeInTheDocument();
    expect(screen.getByText("Samengevoegd met een dubbele brief door jou")).toBeInTheDocument();
  });

  it("a letter sent to a Koppeling names the rule or the person, and the Koppeling", async () => {
    server.use(
      withEvents([
        event(1, {
          kind: "sent_to",
          origin: "rule",
          actor_id: null,
          actor_name: "",
          rule_name: "Facturen",
          note: "Tickets",
        }),
        event(2, { kind: "sent_to", note: "Tickets" }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(
      await screen.findByText("Regel Facturen stuurde deze brief naar Tickets"),
    ).toBeInTheDocument();
    expect(screen.getByText("Bram stuurde deze brief naar Tickets")).toBeInTheDocument();
  });

  it("the letter that went to the trash says so", async () => {
    server.use(
      withEvents([
        event(1, { kind: "trashed", origin: "merge" }),
        event(2, { kind: "task_moved", origin: "merge" }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(
      await screen.findByText("Als dubbele brief naar de prullenbak verplaatst door Bram"),
    ).toBeInTheDocument();
    expect(screen.getByText("Taak verplaatst naar de dubbele brief")).toBeInTheDocument();
  });

  it("a letter trashed in one merge and kept in a later one says which way each task went", async () => {
    const later = "9a1b2c3d-4e5f-4a6b-8c7d-0e1f2a3b8888";
    server.use(
      withEvents([
        event(4, { kind: "task_moved", origin: "merge", related_document_id: later }),
        event(3, { kind: "merged", related_document_id: later }),
        event(2, { kind: "task_moved", origin: "merge" }),
        event(1, { kind: "trashed", origin: "merge" }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(await screen.findByText("Taak verplaatst uit de dubbele brief")).toBeInTheDocument();
    expect(screen.getByText("Taak verplaatst naar de dubbele brief")).toBeInTheDocument();
  });
});

describe("history of tasks (Mijn taken)", () => {
  it("names who gave, released and dated a task, and a release by Brievie", async () => {
    server.use(
      withEvents([
        event(1, { kind: "task_assigned", person_name: "Piet", related_document_id: null }),
        event(2, { kind: "task_unassigned", person_name: "Piet", related_document_id: null }),
        event(3, { kind: "task_deadline_set", related_document_id: null }),
        event(5, { kind: "task_payment_changed", note: "iban", related_document_id: null }),
        event(4, {
          kind: "task_unassigned",
          origin: "system",
          actor_id: null,
          actor_name: "",
          person_name: "Femke",
          related_document_id: null,
        }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(await screen.findByText("Bram gaf een taak aan Piet")).toBeInTheDocument();
    expect(screen.getByText("Bram haalde een taak weg bij Piet")).toBeInTheDocument();
    expect(screen.getByText("Bram vulde de datum van een taak in")).toBeInTheDocument();
    expect(screen.getByText("Bram paste de betaalgegevens van een taak aan")).toBeInTheDocument();
    expect(
      screen.getByText("Brievie haalde een taak weg bij Femke: die mag deze brief niet meer lezen"),
    ).toBeInTheDocument();
  });
});

describe("history of an own document (archive)", () => {
  it("says it was added, which detail changed with its date, and the reminder Brievie made", async () => {
    server.use(
      withEvents([
        event(1, { kind: "document_added", related_document_id: null }),
        event(2, { kind: "details_changed", note: "title", related_document_id: null }),
        event(3, {
          kind: "details_changed",
          note: "expires_on",
          on_date: "2031-03-12",
          related_document_id: null,
        }),
        event(4, { kind: "retention_changed", on_date: "2033-01-01", related_document_id: null }),
        event(5, { kind: "retention_changed", on_date: null, related_document_id: null }),
        event(7, {
          kind: "retention_changed",
          origin: "system",
          actor_id: null,
          actor_name: "",
          on_date: "2031-12-31",
          related_document_id: null,
        }),
        event(6, {
          kind: "reminder_started",
          origin: "system",
          actor_id: null,
          actor_name: "",
          on_date: "2031-03-12",
          related_document_id: null,
        }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(await screen.findByText("Bram voegde dit document toe aan het archief")).toBeVisible();
    expect(screen.getByText("Bram paste de titel aan")).toBeVisible();
    expect(screen.getByText("Bram zette Geldig tot op 12 mrt 2031")).toBeVisible();
    expect(screen.getByText("Bram zette Bewaren tot op 1 jan 2033")).toBeVisible();
    expect(screen.getByText("Bram haalde Bewaren tot weg")).toBeVisible();
    expect(
      screen.getByText(
        "Brievie zette Bewaren tot op 31 dec 2031 (bewaartermijn van de werkruimte of van een label)",
      ),
    ).toBeVisible();
    expect(
      screen.getByText("Brievie zette een herinnering in Mijn taken: geldig tot 12 mrt 2031"),
    ).toBeVisible();
  });
});

describe("history of a letter's Niet naar AI", () => {
  it("says whether it was switched on or off", async () => {
    server.use(
      withEvents([
        event(1, { kind: "details_changed", note: "never_to_ai_on", related_document_id: null }),
        event(2, { kind: "details_changed", note: "never_to_ai_off", related_document_id: null }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(await screen.findByText("Bram zette Niet naar AI aan")).toBeVisible();
    expect(screen.getByText("Bram zette Niet naar AI uit")).toBeVisible();
    expect(screen.queryByText("Bram paste de gegevens aan")).not.toBeInTheDocument();
  });
});

describe("namens", () => {
  it("a change through someone's access names the person", async () => {
    server.use(
      withEvents([
        event(1, {
          kind: "task_completed",
          actor_name: "Anne",
          on_behalf_of_name: "Mama",
          related_document_id: null,
        }),
        event(2, {
          kind: "label_added",
          label_name: "Zorg",
          actor_name: "Anne",
          on_behalf_of_name: "Mama",
          related_document_id: null,
        }),
        event(3, { kind: "task_completed", actor_name: "Bram", related_document_id: null }),
      ]),
      ...loggedInHandlers(),
      ...documentHandlers(),
    );
    renderApp(path);
    expect(await screen.findByText("Anne namens Mama rondde een taak af")).toBeInTheDocument();
    expect(screen.getByText("Anne namens Mama zette het label Zorg erop")).toBeInTheDocument();
    expect(screen.getByText("Bram rondde een taak af")).toBeInTheDocument();
  });
});
