import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  documentDetail,
  documentHandlers,
  documentSummary,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

type Task = components["schemas"]["TaskOut"];
type Proposal = components["schemas"]["ProposalOut"];

const path = `/w/${workspace.id}/post/${documentSummary.id}`;
const payTask = documentDetail.tasks[0] as Task;

const paying: Task = {
  ...payTask,
  amount: "1234.56",
  payee_name: "Belastingdienst",
  iban: "NL91 ABNA 0417 1643 00",
  payment_reference: "1036000012630001",
  iban_check: "first",
};

function proposal(field: string, value: string): Proposal {
  return {
    field,
    group: 0,
    value,
    quote: "",
    confidence: "0.900",
    needs_attention: false,
    provider: "",
    model: "",
    deadline_rule: "",
  };
}

describe("the block Betalen (spec S 8)", () => {
  it("has a copy button per row and says it copied", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers({ ...documentDetail, tasks: [paying] }));
    const user = userEvent.setup();
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Betalen" });
    expect(within(block).getByText("NL91 ABNA 0417 1643 00")).toBeVisible();
    for (const name of ["Naar", "IBAN", "Bedrag", "Betalingskenmerk", "Uiterlijk"]) {
      expect(within(block).getByRole("button", { name: `Kopieer ${name}` })).toBeVisible();
    }
    await user.click(within(block).getByRole("button", { name: "Kopieer IBAN" }));
    expect(await navigator.clipboard.readText()).toBe("NL91ABNA0417164300");
    expect(within(block).getByRole("status")).toHaveTextContent("Gekopieerd");
    expect(
      within(block).getByText("Eerste keer dat we dit rekeningnummer zien bij deze afzender."),
    ).toBeVisible();
  });

  it("calls a free reference Omschrijving", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        tasks: [{ ...paying, payment_reference: "Factuur 2026-0042" }],
      }),
    );
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Betalen" });
    expect(within(block).getByRole("button", { name: "Kopieer Omschrijving" })).toBeVisible();
  });

  it("warns in words when the account differs from earlier letters", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, tasks: [{ ...paying, iban_check: "differs" }] }),
    );
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Betalen" });
    expect(within(block).getByText(/Let op: dit rekeningnummer is anders/)).toBeVisible();
  });

  it("says when the letter names more accounts", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, payment_notice: "several_ibans", tasks: [paying] }),
    );
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Betalen" });
    expect(
      within(block).getByText("Deze brief noemt meer rekeningnummers. Kijk goed welk je gebruikt."),
    ).toBeVisible();
  });

  it("says only that a direct debit is collected", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, payment_notice: "direct_debit" }),
    );
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Betalen" });
    expect(block).toHaveTextContent("Dit bedrag wordt automatisch afgeschreven.");
    expect(within(block).queryByRole("button")).not.toBeInTheDocument();
  });

  it("has no block for a payment without details", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    renderApp(path);
    await screen.findByRole("region", { name: "Wat moet je doen?" });
    expect(screen.queryByRole("region", { name: "Betalen" })).not.toBeInTheDocument();
  });

  it("asks a person to check the AI's details before any copy button", async () => {
    let sent: unknown = null;
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        confirmed_by_ai: true,
        proposals: [
          proposal("invoice_payee", "Belastingdienst"),
          proposal("invoice_iban", "NL91ABNA0417164300"),
          proposal("invoice_payment_reference", "1036000012630001"),
        ],
      }),
      http.post(`*${API}/workspaces/${workspace.id}/tasks/:taskId/payment`, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({});
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Betalen" });
    expect(within(block).getByText(/Controleer de betaalgegevens/)).toBeVisible();
    expect(within(block).getByText("NL91 ABNA 0417 1643 00")).toBeVisible();
    expect(within(block).queryByRole("button", { name: /^Kopieer/ })).not.toBeInTheDocument();
    await user.click(within(block).getByRole("button", { name: "Klopt" }));
    await waitFor(() =>
      expect(sent).toEqual({
        payee_name: "Belastingdienst",
        iban: "NL91ABNA0417164300",
        payment_reference: "1036000012630001",
      }),
    );
  });
});

describe("the block Bezwaar (spec S 7)", () => {
  const objection: Task = {
    ...payTask,
    id: "0f0e0d0c-0b0a-4908-8706-050403020303",
    type: "object",
    description: "Maak bezwaar",
    deadline: "2027-01-20",
    deadline_source: "calculated",
    deadline_rule: "awb_6_7",
    deadline_quote: "Dan kunt u binnen zes weken bezwaar maken.",
  };

  it("says until when, how it was counted, and where the letter says it", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        document_type: "decision",
        letter_date: "2026-12-09",
        tasks: [objection],
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    const block = await screen.findByRole("region", { name: "Bezwaar" });
    expect(block).toHaveTextContent(
      "Bezwaar maken kan tot en met 20 januari 2027. Dat is zes weken na de datum van de brief (9 december 2026). Staat er in de brief een andere datum, dan geldt die.",
    );
    await user.click(within(block).getByRole("button", { name: "Waar staat dit?" }));
    expect(within(block).getByText("Dan kunt u binnen zes weken bezwaar maken.")).toBeVisible();
    expect(screen.getByText("Berekend: zes weken na de datum van de brief")).toBeVisible();
  });

  it("is not there for an objection date the letter prints", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({
        ...documentDetail,
        tasks: [{ ...objection, deadline_source: "in_document", deadline_rule: "" }],
      }),
    );
    renderApp(path);
    await screen.findByRole("region", { name: "Wat moet je doen?" });
    expect(screen.queryByRole("region", { name: "Bezwaar" })).not.toBeInTheDocument();
  });
});
