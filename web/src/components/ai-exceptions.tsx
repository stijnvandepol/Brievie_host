import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, type Ref, useEffect, useId, useRef, useState } from "react";
import { Button } from "react-aria-components";
import { readAiExclusions, readAiStatus } from "../api/ai";
import { aiExclusionsQuery, aiStatusQuery, personsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { beforeDot, goingAgain, senderAdded, subjectName, type Target } from "./ai-exception-words";
import { AiToggle } from "./ai-toggle";
import { ChangedNote } from "./changed-note";
import { ConfirmDialog } from "./confirm-dialog";
import { Icon } from "./icons";
import { NameAdder } from "./name-adder";
import { ErrorAlert } from "./page";
import { Loading, MessageBar } from "./ui";
import { useExclusionSaves } from "./use-exclusion-saves";

type Status = components["schemas"]["AiStatusOut"];
type Exclusions = components["schemas"]["AiExclusionsOut"];
type Subject = components["schemas"]["AiExclusionSubjectOut"];
type Kind = Target["kind"];

const SCAN_FOLDER = { kind: "source", code: "watch_folder" } as const;

/** One of the four rows, with what happened to its last choice. */
function Row({
  ref,
  title,
  said,
  error,
  children,
}: {
  ref: Ref<HTMLElement>;
  title: string;
  said: string;
  error: unknown;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section ref={ref} tabIndex={-1} className="ai-part" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      {children}
      {/* Always there: a status that appears with its text is not read out everywhere. */}
      <p role="status" className="muted small ai-saving">
        {said}
      </p>
      <ErrorAlert error={error} />
    </section>
  );
}

/** What a subject is recognised by, folded: hundreds of Dutch words, as plain text. */
function SubjectWords({ subject }: { subject: Subject }) {
  const name = subjectName(subject.code);
  const parts = [
    { label: t`Eén van deze woorden is genoeg:`, words: subject.words },
    { label: t`Deze tellen alleen samen met een ander woord:`, words: subject.together },
    { label: t`Deze tellen niet:`, words: subject.ignored },
  ];
  return (
    <details className="ai-words">
      <summary className="ai-words-open">{t`Bekijk de woorden over ${name}`}</summary>
      {parts.map(({ label, words }) =>
        words.length > 0 ? (
          <p key={label}>
            <strong>{label}</strong> <span lang="nl">{words.join(", ")}</span>
          </p>
        ) : null,
      )}
    </details>
  );
}

/** The names on "Nooit naar AI", each with its own button to take it off. */
function NameList({
  label,
  names,
  onRemove,
}: {
  label: string;
  names: { id: string; name: string }[];
  onRemove: (item: { id: string; name: string }, button: Element) => void;
}) {
  if (names.length === 0) return null;
  return (
    <ul className="plain-list ai-names" aria-label={label}>
      {names.map((item) => {
        const { id, name } = item;
        return (
          <li key={id} className="ai-name">
            <span>{name}</span>
            <Button
              className="button-text"
              aria-label={t`Haal ${name} van de lijst`}
              onPress={(event) => onRemove(item, event.target)}
            >
              <Icon name="dismiss" />
            </Button>
          </li>
        );
      })}
    </ul>
  );
}

/** What takes the place of the rows when nobody knows what stands on the list. `problem` is the
 * save that led to it. */
function Unread({
  problem,
  isReading,
  onRetry,
}: {
  problem: unknown;
  isReading: boolean;
  onRetry: () => void;
}) {
  return (
    <>
      <ErrorAlert error={problem} />
      <MessageBar intent="error" role="alert">
        {t`De uitzonderingen kunnen nu niet worden gelezen.`}
      </MessageBar>
      <Button className="button secondary" isPending={isReading} onPress={onRetry}>
        {t`Opnieuw proberen`}
      </Button>
    </>
  );
}

/** The question before letters go again, and the AI as it was when it was put. */
type Asked = { target: Target; status: Status | undefined; changed: number };

/**
 * "Nooit naar AI" for an administrator: subjects, persons, senders and the scan folder. What
 * keeps letters home saves at once. What lets them go again asks first and names the AI they go
 * to; when that is another one by the time of the yes, it asks again. After a save without an
 * answer the rows are gone until the list is read again.
 */
export function AiExceptions({ workspaceId }: { workspaceId: string }) {
  const queryClient = useQueryClient();
  const exclusions = useQuery(aiExclusionsQuery(workspaceId));
  const status = useQuery(aiStatusQuery(workspaceId));
  const persons = useQuery(personsQuery(workspaceId));
  const { save, sending } = useExclusionSaves(workspaceId);
  const [asked, setAsked] = useState<Asked | null>(null);
  // Counts closed questions: a yes that still reads the status then must not go on.
  const closed = useRef(0);
  const reading = useMutation({
    mutationFn: () => readAiExclusions(queryClient, workspaceId),
    networkMode: "always",
  });
  // What happened to the last choice of each row.
  const [said, setSaid] = useState<Partial<Record<Kind, string>>>({});
  const [problems, setProblems] = useState<Partial<Record<Kind, unknown>>>({});
  const place = useRef<HTMLDivElement>(null);
  const rows = useRef<Partial<Record<Kind, HTMLElement | null>>>({});
  // What asked: it is gone when its name left the list, or when the list became unknown.
  const opener = useRef<{ kind: Kind; button: Element } | null>(null);
  // The same after a closed question: a release that was cancelled too late still removes it.
  const waiting = useRef<{ kind: Kind; button: Element } | null>(null);
  const personsHint = useId();
  const sendersHint = useId();

  const isAsking = asked !== null;
  useEffect(() => {
    if (isAsking || opener.current === null) return;
    const { kind, button } = opener.current;
    opener.current = null;
    // After the closed question handed the focus back to what is no longer there.
    window.setTimeout(() => {
      if (button.isConnected) waiting.current = { kind, button };
      else (rows.current[kind] ?? place.current)?.focus();
    }, 0);
  }, [isAsking]);

  // While a save is not over its row stays, to say so.
  const list = exclusions.isError && sending.length === 0 ? undefined : exclusions.data;
  const showsRows = list !== undefined && !reading.isPending;
  // Around a save or a new try, what had the focus can go with the rows or the button.
  const follows = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the rows come or go
  useEffect(() => {
    if (follows.current && document.activeElement === document.body) place.current?.focus();
  }, [showsRows]);

  // After every new list, so after what it removed is really gone from the page.
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the list changes
  useEffect(() => {
    if (waiting.current === null || waiting.current.button.isConnected) return;
    const { kind } = waiting.current;
    waiting.current = null;
    if (document.activeElement === document.body) {
      (rows.current[kind] ?? place.current)?.focus();
    }
  }, [list]);

  function report(kind: Kind, text: string) {
    setSaid((all) => ({ ...all, [kind]: text }));
  }

  function fail(kind: Kind, error: unknown) {
    setProblems((all) => ({ ...all, [kind]: error }));
  }

  /** A new choice in a row: what it said about the one before is over. */
  function clear(kind: Kind) {
    report(kind, "");
    setProblems((all) => ({ ...all, [kind]: null }));
  }

  /** Keeps letters home, at once. Whether it was saved. */
  async function keep(target: Target): Promise<boolean> {
    clear(target.kind);
    follows.current = true;
    try {
      const { before, after } = await save(target, true);
      if (target.kind === "sender") {
        const text = senderAdded(target.name, before?.senders ?? [], after.senders);
        report("sender", text);
      } else if (target.kind === "person") {
        const added = after.persons.find(({ id }) => id === target.id)?.name ?? target.name;
        const name = beforeDot(added);
        report("person", t`Toegevoegd: ${name}.`);
      }
      return true;
    } catch (error) {
      fail(target.kind, error);
      return false;
    }
  }

  function ask(target: Target, button = document.activeElement) {
    clear(target.kind);
    opener.current = button ? { kind: target.kind, button } : null;
    waiting.current = null;
    setAsked({ target, status: status.data, changed: 0 });
  }

  function close() {
    closed.current += 1;
    setAsked(null);
  }

  /** The yes: only for what the question said. Cancelled while it is being saved, it cannot be
   * stopped any more: the row then tells what became of it. */
  async function letGo() {
    if (asked === null) return;
    const round = closed.current;
    const { target } = asked;
    const now = await readAiStatus(queryClient, workspaceId);
    if (closed.current !== round) return;
    if (goingAgain(target, now) !== goingAgain(target, asked.status)) {
      setAsked({ target, status: now, changed: asked.changed + 1 });
      return;
    }
    follows.current = true;
    try {
      await save(target, false);
    } catch (error) {
      // The open question shows it itself.
      if (closed.current === round) throw error;
      fail(target.kind, error);
      return;
    }
    if (closed.current !== round) {
      report(target.kind, t`Annuleren kwam te laat: je keuze is al opgeslagen.`);
      return;
    }
    if (target.kind === "person" || target.kind === "sender") {
      const name = beforeDot(target.name);
      report(target.kind, t`Van de lijst gehaald: ${name}.`);
    }
    close();
  }

  /** A switch was pressed. It stands as the server has it until that has saved the choice, so
   * a press while it saves the one before means nothing. */
  function press(target: Extract<Target, { code: string }>, on: boolean) {
    const isSaving = sending.some(
      ({ target: other }) => "code" in other && other.code === target.code,
    );
    if (isSaving) return;
    if (on) void keep(target);
    else ask(target);
  }

  function rowState(kind: Kind) {
    const isSaving = sending.some(({ target }) => target.kind === kind);
    return {
      ref: (element: HTMLElement | null) => {
        rows.current[kind] = element;
      },
      said: isSaving ? t`Bezig met opslaan` : (said[kind] ?? ""),
      error: problems[kind],
    };
  }

  function rowsOf(list: Exclusions) {
    const { subjects } = list;
    // The subjects with terms in their letters that still go.
    const [first, second] = ["debt", "justice"]
      .filter((code) => subjects.some((item) => item.code === code && !item.never))
      .map(subjectName);
    const going = first && second ? t`${first} of ${second}` : first;
    const listed = new Set(list.persons.map(({ id }) => id));
    // Archived persons too: their names still count.
    const free = (persons.data ?? [])
      .filter((person) => !listed.has(person.id))
      .map((person) => ({
        id: person.id,
        name: person.display_name,
        mark: person.archived ? t`(gearchiveerd)` : undefined,
      }));

    return (
      <>
        <p>
          {t`Dit geldt voor nieuwe brieven, ook bij een AI op je eigen netwerk. Wat al verstuurd is, haal je niet terug.`}
        </p>

        <Row title={t`Onderwerpen`} {...rowState("subject")}>
          {subjects.map((subject) => {
            const { code } = subject;
            const name = subjectName(code);
            return (
              <div key={code}>
                <AiToggle
                  label={t`Nooit naar AI: ${name}`}
                  hint={
                    code === "justice"
                      ? t`Brievie mist hier ongeveer 1 op de 4 brieven.`
                      : undefined
                  }
                  isSelected={subject.never}
                  onChange={(on) => press({ kind: "subject", code }, on)}
                />
                <SubjectWords subject={subject} />
              </div>
            );
          })}
          <p>
            {t`Brievie zoekt naar woorden en mist soms een brief. Dit werkt alleen bij Nederlandse brieven.`}
          </p>
          {going ? (
            <p>
              {t`Wil je brieven over ${going} ook thuishouden? Er staan vaak termijnen in. Die zoek je dan zelf op.`}
            </p>
          ) : null}
        </Row>

        <Row title={t`Personen`} {...rowState("person")}>
          <p id={personsHint}>
            {t`Telt als de naam in de brief staat. Hebben meer mensen hier dezelfde achternaam? Dan telt die alleen met een voorletter erbij. Bij andere brieven kan de naam nog wel meegaan naar de AI, in de lijst met personen.`}
          </p>
          <NameList
            label={t`Personen op Nooit naar AI`}
            names={list.persons}
            onRemove={({ id, name }, button) => ask({ kind: "person", id, name }, button)}
          />
          <ErrorAlert error={persons.error} />
          {/* Not before the names are there: what is typed earlier would suggest nobody. */}
          {persons.data ? (
            <NameAdder
              label={t`Persoon toevoegen`}
              hintId={personsHint}
              options={free}
              onPick={({ id, name }) => void keep({ kind: "person", id, name })}
              onUnknown={() => {
                clear("person");
                report("person", t`Kies een naam uit de lijst.`);
              }}
            />
          ) : persons.isError ? null : (
            <Loading />
          )}
        </Row>

        <Row title={t`Afzenders`} {...rowState("sender")}>
          <p id={sendersHint}>{t`Telt als de naam bovenaan de brief staat.`}</p>
          <NameList
            label={t`Afzenders op Nooit naar AI`}
            names={list.senders.map((name) => ({ id: name, name }))}
            onRemove={({ name }, button) => ask({ kind: "sender", name }, button)}
          />
          <NameAdder
            label={t`Afzender toevoegen`}
            hintId={sendersHint}
            options={list.known_senders.map((name) => ({ id: name, name }))}
            onPick={({ name }) => void keep({ kind: "sender", name })}
            onType={(name) => keep({ kind: "sender", name })}
          />
        </Row>

        <Row title={t`Scanmap`} {...rowState("source")}>
          <AiToggle
            label={t`Nooit naar AI: scanmap`}
            hint={t`Brieven die Brievie zelf uit de scanmap haalt.`}
            isSelected={list.scan_folder}
            onChange={(on) => press(SCAN_FOLDER, on)}
          />
        </Row>
      </>
    );
  }

  const named = asked?.target.kind === "person" || asked?.target.kind === "sender";
  const askedName = asked && "name" in asked.target ? asked.target.name : "";

  return (
    <section ref={place} tabIndex={-1} className="ai-exceptions" aria-label={t`Nooit naar AI`}>
      {showsRows ? (
        rowsOf(list)
      ) : exclusions.isError || reading.isPending ? (
        <Unread
          problem={Object.values(problems).find(Boolean)}
          isReading={reading.isPending}
          onRetry={() => {
            follows.current = true;
            reading.mutate();
          }}
        />
      ) : (
        <Loading />
      )}

      <ConfirmDialog
        isOpen={asked !== null}
        onOpenChange={(open) => {
          if (!open) close();
        }}
        title={named ? t`${askedName} van de lijst halen?` : t`Weer naar de AI laten gaan?`}
        confirmLabel={named ? t`Van de lijst halen` : t`Doorgaan`}
        tone="primary"
        closeOnSuccess={false}
        onConfirm={letGo}
      >
        {asked?.changed ? (
          <ChangedNote key={asked.changed}>
            {t`De AI is intussen anders ingesteld. Lees opnieuw wat er gebeurt als je doorgaat.`}
          </ChangedNote>
        ) : null}
        <p>
          {asked ? goingAgain(asked.target, asked.status) : null}
          {named ? null : <> {t`Doorgaan?`}</>}
        </p>
      </ConfirmDialog>
    </section>
  );
}
