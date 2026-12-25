import { screen, waitFor } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { expect } from "vitest";
import type { components } from "./api/schema";
import {
  API,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  server,
  workspace,
} from "./test-utils";

/*
 * A server for the page "AI en privacy" that keeps its state and asks for a yes as the real one
 * does: a choice that needs one answers 409 `ai_privacy_ack_required`, and a yes counts only
 * with the fingerprint of the newest notice (409 `ai_consent_required`).
 */

type Schemas = components["schemas"];
export type Body = Record<string, unknown>;

export const aiPath = `/w/${workspace.id}/ai`;
export const aiBase = `*${API}/workspaces/${workspace.id}/ai`;
export const ALL = ["names", "addresses", "contact", "numbers"];
export const MISTRAL = "https://api.mistral.ai/v1";

/** The whole notice, as the server words it (shortened). */
export const NOTICE =
  "Je kiest dit voor werkruimte Thuis. Lees dit eerst.\n" +
  "\n" +
  "Dit gaat er nooit naartoe:\n" +
  "- De foto's of scans van de pagina's.\n" +
  "\n" +
  "Let op:\n" +
  "- Wat al verstuurd is, haal je niet terug.\n";

/** As an answer: what is left out has its default. */
export type Status = Partial<Schemas["AiStatusOut"]> & { mode: string };

export const external: Status = {
  mode: "external",
  supplier: "mistral",
  host: "api.mistral.ai",
  since: "2026-11-17T14:39:59.238Z",
  has_api_key: true,
  model: "mistral-small-latest",
  paused: false,
};
export const local: Status = { mode: "local", model: "qwen", paused: false };

const suppliers: Schemas["AiSupplierOut"][] = [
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

export function aiPageServer({
  status = external,
  privacy = {},
  choices = {},
  labels = [],
}: {
  status?: Status;
  privacy?: Partial<Schemas["AiPrivacyOut"]>;
  choices?: Partial<Schemas["AiChoicesOut"]>;
  labels?: Schemas["LabelOut"][];
} = {}) {
  const state = {
    status: { ...status } as Status,
    privacy: {
      preset: "masked",
      categories: ALL,
      in_force: "masked",
      applies: status.mode === "external",
      categories_in_force: ALL,
      label_names: true,
      notice: NOTICE,
      more_notice: "",
      notice_outdated: false,
      notice_version: 4,
      ...privacy,
    } as Schemas["AiPrivacyOut"],
    choices: {
      summary: true,
      actions: true,
      payment: true,
      labels: true,
      persons: true,
      paused: status.paused === true,
      differs: [],
      ...choices,
    } as Schemas["AiChoicesOut"],
    autopilot: {
      allowed: true,
      auto_organise: false,
      auto_confirm: false,
      notice: "",
    } as Schemas["AiAutopilotOut"],
    labels,
    /** Whether this change needs a yes; by default Volledig that is not in force. */
    asks: (body: Body): boolean => body.preset === "full" && state.privacy.in_force !== "full",
    /** Of the newest notice; change it for "somebody changed something meanwhile". */
    fingerprint: "f1",
    /** Every write and preview in order: what was asked of which endpoint. */
    puts: [] as { to: string; body: Body }[],
    previews: [] as Body[],
    samples: [] as Body[],
  };

  /** With the tasks that confirming needs and that are off, as the server derives them. */
  function autopilotNow() {
    const needs = (["actions", "payment", "persons"] as const).filter(
      (task) => !state.choices[task],
    );
    return { ...state.autopilot, confirm_needs: needs };
  }

  function refusal(body: Body) {
    if (!state.asks(body)) return null;
    if (body.acknowledged !== true) {
      return HttpResponse.json(errorBody("ai_privacy_ack_required", "Lees eerst de uitleg."), {
        status: 409,
      });
    }
    if (body.consent_fingerprint !== state.fingerprint) {
      return HttpResponse.json(errorBody("ai_consent_required", "Lees eerst wat er gaat."), {
        status: 409,
      });
    }
    return null;
  }

  server.use(
    ...loggedInHandlers(),
    http.get(aiBase, () => HttpResponse.json(state.status)),
    http.get(`${aiBase}/suppliers`, () => HttpResponse.json(suppliers)),
    http.get(`*${API}/workspaces/${workspace.id}/labels`, () => HttpResponse.json(state.labels)),
    http.get(`${aiBase}/autopilot`, () => HttpResponse.json(autopilotNow())),
    http.put(`${aiBase}/autopilot`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push({ to: "autopilot", body });
      const { acknowledged: _yes, ...switches } = body;
      state.autopilot = { ...state.autopilot, ...switches };
      return HttpResponse.json(autopilotNow());
    }),
    http.get(`${aiBase}/privacy`, () => HttpResponse.json(state.privacy)),
    http.get(`${aiBase}/choices`, () => HttpResponse.json(state.choices)),
    // The form in "Waar": a yes for an internet service that has none.
    http.post(`${aiBase}/preview`, async ({ request }) => {
      const body = (await request.json()) as Body;
      const { mode, since, supplier } = state.status;
      const agreed = mode === "external" && Boolean(since) && supplier === body.supplier;
      const needs = body.mode === "external" && !agreed;
      return HttpResponse.json({
        needs_consent: needs,
        notice: needs ? NOTICE : "",
        address: MISTRAL,
        fingerprint: needs ? state.fingerprint : "",
      });
    }),
    http.put(aiBase, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push({ to: "service", body });
      state.status =
        body.mode === "external"
          ? { ...external, supplier: String(body.supplier), paused: state.status.paused }
          : { mode: String(body.mode), has_api_key: false, paused: false };
      return HttpResponse.json(state.status);
    }),
    http.put(`${aiBase}/pause`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push({ to: "pause", body });
      state.status = { ...state.status, paused: body.paused === true };
      state.choices = { ...state.choices, paused: body.paused === true };
      return HttpResponse.json(state.choices);
    }),
    http.put(`${aiBase}/privacy`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push({ to: "privacy", body });
      const refused = refusal(body);
      if (refused) return refused;
      const preset = String(body.preset);
      const kept =
        preset === state.privacy.preset ? state.privacy.label_names : preset !== "strict";
      const labels = typeof body.label_names === "boolean" ? body.label_names : (kept ?? true);
      state.privacy = {
        ...state.privacy,
        preset,
        in_force: preset,
        categories: body.categories as string[],
        categories_in_force: body.categories as string[],
        label_names: labels,
        notice_outdated: false,
      };
      state.choices = { ...state.choices, labels };
      return HttpResponse.json(state.privacy);
    }),
    http.put(`${aiBase}/choices`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push({ to: "choices", body });
      const refused = refusal(body);
      if (refused) return refused;
      const { acknowledged: _yes, consent_fingerprint: _print, ...switches } = body;
      state.choices = { ...state.choices, ...switches };
      if (typeof switches.labels === "boolean") {
        state.privacy = { ...state.privacy, label_names: switches.labels };
      }
      // Confirming ends with a task it needs, and stays off when that task comes back.
      if (autopilotNow().confirm_needs.length > 0) {
        state.autopilot = { ...state.autopilot, auto_confirm: false };
      }
      return HttpResponse.json(state.choices);
    }),
    http.post(`${aiBase}/privacy/preview`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.previews.push(body);
      const needs = state.asks(body);
      return HttpResponse.json({
        needs_consent: needs,
        notice: needs ? NOTICE : "",
        address: MISTRAL,
        fingerprint: needs ? state.fingerprint : "",
      });
    }),
    http.post(`${aiBase}/privacy/sample`, async ({ request }) => {
      state.samples.push((await request.json()) as Body);
      return HttpResponse.json({
        mode: "external",
        preset: "masked",
        sends: true,
        kept: "",
        text: "Een brief.",
      });
    }),
  );
  return state;
}

/** The block "Waar" as an element, to see whether it is open. */
export async function whereBlock(): Promise<HTMLDetailsElement> {
  const heading = await screen.findByRole("heading", { name: "Waar" });
  return heading.closest("details") as HTMLDetailsElement;
}

/** The block with this heading, opened when it is not. */
export async function openBlock(user: UserEvent, title: string): Promise<HTMLDetailsElement> {
  const heading = await screen.findByRole("heading", { name: title, level: 2 });
  const block = heading.closest("details") as HTMLDetailsElement;
  if (!block.open) {
    await user.click(heading);
    await waitFor(() => expect(block.open).toBe(true));
  }
  return block;
}

export async function openWhere(user: UserEvent): Promise<void> {
  await openBlock(user, "Waar");
}

/** Ticks "Ik heb dit gelezen" and presses `button` in the open question. */
export async function agree(user: UserEvent, button: string): Promise<void> {
  await user.click(await screen.findByRole("checkbox", { name: /Ik heb dit gelezen/ }));
  await user.click(screen.getByRole("button", { name: button }));
}
