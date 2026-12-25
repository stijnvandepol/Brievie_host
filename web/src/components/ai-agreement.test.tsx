/** The one way to ask for an agreement (`useAgreedSave`), apart from who asks. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALL, agree, aiBase, aiPageServer, external } from "../test-ai";
import { errorBody, HttpResponse, http, server, workspace } from "../test-utils";
import { useAgreedSave } from "./ai-agreement";
import type { AiChange } from "./ai-choice";

const CHANGED = "Er is intussen iets veranderd. Lees de uitleg opnieuw voordat je akkoord geeft.";

function Asker({
  change,
  onSaved,
  onCancel,
}: {
  change: AiChange;
  onSaved: (change: AiChange, agreed: boolean) => void;
  onCancel: () => void;
}) {
  const agreed = useAgreedSave(workspace.id, { onSaved, onCancel });
  return (
    <>
      <button type="button" onClick={() => agreed.start(async () => change, "save")}>
        Bewaar
      </button>
      {agreed.error ? <p>Buiten de vraag: {String(agreed.error)}</p> : null}
      {agreed.dialog}
    </>
  );
}

function ask(change: AiChange) {
  const onSaved = vi.fn();
  const onCancel = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Asker change={change} onSaved={onSaved} onCancel={onCancel} />
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  return { user, onSaved, onCancel, press: () => user.click(screen.getByText("Bewaar")) };
}

const persons: AiChange = { switches: { persons: true } };

describe("useAgreedSave", () => {
  it("saves without a question what needs none", async () => {
    const state = aiPageServer();
    const { press, onSaved } = ask({ switches: { payment: false } });
    await press();
    await waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith({ switches: { payment: false } }, false),
    );
    expect(state.previews).toEqual([]);
    expect(state.puts).toEqual([
      { to: "choices", body: { payment: false, acknowledged: false, consent_fingerprint: "" } },
    ]);
  });

  it("asks for a switch with its own notice, sample and endpoint", async () => {
    const state = aiPageServer({ choices: { persons: false } });
    state.asks = (body) => body.persons === true;
    const { user, press, onSaved } = ask(persons);
    await press();
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText(/^De lijst van personen .* als code$/)).toBeVisible();
    expect(state.previews).toEqual([{ preset: "", persons: true }]);
    // The made-up letter shows the switch as it will be, not as it is stored.
    await waitFor(() => expect(state.samples.at(-1)).toMatchObject({ persons: true }));
    await agree(user, "Akkoord");
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(persons, true));
    expect(state.puts.at(-1)).toEqual({
      to: "choices",
      body: { persons: true, acknowledged: true, consent_fingerprint: "f1" },
    });
  });

  it("does not promise that it goes along to a service nobody agreed to", async () => {
    const state = aiPageServer({
      status: { ...external, since: null, supplier: null },
      choices: { persons: false },
    });
    state.asks = (body) => body.persons === true;
    const { press } = ask(persons);
    await press();
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText("Dit gaat ook mee zodra er akkoord is voor de AI-dienst zelf:"),
    ).toBeVisible();
    expect(within(dialog).queryByText(/^Na je akkoord gaat dit ook mee/)).not.toBeInTheDocument();
  });

  it("reads what is stored after the notice, not before it", async () => {
    const state = aiPageServer({ choices: { persons: false } });
    state.asks = (body) => body.persons === true;
    server.use(
      http.post(`${aiBase}/privacy/preview`, () => {
        // Another administrator switched a kind off just before this notice was made.
        state.privacy = {
          ...state.privacy,
          categories: ["names", "addresses", "contact"],
          notice_outdated: true,
        };
        return HttpResponse.json({
          needs_consent: true,
          notice: "Lees dit eerst.",
          address: "",
          fingerprint: "f1",
        });
      }),
    );
    const { press } = ask(persons);
    await press();
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Nummers, zoals een IBAN")).toBeVisible();
  });

  it("previews the switch for labels as label_names", async () => {
    const state = aiPageServer({ privacy: { label_names: false }, choices: { labels: false } });
    state.asks = (body) => body.labels === true || body.label_names === true;
    const { press } = ask({ switches: { labels: true } });
    await press();
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Namen van labels")).toBeVisible();
    expect(state.previews).toEqual([{ preset: "", label_names: true }]);
  });

  it("asks again, and says so, when something changed after the notice was read", async () => {
    const state = aiPageServer({ choices: { persons: false } });
    state.asks = (body) => body.persons === true;
    const { user, press, onSaved } = ask(persons);
    await press();
    await screen.findByRole("alertdialog");
    expect(screen.queryByText(CHANGED)).not.toBeInTheDocument();
    // Another administrator switched a kind off in between.
    state.fingerprint = "f2";
    state.privacy = {
      ...state.privacy,
      categories: ["names", "addresses", "contact"],
      notice_outdated: true,
    };
    // Read down to the button: the message on top would be out of view.
    const modal = screen.getByRole("alertdialog").closest(".modal") as HTMLElement;
    modal.scrollTop = 1644;
    await agree(user, "Akkoord");

    expect(await screen.findByText(CHANGED)).toBeVisible();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
    expect(screen.getByRole("alert")).toHaveTextContent(CHANGED);
    expect(modal).toBeInTheDocument();
    expect(modal.scrollTop).toBe(0);
    // A new question: not agreed to yet, and it names what waits as well.
    expect(screen.getByRole("checkbox", { name: /Ik heb dit gelezen/ })).not.toBeChecked();
    expect(screen.getByText("Nummers, zoals een IBAN")).toBeVisible();
    expect(onSaved).not.toHaveBeenCalled();
    await agree(user, "Akkoord");
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(state.puts.at(-1)?.body).toMatchObject({ consent_fingerprint: "f2" });
  });

  it("saves without a yes when the newest notice asks nothing any more", async () => {
    const state = aiPageServer({ choices: { persons: false } });
    state.asks = (body) => body.persons === true;
    server.use(
      http.post(`${aiBase}/privacy/preview`, () => {
        // Meanwhile AI went to the own network.
        state.asks = () => false;
        return HttpResponse.json({
          needs_consent: false,
          notice: "",
          address: "",
          fingerprint: "",
        });
      }),
    );
    const { press, onSaved } = ask(persons);
    await press();
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(persons, false));
    expect(state.puts.map(({ body }) => body.acknowledged)).toEqual([false, false]);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("stops after a second refusal instead of going round", async () => {
    const state = aiPageServer();
    state.asks = () => true;
    server.use(
      http.post(`${aiBase}/privacy/preview`, () =>
        HttpResponse.json({ needs_consent: false, notice: "", address: "", fingerprint: "" }),
      ),
    );
    const { press } = ask(persons);
    await press();
    expect(await screen.findByText(/^Buiten de vraag:.*Lees eerst de uitleg\./)).toBeVisible();
    expect(state.puts).toHaveLength(2);
  });

  it("keeps the question open with the reason when the save fails", async () => {
    const state = aiPageServer();
    const { user, press, onSaved } = ask({ privacy: { preset: "full", categories: ALL } });
    await press();
    await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    server.use(
      http.put(`${aiBase}/privacy`, () =>
        HttpResponse.json(errorBody("throttled", "Even wachten."), { status: 429 }),
      ),
    );
    await agree(user, "Volledig kiezen");
    const dialog = screen.getByRole("alertdialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Even wachten.");
    expect(screen.queryByText(/^Buiten de vraag/)).not.toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(state.privacy.preset).toBe("masked");
  });

  it("stores nothing without the yes, and tells who asked", async () => {
    const state = aiPageServer();
    const { user, press, onSaved, onCancel } = ask({
      privacy: { preset: "full", categories: ALL },
    });
    await press();
    await user.click(await screen.findByRole("button", { name: "Annuleren" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onSaved).not.toHaveBeenCalled();
    expect(state.privacy.preset).toBe("masked");
  });
});
