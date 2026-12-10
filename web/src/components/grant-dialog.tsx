import { t } from "@lingui/core/macro";
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import {
  Button,
  Dialog,
  Form,
  Heading,
  Label,
  Modal,
  ModalOverlay,
  Radio,
  RadioGroup,
} from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { membersQuery, meQuery } from "../api/queries";
import { dayFromNow, dayText, lastMomentOf } from "../grant-days";
import { ErrorAlert } from "./page";
import { CheckRow } from "./ui";

type Level = "see" | "handle";

/** Every list a grant changes: the grants, the sight sentences and the letters. */
export async function refreshGrants(queryClient: QueryClient, workspaceId: string) {
  await Promise.all(
    ["post-grants", "post-access", "documents"].map((key) =>
      queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId, key] }),
    ),
  );
}

/** What the receiver will see, from the preview: "Anne ziet dan 214 brieven op jouw naam,
 * geen privépost." */
export function previewSentence(name: string, count: number): string {
  return count === 1
    ? t`${name} ziet dan 1 brief op jouw naam, geen privépost.`
    : t`${name} ziet dan ${count} brieven op jouw naam, geen privépost.`;
}

/** The button says what happens: "Ja, Anne mag meekijken tot 12 januari". */
function yesLabel(name: string, level: Level, day: string): string {
  const until = day ? dayText.format(new Date(lastMomentOf(day))) : "";
  if (level === "handle") {
    return until ? t`Ja, ${name} mag helpen tot ${until}` : t`Ja, ${name} mag helpen`;
  }
  return until ? t`Ja, ${name} mag meekijken tot ${until}` : t`Ja, ${name} mag meekijken`;
}

const LEVELS: Level[] = ["see", "handle"];

function levelName(level: Level): string {
  return level === "handle" ? t`Helpen` : t`Meekijken`;
}

function levelSentence(level: Level): string {
  return level === "handle" ? t`Ook taken afronden en gegevens nakijken.` : t`Alleen lezen.`;
}

type Answer = { token: string; count: number };

/**
 * "Iemand toegang geven" (spec 2026-12-09 S 8.1): the person gives a member sight of the
 * post on their own name. The preset follows the workspace (S 4): Thuis "Meekijken" without
 * an end; Organisatie "Vervanger" (helpen, an end in two weeks, at most 90 days). The server
 * previews what the member will see; the button then says what happens.
 */
export function GrantDialog({
  workspaceId,
  kind,
  personId,
  isOpen,
  onOpenChange,
}: {
  workspaceId: string;
  kind: string;
  personId: string;
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <ModalOverlay isOpen={isOpen} onOpenChange={onOpenChange} isDismissable className="overlay">
      <Modal className="modal">
        <Dialog className="dialog">
          {/* A fresh form every time it opens: the preset again, no old preview. */}
          {isOpen ? (
            <GrantForm
              workspaceId={workspaceId}
              business={kind === "business"}
              personId={personId}
              onClose={() => onOpenChange(false)}
            />
          ) : null}
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}

function GrantForm({
  workspaceId,
  business,
  personId,
  onClose,
}: {
  workspaceId: string;
  business: boolean;
  personId: string;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const ids = useId();
  const me = useQuery(meQuery).data;
  const members = useQuery(membersQuery(workspaceId));
  const others = (members.data ?? []).filter((member) => member.user_id !== me?.id);
  const [granteeId, setGranteeId] = useState("");
  const [chosenLevel, setLevel] = useState<Level>(business ? "handle" : "see");
  const [substitute, setSubstitute] = useState(business);
  const [noEnd, setNoEnd] = useState(!business);
  const [day, setDay] = useState(business ? dayFromNow(14) : "");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<Error | null>(null);
  const name = others.find((member) => member.user_id === granteeId)?.name ?? "";
  // A vervanger helps (review of PR #128, M1): the server refuses another level.
  const level: Level = substitute ? "handle" : chosenLevel;
  // A vervanger always stops (B5): "Geen einddatum" is for a grant without a preset.
  const endless = noEnd && !substitute;
  const endsAt = endless || !day ? null : lastMomentOf(day);
  const grant = {
    person_id: personId,
    grantee_id: granteeId,
    level,
    ends_at: endsAt,
    includes_private: false,
    preset: substitute ? "substitute" : "",
  };

  async function preview(): Promise<Answer> {
    const { data, error } = await api.POST(
      "/api/v1/workspaces/{workspace_id}/post-grants/preview",
      { params: { path: { workspace_id: workspaceId } }, body: grant },
    );
    if (error !== undefined || !data) throw new ApiFailure(error);
    return { token: data.preview_token, count: data.letter_count };
  }

  async function next() {
    setPending(true);
    setFailure(null);
    try {
      if (answer === null) {
        setAnswer(await preview());
        return;
      }
      const { error } = await api.POST("/api/v1/workspaces/{workspace_id}/post-grants", {
        params: { path: { workspace_id: workspaceId } },
        body: { ...grant, confirmed: true, preview_token: answer.token },
      });
      if (error === undefined) {
        await refreshGrants(queryClient, workspaceId);
        onClose();
        return;
      }
      const failed = new ApiFailure(error);
      // Something changed since the preview: show the new one, ask again.
      if (failed.code === "preview_outdated") setAnswer(await preview());
      throw failed;
    } catch (error) {
      setFailure(error instanceof Error ? error : new Error(String(error)));
    } finally {
      setPending(false);
    }
  }

  const locked = answer !== null;
  return (
    <>
      <Heading slot="title" className="dialog-title">
        {t`Iemand toegang geven`}
      </Heading>
      <Form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          void next();
        }}
      >
        <ErrorAlert error={members.error} />
        <div className="field">
          <label htmlFor={`${ids}-member`}>{t`Wie`}</label>
          <select
            id={`${ids}-member`}
            required
            value={granteeId}
            disabled={locked}
            onChange={(event) => setGranteeId(event.target.value)}
          >
            <option value="">{t`Kies iemand`}</option>
            {others.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.name}
              </option>
            ))}
          </select>
        </div>
        <RadioGroup
          className="choice"
          value={level}
          isDisabled={locked || substitute}
          onChange={(value) => setLevel(value === "handle" ? "handle" : "see")}
        >
          <Label className="choice-label">{t`Wat mag die persoon?`}</Label>
          <div className="cards cards-stack">
            {LEVELS.map((option) => (
              <Radio
                key={option}
                value={option}
                className="card"
                aria-label={levelName(option)}
                aria-describedby={`${ids}-${option}`}
              >
                <span className="card-top" aria-hidden="true">
                  <strong>{levelName(option)}</strong>
                  <span className="radio-indicator" />
                </span>
                <span id={`${ids}-${option}`}>{levelSentence(option)}</span>
              </Radio>
            ))}
          </div>
        </RadioGroup>
        {business ? (
          <CheckRow
            checked={substitute}
            disabled={locked}
            onChange={setSubstitute}
            hint={t`Een vervanger heeft altijd een einddatum, hoogstens 90 dagen vooruit.`}
          >
            {t`Vervanger`}
          </CheckRow>
        ) : null}
        {substitute ? null : (
          <CheckRow checked={noEnd} disabled={locked} onChange={setNoEnd}>
            {t`Geen einddatum`}
          </CheckRow>
        )}
        {endless ? null : (
          <div className="field">
            <label htmlFor={`${ids}-day`}>{t`Tot en met`}</label>
            <input
              id={`${ids}-day`}
              type="date"
              required
              value={day}
              min={dayFromNow(0)}
              max={substitute ? dayFromNow(89) : undefined}
              disabled={locked}
              onChange={(event) => setDay(event.target.value)}
            />
          </div>
        )}
        {answer ? (
          <>
            <p>{previewSentence(name, answer.count)}</p>
            <p className="muted">
              {t`Het zijn alle brieven op jouw naam, ook als er nog iemand op staat.`}
            </p>
          </>
        ) : null}
        <ErrorAlert error={failure} />
        <div className="dialog-actions">
          <Button
            className="button secondary"
            onPress={() => {
              if (locked) {
                setAnswer(null);
                setFailure(null);
              } else onClose();
            }}
          >
            {locked ? t`Terug` : t`Annuleren`}
          </Button>
          <Button type="submit" className="button" isPending={pending}>
            {locked ? yesLabel(name, level, endsAt ? day : "") : t`Verder`}
          </Button>
        </div>
      </Form>
    </>
  );
}
