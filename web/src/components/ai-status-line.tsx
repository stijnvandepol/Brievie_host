import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { dateFormat } from "../format";
import { AiPageLink } from "./ai-page-link";
import { Icon } from "./icons";

type AiStatus = components["schemas"]["AiStatusOut"];

const day = dateFormat({ dateStyle: "long" });

/** Where the AI stands, apart from a pause: `asleep` is a service nobody agreed to. */
type Where = "off" | "external" | "asleep" | "local" | "cloud";

export function whereOf(status: AiStatus): Where {
  if (status.mode === "external") return status.since ? "external" : "asleep";
  if (status.mode === "local") return status.cloud_model ? "cloud" : "local";
  return "off";
}

/** The service as a member knows it: its name and country, or else only its address. */
export function serviceName(supplier: string | null | undefined, host: string): string {
  switch (supplier) {
    case "mistral":
      return t`Mistral in Frankrijk (${host})`;
    case "openai":
      return t`OpenAI in de Verenigde Staten (${host})`;
    case "claude":
      return t`Claude van Anthropic in de Verenigde Staten (${host})`;
    default:
      return host;
  }
}

/** The same service in two words, for a sentence that says more: "Mistral (Frankrijk)". */
export function serviceLabel(supplier: string | null | undefined, host: string): string {
  switch (supplier) {
    case "mistral":
      return t`Mistral (Frankrijk)`;
    case "openai":
      return t`OpenAI (Verenigde Staten)`;
    case "claude":
      return t`Claude van Anthropic (Verenigde Staten)`;
    default:
      return host;
  }
}

/** Why nothing goes out with a model in the cloud under "Eigen netwerk". `onPage`: on the page
 * "AI en privacy" itself, where the block to go to is named instead of the page. */
export function cloudModelWarning({ onPage = false } = {}): string {
  return onPage
    ? t`Het gekozen AI-model draait op internet, niet op je eigen netwerk. Brievie stuurt er niets heen en kan nieuwe brieven daarom niet lezen. De beheerder kan bij Waar een ander model kiezen.`
    : t`Het gekozen AI-model draait op internet, niet op je eigen netwerk. Brievie stuurt er niets heen en kan nieuwe brieven daarom niet lezen. De beheerder kan bij AI en privacy een ander model kiezen.`;
}

/** The line itself, for a status that is already known (also one an invitee gets before
 * joining): whether an AI reads the letters, where their text goes and since when. `link`: to
 * the page about it, for who can open that. */
export function AiStatusSentence({ status: data, link }: { status: AiStatus; link?: ReactNode }) {
  let sentence: string;
  let warning = false;
  if (data.paused) {
    // Before anything else: during a pause nothing goes out, whatever is set or missing.
    sentence = t`AI staat op pauze. Er gaat niets naar de AI; Brievie leest nieuwe brieven zonder AI.`;
  } else if (data.mode === "external" && data.host && data.since) {
    const service = serviceName(data.supplier, data.host);
    const since = day.format(new Date(data.since));
    sentence = t`AI aan: tekst van brieven gaat naar ${service}, ingesteld op ${since}.`;
  } else if (data.mode === "external") {
    warning = true;
    sentence = t`AI is ingesteld, maar niemand heeft daar akkoord voor gegeven. De AI leest daarom geen brieven. De beheerder kan AI opnieuw instellen.`;
  } else if (data.mode === "local" && data.cloud_model) {
    warning = true;
    sentence = cloudModelWarning();
  } else if (data.mode === "local") {
    sentence = t`AI aan op je eigen netwerk: de tekst van brieven gaat niet naar een dienst daarbuiten.`;
  } else {
    sentence = t`AI uit: de tekst van brieven gaat naar geen enkele AI-dienst.`;
  }
  return (
    <p className="ai-status muted small">
      <Icon name={warning ? "warning" : "info"} className="ai-status-icon" />
      <span>
        {sentence} {link}
      </span>
    </p>
  );
}

/** The same line for a workspace of the caller. Nothing while the answer is not known. */
export function AiStatusLine({ workspaceId }: { workspaceId: string }) {
  const { data } = useQuery(aiStatusQuery(workspaceId));
  return data ? (
    <AiStatusSentence status={data} link={<AiPageLink workspaceId={workspaceId} />} />
  ) : null;
}
