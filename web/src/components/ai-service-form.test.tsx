/** "Waar" on "AI en privacy": the form for the service, and its agreement. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ALL, agree, aiPageServer, external, local, openWhere } from "../test-ai";
import {
  API,
  asRole,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

const path = `/w/${workspace.id}/ai`;
const base = `*${API}/workspaces/${workspace.id}`;
const KEY = "nep-sleutel-voor-tests";
const MISTRAL = "https://api.mistral.ai/v1";
const FINGERPRINT = "f".repeat(64);
const NOTICE = "Je zet AI aan voor werkruimte Thuis. Lees dit eerst.\n\n- De tekst van elke brief.";

const IN_USE = "Dit geldt meteen, ook voor de dienst die je nu gebruikt.";

const suppliers = [
  {
    key: "mistral",
    name: "Mistral",
    country: "Frankrijk (Europese Unie)",
    host: "api.mistral.ai",
    default_model: "mistral-small-latest",
  },
  {
    key: "openai",
    name: "OpenAI",
    country: "Verenigde Staten",
    host: "api.openai.com",
    default_model: "",
  },
];

const on = {
  mode: "external",
  supplier: "mistral",
  host: "api.mistral.ai",
  since: "2026-11-17T14:39:59.238Z",
  has_api_key: true,
};

type Body = Record<string, unknown>;

/** A server whose AI state is `state.current`; it records what the page sends. */
function aiServer(initial: Body = { mode: "off" }) {
  const state = {
    current: initial,
    previews: [] as Body[],
    puts: [] as Body[],
    fingerprint: FINGERPRINT,
  };
  server.use(
    ...loggedInHandlers(),
    http.get(`${base}/ai`, () => HttpResponse.json(state.current)),
    http.get(`${base}/labels`, () => HttpResponse.json([])),
    http.get(`${base}/ai/suppliers`, () => HttpResponse.json(suppliers)),
    http.get(`${base}/ai/autopilot`, () =>
      HttpResponse.json({ allowed: true, auto_organise: false, auto_confirm: false, notice: "" }),
    ),
    http.post(`${base}/ai/preview`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.previews.push(body);
      const external = body.mode === "external";
      const needs = external && state.current.mode !== "external";
      return HttpResponse.json({
        needs_consent: needs,
        notice: needs ? NOTICE : "",
        address: external ? MISTRAL : "",
        fingerprint: needs ? state.fingerprint : "",
      });
    }),
    http.put(`${base}/ai`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push(body);
      const needs = body.mode === "external" && state.current.mode !== "external";
      if (needs && body.consent_fingerprint !== state.fingerprint) {
        return HttpResponse.json(errorBody("ai_consent_required", "Lees eerst wat er gaat."), {
          status: 409,
        });
      }
      state.current = body.mode === "external" ? on : { mode: body.mode, has_api_key: false };
      return HttpResponse.json(state.current);
    }),
  );
  return state;
}

describe("the form in Waar", () => {
  it("asks the administrator to read and agree before it switches on", async () => {
    const state = aiServer();
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    expect(screen.getByRole("radio", { name: /Mistral.*Frankrijk/ })).toBeChecked();
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));

    const dialog = await screen.findByRole("alertdialog", { name: "AI aanzetten?" });
    // The server's own text, as a paragraph and a list.
    expect(
      within(dialog).getByText("Je zet AI aan voor werkruimte Thuis. Lees dit eerst."),
    ).toBeVisible();
    expect(within(dialog).getByRole("listitem")).toHaveTextContent("De tekst van elke brief.");
    expect(state.puts).toEqual([]);
    const agree = within(dialog).getByRole("button", { name: "AI aanzetten" });
    expect(agree).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(agree);

    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([
      {
        mode: "external",
        supplier: "mistral",
        base_url: "",
        model: "",
        api_key: KEY,
        consent_address: MISTRAL,
        consent_fingerprint: FINGERPRINT,
      },
    ]);
    // The key is gone from the page, and the sentence on top says where the text goes now.
    expect(screen.getByLabelText(/Sleutel van de dienst/)).toHaveValue("");
    expect(await screen.findByText("Gemaskeerd, naar Mistral (Frankrijk).")).toBeVisible();
  });

  it("changes nothing when the administrator does not agree", async () => {
    const state = aiServer();
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([]);
    expect(screen.queryByText("Opgeslagen.")).not.toBeInTheDocument();
  });

  it("keeps the stored key when only the model changes", async () => {
    const state = aiServer(on);
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    expect(
      await screen.findByText("Er is al een sleutel opgeslagen. Laat dit leeg om die te houden."),
    ).toBeInTheDocument();
    await user.click(screen.getByText("Geavanceerd"));
    await user.type(screen.getByRole("textbox", { name: /Model/ }), "mistral-large-latest");
    await user.click(screen.getByRole("button", { name: "Opslaan" }));

    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(state.puts).toEqual([
      {
        mode: "external",
        supplier: "mistral",
        base_url: "",
        model: "mistral-large-latest",
        consent_address: null,
        consent_fingerprint: "",
      },
    ]);
  });

  it("keeps the model when only the key is replaced", async () => {
    const state = aiServer({ ...on, supplier: "openai", host: "api.openai.com", model: "gpt-x" });
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    expect(await screen.findByRole("textbox", { name: /Model/ })).toHaveValue("gpt-x");
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));

    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(state.puts).toEqual([
      {
        mode: "external",
        supplier: "openai",
        base_url: "",
        model: "gpt-x",
        api_key: KEY,
        consent_address: null,
        consent_fingerprint: "",
      },
    ]);
  });

  it("asks for a model in plain sight when the service has no default", async () => {
    const state = aiServer();
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    await user.click(screen.getByRole("radio", { name: /OpenAI/ }));
    // Not behind "Geavanceerd": a required field nobody sees would block saving in silence.
    const model = screen.getByRole("textbox", { name: /Model/ });
    expect(model).toBeVisible();
    expect(model).toBeRequired();
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.type(model, "gpt-x");
    await user.click(screen.getByRole("button", { name: "Opslaan" }));

    await screen.findByRole("alertdialog");
    expect(state.previews).toEqual([
      { mode: "external", supplier: "openai", base_url: "", model: "gpt-x" },
    ]);
  });

  it("sends an own address as an OpenAI-compatible service", async () => {
    const state = aiServer();
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    await user.click(screen.getByRole("radio", { name: /Mistral/ }));
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByText("Geavanceerd"));
    await user.type(
      screen.getByRole("textbox", { name: /Eigen adres/ }),
      "https://llm.example.com/v1",
    );
    await user.type(screen.getByRole("textbox", { name: /Model/ }), "m");
    await user.click(screen.getByRole("button", { name: "Opslaan" }));

    await screen.findByRole("alertdialog");
    expect(state.previews).toEqual([
      { mode: "external", supplier: "openai", base_url: "https://llm.example.com/v1", model: "m" },
    ]);
  });

  it("keeps an own address chosen and asks for it again, never switching to a preset", async () => {
    const own = { ...on, supplier: "custom", host: "llm.example.com", model: "m" };
    const state = aiServer(own);
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    expect(
      await screen.findByText(/gebruikt nu een eigen adres \(llm.example.com\)/),
    ).toBeVisible();
    // The own address is the service that is chosen, not the first preset.
    expect(screen.getByRole("radio", { name: /Eigen adres.*llm\.example\.com/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Mistral/ })).not.toBeChecked();
    const address = screen.getByRole("textbox", { name: /Eigen adres/ });
    expect(address).toBeRequired();
    expect(screen.getByRole("textbox", { name: /Model/ })).toHaveValue("m");

    // Saving without the address sends nothing: it does not fall back to Mistral.
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    expect(address).toBeInvalid();
    expect(state.previews).toEqual([]);
    expect(state.puts).toEqual([]);

    await user.type(address, "https://llm.example.com/v1");
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(state.puts).toEqual([
      {
        mode: "external",
        supplier: "openai",
        base_url: "https://llm.example.com/v1",
        model: "m",
        consent_address: null,
        consent_fingerprint: "",
      },
    ]);
  });

  it("shows an own address as the service in use once it is saved", async () => {
    const state = aiServer(on);
    server.use(
      http.put(`${base}/ai`, async ({ request }) => {
        state.puts.push((await request.json()) as Body);
        state.current = { ...on, supplier: "custom", host: "llm.example.com", model: "m" };
        return HttpResponse.json(state.current);
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    await user.click(await screen.findByText("Geavanceerd"));
    await user.type(
      screen.getByRole("textbox", { name: /Eigen adres/ }),
      "https://llm.example.com/v1",
    );
    await user.type(screen.getByRole("textbox", { name: /Model/ }), "m");
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(
      await screen.findByRole("radio", { name: /Eigen adres.*llm\.example\.com/ }),
    ).toBeChecked();
    expect(screen.getByRole("radio", { name: /Mistral/ })).not.toBeChecked();
    expect(screen.getByRole("textbox", { name: /Eigen adres/ })).toHaveValue(
      "https://llm.example.com/v1",
    );
  });

  it("moves an own address to a preset only when the administrator picks one", async () => {
    const state = aiServer({ ...on, supplier: "custom", host: "llm.example.com", model: "m" });
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    await user.click(await screen.findByRole("radio", { name: /Mistral/ }));
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(state.puts).toEqual([
      {
        mode: "external",
        supplier: "mistral",
        base_url: "",
        model: "",
        api_key: KEY,
        consent_address: null,
        consent_fingerprint: "",
      },
    ]);
  });

  it("shows the server's reason when the settings do not pass", async () => {
    const state = aiServer();
    server.use(
      http.post(`${base}/ai/preview`, () =>
        HttpResponse.json(
          errorBody("ai_settings_invalid", "Dit adres ligt niet op je eigen netwerk."),
          { status: 422 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /AI op je eigen netwerk/ }));
    await user.type(
      screen.getByRole("textbox", { name: /Adres van de AI op je netwerk/ }),
      "https://example.com/v1",
    );
    await user.type(screen.getByRole("textbox", { name: "Model" }), "qwen");
    await user.click(screen.getByRole("button", { name: "Opslaan" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Dit adres ligt niet op je eigen netwerk.",
    );
    expect(state.puts).toEqual([]);
  });

  it("offers nothing to save before a choice, and no way to switch off", async () => {
    aiServer();
    const user = userEvent.setup();
    renderApp(path);
    const local = await screen.findByRole("radio", { name: /AI op je eigen netwerk/ });
    expect(local).not.toBeChecked();
    expect(screen.queryByRole("radio", { name: /Geen AI/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Opslaan" })).not.toBeInTheDocument();
    await user.click(local);
    expect(screen.getByRole("button", { name: "Opslaan" })).toBeEnabled();
  });

  it("does not say that every letter goes to a service on the internet", async () => {
    aiServer();
    renderApp(path);
    const radio = await screen.findByRole("radio", { name: /Een AI-dienst op internet/ });
    const card = radio.closest("label") as HTMLElement;
    expect(within(card).getByText(/^De tekst van brieven gaat naar een bedrijf/)).toHaveTextContent(
      "Privébrieven, brieven op Niet naar AI en brieven met een label op Nooit naar AI gaan er niet heen.",
    );
  });

  it("asks again when something changed after the notice was read", async () => {
    const state = aiServer();
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await screen.findByRole("alertdialog");
    state.fingerprint = "e".repeat(64);
    await agree(user, "AI aanzetten");

    expect(await screen.findByText(/^Er is intussen iets veranderd\./)).toBeVisible();
    expect(state.current).toEqual({ mode: "off" });
    await agree(user, "AI aanzetten");
    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(state.puts.at(-1)).toMatchObject({
      api_key: KEY,
      consent_address: MISTRAL,
      consent_fingerprint: "e".repeat(64),
    });
  });

  it("asks when a save without a yes turns out to need one", async () => {
    const state = aiServer(on);
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    server.use(
      http.post(
        `${base}/ai/preview`,
        () => {
          // Right after this answer another administrator switches AI off.
          state.current = { mode: "off" };
          return HttpResponse.json({ needs_consent: false, notice: "", address: MISTRAL });
        },
        { once: true },
      ),
    );
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI aanzetten?" });
    // Nobody read a notice before, so nothing "changed meanwhile".
    expect(within(dialog).queryByText(/^Er is intussen iets/)).not.toBeInTheDocument();
    await agree(user, "AI aanzetten");
    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
  });

  it("says during a pause that a choice is for later, and does not promise to switch on", async () => {
    const state = aiServer({ mode: "local", model: "qwen", paused: true });
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    expect(
      screen.getByText("De AI staat op pauze. Wat je hier opslaat, geldt na de pauze."),
    ).toBeVisible();
    expect(
      screen.getByRole("radiogroup", { name: "Wie leest je brieven na de pauze?" }),
    ).toBeVisible();
    await user.click(screen.getByRole("radio", { name: /Een AI-dienst op internet/ }));
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await screen.findByRole("alertdialog", { name: "Akkoord voor deze AI-dienst?" });
    await agree(user, "Akkoord");
    await waitFor(() => expect(state.puts).toHaveLength(1));
  });

  it("saves the key that was there at Opslaan, not one typed while the notice is fetched", async () => {
    const state = aiServer();
    let release = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post(`${base}/ai/preview`, async () => {
        await gate;
        return HttpResponse.json({
          needs_consent: true,
          notice: NOTICE,
          address: MISTRAL,
          fingerprint: FINGERPRINT,
        });
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    const key = screen.getByLabelText(/Sleutel van de dienst/);
    await user.type(key, KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await user.type(key, "-van-een-ander");
    release();
    await agree(user, "AI aanzetten");
    expect(await screen.findByText("Opgeslagen.")).toBeVisible();
    expect(state.puts).toHaveLength(1);
    expect(state.puts[0]).toMatchObject({ supplier: "mistral", api_key: KEY });
    // Not saved, so not thrown away in silence either.
    expect(key).toHaveValue(`${KEY}-van-een-ander`);
  });

  it("lets a stored Volledig be lowered before anybody agrees to the service", async () => {
    const state = aiPageServer({
      status: { mode: "off" },
      privacy: { preset: "full", in_force: "full", categories: ["addresses"] },
    });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    const warning = "Volledig staat nog ingesteld: namen en gegevens gaan gewoon mee.";
    expect(await screen.findByText(warning)).toBeVisible();
    expect(screen.queryByText(IN_USE)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Zet op Gemaskeerd" }));
    const done = await screen.findByText("De stand is nu Gemaskeerd.");
    expect(screen.queryByText(warning)).not.toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([
      {
        to: "privacy",
        body: {
          preset: "masked",
          categories: ["names", "addresses"],
          acknowledged: false,
          consent_fingerprint: "",
        },
      },
    ]);
    // The button is gone; the focus is where the result stands.
    expect(document.activeElement).toContainElement(done);
  });

  it("names the stand on top of the question for a service", async () => {
    aiPageServer({ status: local, privacy: { preset: "full", in_force: "full" } });
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    await user.type(screen.getByLabelText(/Sleutel van de dienst/), KEY);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI aanzetten?" });
    expect(within(dialog).getByText("De stand is nu Volledig.")).toBeVisible();
  });

  it("says nothing about a Volledig that somebody agreed to for this service", async () => {
    aiPageServer({ privacy: { preset: "full", in_force: "full", categories: ALL } });
    const user = userEvent.setup();
    renderApp(path);
    await openWhere(user);
    await screen.findByRole("radio", { name: /Mistral.*Frankrijk/ });
    expect(screen.queryByText(/^Volledig staat nog ingesteld/)).not.toBeInTheDocument();
    // Another service has no agreement yet.
    await user.click(screen.getByRole("radio", { name: /OpenAI/ }));
    expect(await screen.findByText(/^Volledig staat nog ingesteld/)).toBeVisible();
    // Lowering it changes what goes to Mistral as well.
    expect(screen.getByText(IN_USE)).toBeVisible();
  });

  it("does not raise a stand that somebody else lowered further", async () => {
    const state = aiPageServer({
      status: { mode: "off" },
      privacy: { preset: "full", in_force: "full" },
    });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /Een AI-dienst op internet/ }));
    const button = await screen.findByRole("button", { name: "Zet op Gemaskeerd" });
    state.privacy = { ...state.privacy, preset: "strict", in_force: "strict" };
    await user.click(button);
    expect(await screen.findByText("De stand is nu Streng.")).toBeVisible();
    expect(state.puts).toEqual([]);
  });

  it.each([
    ["api.openai.com", /OpenAI/],
    ["llm.example.com", /Eigen adres.*llm\.example\.com/],
  ])("opens on the service that waits for an agreement (%s)", async (host, name) => {
    aiPageServer({ status: { ...external, since: null, supplier: null, host, model: "m" } });
    renderApp(path);
    expect(await screen.findByRole("radio", { name })).toBeChecked();
    expect(screen.getByRole("textbox", { name: /Model/ })).toHaveValue("m");
  });

  it("tells a member about a cloud model without an advice", async () => {
    aiPageServer({ status: { ...local, cloud_model: true } });
    server.use(asRole("member"));
    renderApp(path);
    expect(await screen.findByText("Een model op internet")).toBeVisible();
    expect(screen.queryByText(/kies een ander/)).not.toBeInTheDocument();
  });
});
