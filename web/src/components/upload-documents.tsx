import { plural, t } from "@lingui/core/macro";
import { useQueryClient } from "@tanstack/react-query";
import { type DragEvent, useId, useRef, useState } from "react";
import { Button } from "react-aria-components";
import { ApiFailure, api, errorMessage } from "../api/client";
import { meQuery } from "../api/queries";
import { isSessionEnded } from "../api/session-expiry";
import { clearUnsent, noteUnsent, queueDone, queueStarted } from "../upload-queues";
import { DOCUMENT_TYPES, typeLabel } from "./document-table";
import { Badge, CheckRow, MessageBar } from "./ui";

/** Intake spec S 2: at most 50 files chosen at once, three requests at a time. */
export const MAX_FILES = 50;
export const PARALLEL = 3;
const ACCEPT = "application/pdf,image/jpeg,image/png";

type OwnFields = {
  kind: "document";
  title: string;
  document_type: string;
  expires_on?: string;
  retain_until?: string;
  private?: boolean;
};

type Item = {
  key: string;
  name: string;
  /** Null once the file is let go of (`unsent`): it must be chosen again. */
  file: File | null;
  /** Kept on a retry: the server answers the same document for the same file. */
  clientId: string;
  own?: OwnFields;
  /** "Niet naar AI", as it was ticked when the file was added (kept on a retry). */
  neverToAi: boolean;
  state: "waiting" | "busy" | "done" | "failed" | "unsent";
  message: string;
};

/** The files of one person that are still to go. Only that person's session may send them. */
type Queue = {
  waiting: Item[];
  /** The keys of the files that did not leave: waiting, or the server is still being asked
   * who is signed in. Emptied when they are counted, so none counts twice. */
  notSent: Set<string>;
  busy: number;
  /** The session ended: nothing more is sent. */
  ended: boolean;
  /** The person is forgotten: nothing more is sent or shown. */
  forgotten: boolean;
  forget: () => void;
};

/** One file to the server; the server's own sentence when it refuses. */
async function send(workspaceId: string, item: Item): Promise<void> {
  const { file, name } = item;
  if (!file) throw new Error("The file of this upload is gone");
  const metadata = JSON.stringify({
    client_id: item.clientId,
    ...(item.own ?? {}),
    // Absent: the letter may go to the AI as the workspace's settings say.
    ...(item.neverToAi ? { never_to_ai: true } : {}),
  });
  const { error } = await api.POST("/api/v1/workspaces/{workspace_id}/documents/files", {
    params: { path: { workspace_id: workspaceId } },
    body: { metadata, file: "" },
    bodySerializer: () => {
      const form = new FormData();
      form.append("metadata", metadata);
      form.append("file", file, name);
      return form;
    },
  });
  if (error !== undefined) throw new ApiFailure(error);
}

/**
 * "Brief toevoegen" and "Document toevoegen" (intake spec S 2, archive W3): PDFs and photos
 * from this computer or phone become letters, or one own document with its archive fields.
 * One request per file, three at a time, a line per file. Not shown to a read-only member.
 */
export function UploadDocuments({ workspaceId, role }: { workspaceId: string; role: string }) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<Item[]>([]);
  const [refusal, setRefusal] = useState("");
  const [dragging, setDragging] = useState(false);
  const [ownOpen, setOwnOpen] = useState(false);
  const [neverToAi, setNeverToAi] = useState(false);
  const letters = useRef<HTMLInputElement>(null);
  /** Whose page this is: `WorkspaceOutlet` draws it afresh for another person. */
  const owner = useRef(queryClient.getQueryData(meQuery.queryKey)?.id);
  const queue = useRef<Queue | null>(null);

  if (role === "viewer") return null;

  const update = (key: string, change: Partial<Item>) =>
    setItems((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)),
    );

  /** The session is over: what did not leave is not sent, and not kept. */
  const endQueue = (current: Queue) => {
    const left = new Set(current.notSent);
    current.ended = true;
    current.waiting = [];
    current.notSent.clear();
    noteUnsent(owner.current, left.size);
    setItems((all) =>
      all.map((one) =>
        left.has(one.key)
          ? { ...one, file: null, state: "unsent", message: t`Niet geüpload.` }
          : one,
      ),
    );
  };

  const upload = async (current: Queue, item: Item) => {
    let left = false;
    try {
      // Asked before every file: somebody else can have signed in, also in another tab, and
      // the file would go along with their session.
      const user = await queryClient.fetchQuery({ ...meQuery, staleTime: 0 });
      if (current.forgotten) return;
      if (user && user.id !== owner.current) {
        current.forget();
        return;
      }
      if (!user || current.ended) {
        endQueue(current);
        return;
      }
      current.notSent.delete(item.key);
      left = true;
      await send(workspaceId, item);
      if (current.forgotten) return;
      update(item.key, {
        state: "done",
        message: item.own
          ? t`Toegevoegd. Brievie leest het document nu.`
          : t`Toegevoegd. Brievie leest de brief nu.`,
      });
      void queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId] });
    } catch (error) {
      // Ended while the server was still being asked: this file is already counted.
      if (current.forgotten || (current.ended && !left)) return;
      if (isSessionEnded(error)) {
        // Refused, so it did not arrive either.
        current.notSent.add(item.key);
        endQueue(current);
        return;
      }
      current.notSent.delete(item.key);
      update(item.key, { state: "failed", message: errorMessage(error) });
    }
  };

  const pump = (current: Queue) => {
    while (current.busy < PARALLEL && current.waiting.length > 0) {
      const item = current.waiting.shift() as Item;
      current.busy += 1;
      update(item.key, { state: "busy", message: t`Bezig met uploaden…` });
      void upload(current, item).finally(() => {
        current.busy -= 1;
        pump(current);
        if (current.busy === 0) queueDone(current.forget);
      });
    }
  };

  const enqueue = (added: Item[]) => {
    let current = queue.current;
    if (!current || current.ended || current.forgotten) {
      const fresh: Queue = {
        waiting: [],
        notSent: new Set(),
        busy: 0,
        ended: false,
        forgotten: false,
        forget: () => {
          fresh.forgotten = true;
          fresh.waiting = [];
          noteUnsent(owner.current, fresh.notSent.size);
          fresh.notSent.clear();
          setItems([]);
        },
      };
      current = fresh;
      queue.current = fresh;
    }
    queueStarted(current.forget);
    current.waiting.push(...added);
    for (const { key } of added) current.notSent.add(key);
    pump(current);
  };

  const start = (added: Item[]) => {
    // Files are chosen again: what was not uploaded before is no longer news.
    clearUnsent();
    setItems((all) => [...all.filter((item) => item.state !== "unsent"), ...added]);
    enqueue(added);
  };

  const addFiles = (files: File[], own?: OwnFields) => {
    setRefusal("");
    if (files.length === 0) return;
    if (files.length > MAX_FILES) {
      setRefusal(t`Kies maximaal 50 bestanden tegelijk.`);
      return;
    }
    start(
      files.map((file) => ({
        key: crypto.randomUUID(),
        name: file.name,
        file,
        clientId: crypto.randomUUID(),
        own,
        // An own document is never read by an AI: the choice is for letters.
        neverToAi: own ? false : neverToAi,
        state: "waiting",
        message: t`Wacht…`,
      })),
    );
  };

  const retry = (item: Item) => {
    const again = { ...item, state: "waiting" as const, message: t`Wacht…` };
    update(item.key, again);
    enqueue([again]);
  };

  const onDrop = (event: DragEvent<HTMLElement>) => {
    event.preventDefault();
    setDragging(false);
    addFiles([...event.dataTransfer.files]);
  };

  const unsent = items.filter((item) => item.state === "unsent").length;

  return (
    <section
      className={dragging ? "upload-zone upload-zone-active" : "upload-zone"}
      aria-label={t`Toevoegen`}
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
    >
      {/* Before the button: it counts for each letter at the moment it is added. */}
      <CheckRow
        checked={neverToAi}
        onChange={setNeverToAi}
        hint={t`Als dit aan staat, stuurt Brievie de brieven die je daarna toevoegt niet naar een AI, ook niet naar een AI op je eigen netwerk. Je vult dan zelf in wat erin staat.`}
      >
        {t`Niet naar AI`}
      </CheckRow>
      <div className="upload-commands">
        <Button className="button" onPress={() => letters.current?.click()}>
          {t`Brief toevoegen`}
        </Button>
        <Button className="button" onPress={() => setOwnOpen((open) => !open)}>
          {t`Document toevoegen`}
        </Button>
        <input
          ref={letters}
          type="file"
          multiple
          accept={ACCEPT}
          hidden
          data-testid="letter-files"
          onChange={(event) => {
            addFiles([...(event.target.files ?? [])]);
            event.target.value = "";
          }}
        />
      </div>
      <p className="muted small">
        {t`Sleep PDF's of foto's hierheen.`}{" "}
        {t`Eén bestand wordt één brief. Zitten er meer brieven in één bestand? Scan of bewaar ze dan los.`}
      </p>
      {ownOpen ? (
        <OwnDocumentForm
          onSubmit={(file, own) => {
            setOwnOpen(false);
            addFiles([file], own);
          }}
        />
      ) : null}
      {refusal ? (
        <p role="alert" className="error-text">
          {refusal}
        </p>
      ) : null}
      {unsent > 0 ? (
        <MessageBar intent="warning" role="alert">
          <p>
            {plural(unsent, {
              one: "Je bent niet meer ingelogd. # bestand is niet geüpload. Log opnieuw in en kies het opnieuw.",
              other:
                "Je bent niet meer ingelogd. # bestanden zijn niet geüpload. Log opnieuw in en kies ze opnieuw.",
            })}
          </p>
        </MessageBar>
      ) : null}
      {items.length > 0 ? (
        <ul className="upload-list" aria-label={t`Bestanden`}>
          {items.map((item) => (
            <li key={item.key}>
              <span className="upload-name">{item.name}</span>{" "}
              {item.neverToAi ? <Badge icon="shield">{t`Niet naar AI`}</Badge> : null}{" "}
              <span role={item.state === "failed" ? "alert" : "status"}>{item.message}</span>
              {item.state === "failed" ? (
                <Button className="button-text" onPress={() => retry(item)}>
                  {t`Opnieuw proberen`}
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

/** An own document: title, type and the archive's dates, then one file. */
function OwnDocumentForm({ onSubmit }: { onSubmit: (file: File, own: OwnFields) => void }) {
  const ids = {
    title: useId(),
    type: useId(),
    expires: useId(),
    retain: useId(),
    own: useId(),
    file: useId(),
  };
  const [title, setTitle] = useState("");
  const [documentType, setDocumentType] = useState<string>(DOCUMENT_TYPES[0]);
  const [expiresOn, setExpiresOn] = useState("");
  const [retainUntil, setRetainUntil] = useState("");
  const [onlyMe, setOnlyMe] = useState(false);
  const [file, setFile] = useState<File | null>(null);

  return (
    <form
      className="upload-own"
      aria-label={t`Document toevoegen`}
      onSubmit={(event) => {
        event.preventDefault();
        if (!file || !title.trim()) return;
        onSubmit(file, {
          kind: "document",
          title: title.trim(),
          document_type: documentType,
          ...(expiresOn ? { expires_on: expiresOn } : {}),
          ...(retainUntil ? { retain_until: retainUntil } : {}),
          // Absent: the server makes the sensitive types private (archive Besluit B3).
          ...(onlyMe ? { private: true } : {}),
        });
      }}
    >
      <div className="field">
        <label htmlFor={ids.title}>{t`Titel`}</label>
        <input
          id={ids.title}
          required
          maxLength={200}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor={ids.type}>{t`Type`}</label>
        <select
          id={ids.type}
          value={documentType}
          onChange={(event) => setDocumentType(event.target.value)}
        >
          {DOCUMENT_TYPES.map((type) => (
            <option key={type} value={type}>
              {typeLabel(type)}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor={ids.expires}>{t`Geldig tot`}</label>
        <input
          id={ids.expires}
          type="date"
          value={expiresOn}
          onChange={(event) => setExpiresOn(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor={ids.retain}>{t`Bewaren tot`}</label>
        <input
          id={ids.retain}
          type="date"
          value={retainUntil}
          onChange={(event) => setRetainUntil(event.target.value)}
        />
      </div>
      <div className="field">
        <label>
          <input
            type="checkbox"
            checked={onlyMe}
            onChange={(event) => setOnlyMe(event.target.checked)}
          />{" "}
          {t`Alleen voor mij`}
        </label>
      </div>
      <div className="field">
        <label htmlFor={ids.file}>{t`Bestand`}</label>
        <input
          id={ids.file}
          type="file"
          accept={ACCEPT}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </div>
      <button type="submit" className="button" disabled={!file || !title.trim()}>
        {t`Toevoegen`}
      </button>
    </form>
  );
}
