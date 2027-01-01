import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hideBackupProblem, isBackupProblemHidden } from "../backup-warning";
import { isDismissedPending, showDismissed } from "../duplicate-notice";
import { showLetterGone, takeLetterGone } from "../lost-letter";
import { requestSearch } from "../search-term";
import {
  API,
  comeBack,
  documentDetail,
  documentHandlers,
  documentSummary,
  errorBody,
  gate,
  HttpResponse,
  http,
  loggedInHandlers,
  renderRealApp,
  server,
  twoWorkspaces,
  user,
  workspace,
} from "../test-utils";
import { showUndo } from "../undo-trash";
import { ApiFailure, api } from "./client";
import { forgetPerson } from "./person";

/*
 * Mara reads a private letter; then Bram signs in, in the same tab without a reload. Bram may
 * not see that letter: the server answers 404. Bram's own answers are held back, so anything
 * of Mara's that is still in memory would be on the screen meanwhile.
 */

const SECRET = "Zqnotaris Advocaten";
const mara = { ...user, id: "a1111111-1111-4111-8111-111111111111", name: "Mara" };
const bram = { ...user, id: "b2222222-2222-4222-8222-222222222222", name: "Bram" };
const base = `*${API}/workspaces/${workspace.id}`;
const letterPath = `/w/${workspace.id}/post/${documentSummary.id}`;
const NOT_FOUND = "We kunnen dit document niet vinden.";

/** Whose session cookie the browser has now. */
let session: "mara" | "bram" | null = "mara";
let needsSetup = false;
let letterRequests = 0;
let letterRefusals = 0;
let hold = gate();

const ended = () =>
  HttpResponse.json(errorBody("not_authenticated", "Je bent niet ingelogd."), { status: 401 });

beforeEach(() => {
  session = "mara";
  needsSetup = false;
  letterRequests = 0;
  letterRefusals = 0;
  hold = gate();
  const signsIn = (answer: object) => () => {
    session = "bram";
    needsSetup = false;
    return HttpResponse.json(answer);
  };
  server.use(
    // Without a session only the open endpoints answer; with one, the handlers below do.
    http.all(`*${API}/*`, ({ request }) => {
      if (session !== null || /\/api\/v1\/(auth|setup|invitations)\b/.test(request.url)) return;
      if (request.url.endsWith(`/documents/${documentSummary.id}`)) letterRefusals += 1;
      return ended();
    }),
    http.get(`*${API}/setup`, () => HttpResponse.json({ needs_setup: needsSetup })),
    http.get(`*${API}/me`, () => HttpResponse.json(session === "bram" ? bram : mara)),
    http.get(`${base}/documents/${documentSummary.id}`, async () => {
      letterRequests += 1;
      if (session !== "bram")
        return HttpResponse.json({ ...documentDetail, sender: SECRET, visibility: "restricted" });
      await hold.opened;
      return HttpResponse.json(errorBody("document_not_found", NOT_FOUND), { status: 404 });
    }),
    http.get(`${base}/documents`, async () => {
      if (session !== "bram") return HttpResponse.json([{ ...documentSummary, sender: SECRET }]);
      await hold.opened;
      return HttpResponse.json([]);
    }),
    http.post(`*${API}/auth/password-reset`, signsIn(bram)),
    http.post(`*${API}/setup`, signsIn({ user: bram, workspace })),
    http.post(`*${API}/invitations/lookup`, () =>
      HttpResponse.json({
        workspace_name: workspace.name,
        invited_by: "Anna",
        role: "member",
        email_fixed: false,
        person_name: "",
        ai: {
          mode: "off",
          has_api_key: false,
          auto_confirm: false,
          auto_organise: false,
          autopilot_allowed: true,
          cloud_model: false,
        },
      }),
    ),
    http.post(`*${API}/invitations/accept`, signsIn({ user: bram, workspace })),
    http.post(`*${API}/devices/pairing-codes`, () =>
      HttpResponse.json(errorBody("pairing_unavailable", "Nu niet."), { status: 409 }),
    ),
    twoWorkspaces(),
    ...loggedInHandlers(),
    ...documentHandlers(),
  );
});

afterEach(() => {
  // The notes are module state: read them away, whatever a test left.
  takeLetterGone(workspace.id);
  hold.open();
});

const open = (path: string) => ({ ...renderRealApp(path), u: userEvent.setup() });

type Opened = ReturnType<typeof open>;

/** Mara's list and then Mara's letter, both loaded. */
async function maraReads(): Promise<Opened> {
  const app = open(`/w/${workspace.id}/mijn-post`);
  await screen.findAllByText(SECRET);
  act(() => app.history.push(letterPath));
  await screen.findByRole("heading", { level: 1, name: SECRET });
  // Opening a letter marks it read and asks a few things again: let that finish.
  await pause();
  await waitFor(() => expect(app.queryClient.isFetching()).toBe(0));
  return app;
}

async function sessionExpires() {
  session = null;
  comeBack();
  await screen.findByRole("heading", { level: 1, name: "Inloggen" });
}

/** Whether Mara's letter was on the page or in the tab's title at any moment since the call. */
function watchSecret() {
  let seen = false;
  const look = () => {
    seen ||= `${document.title} ${document.body.textContent}`.includes(SECRET);
  };
  look();
  const observer = new MutationObserver(look);
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
    characterData: true,
  });
  return () => {
    look();
    return seen;
  };
}

const pause = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 100)));

const inMemory = ({ queryClient }: Opened) =>
  JSON.stringify(
    queryClient
      .getQueryCache()
      .getAll()
      .map((query) => query.state.data ?? null),
  );

async function signIn({ u }: Opened, who: "mara" | "bram", { code = false } = {}) {
  const account = who === "mara" ? mara : bram;
  const done = () => {
    session = who;
    return HttpResponse.json(account);
  };
  server.use(
    http.post(`*${API}/auth/login`, () =>
      code ? HttpResponse.json({ step: "code", expires_in_seconds: 300 }, { status: 202 }) : done(),
    ),
    http.post(`*${API}/auth/login/code`, done),
  );
  await u.type(await screen.findByRole("textbox", { name: /e-mailadres/i }), "wie@example.nl");
  await u.type(screen.getByLabelText(/wachtwoord/i), "een-lang-wachtwoord");
  await u.click(screen.getByRole("button", { name: /^inloggen$/i }));
  if (!code) return;
  await u.type(await screen.findByRole("textbox", { name: "Code" }), "123456");
  await u.click(screen.getByRole("button", { name: /^inloggen$/i }));
}

async function resetPassword({ u, history }: Opened) {
  act(() => history.push("/wachtwoord-herstellen#reset-token"));
  await u.type(await screen.findByLabelText("Nieuw wachtwoord"), "nieuw wachtwoord 22");
  await u.type(screen.getByLabelText("Herhaal nieuw wachtwoord"), "nieuw wachtwoord 22");
  await u.click(screen.getByRole("button", { name: "Wachtwoord opslaan" }));
  await screen.findByRole("heading", { level: 1, name: "Mijn post" });
}

async function acceptInvitation({ u, history }: Opened) {
  act(() => history.push("/uitnodiging#invite-token"));
  await u.type(await screen.findByRole("textbox", { name: "Naam" }), "Bram");
  await u.type(screen.getByRole("textbox", { name: "E-mailadres" }), "bram@example.nl");
  await u.type(screen.getByLabelText("Wachtwoord"), "een lang wachtwoord 1");
  await u.click(screen.getByRole("button", { name: "Account maken en meedoen" }));
  await screen.findByRole("heading", { level: 1, name: "Welkom bij Thuis" });
}

async function setUp({ u, history }: Opened) {
  needsSetup = true;
  act(() => history.push("/setup"));
  await u.click(await screen.findByRole("radio", { name: /Thuis/ }));
  await u.type(screen.getByRole("textbox", { name: /^Naam, bijvoorbeeld/ }), "Ons huis");
  await u.type(screen.getByRole("textbox", { name: /^je naam/i }), "Bram");
  await u.type(screen.getByRole("textbox", { name: /e-mailadres/i }), "bram@example.nl");
  await u.type(screen.getByLabelText(/^wachtwoord/i), "een-lang-wachtwoord");
  await u.type(screen.getByRole("textbox", { name: /installatiecode/i }), "abc-def");
  await u.click(screen.getByRole("button", { name: /^start/i }));
  await screen.findByRole("heading", { level: 1, name: "Zo is Brievie nu ingesteld" });
}

/** Bram goes to Mara's letter on purpose: nothing while the server thinks, then its answer. */
async function bramTriesTheLetter({ history }: Opened) {
  letterRequests = 0;
  act(() => history.push(letterPath));
  await waitFor(() => expect(letterRequests).toBeGreaterThan(0));
  await pause();
  hold.open();
  await screen.findByText(NOT_FOUND);
}

describe("the next person in the same tab", () => {
  it.each([
    ["the password", false],
    ["the password and a code", true],
  ])("sees nothing of an expired session after signing in with %s", async (_way, code) => {
    const app = await maraReads();
    await sessionExpires();
    const seen = watchSecret();
    await signIn(app, "bram", { code });

    // Not on the letter in the address of the login screen, but on the start page.
    await screen.findByRole("heading", { level: 1, name: "Mijn post" });
    expect(app.history.location.pathname).toBe(`/w/${workspace.id}/mijn-post`);
    await bramTriesTheLetter(app);
    expect(seen()).toBe(false);
  });

  // Mara's session is over, but this tab has not noticed: there is no login screen in between.
  it.each([
    ["a reset link", resetPassword],
    ["an invitation", acceptInvitation],
    ["the setup", setUp],
  ])("sees nothing after signing in through %s", async (_way, enter) => {
    const app = await maraReads();
    session = null;
    await enter(app);
    const seen = watchSecret();
    expect(inMemory(app)).not.toContain(SECRET);
    await bramTriesTheLetter(app);
    expect(seen()).toBe(false);
  });

  it("gets no search term, undo bar or note of the person before", async () => {
    const app = await maraReads();
    act(() => {
      requestSearch("scheiding");
      showUndo(workspace.id, documentSummary.id);
      showDismissed(workspace.id);
      showLetterGone(workspace.id);
    });
    await screen.findByRole("button", { name: "Ongedaan maken" });
    session = null;
    await resetPassword(app);
    expect(screen.queryByRole("button", { name: "Ongedaan maken" })).not.toBeInTheDocument();
    expect(isDismissedPending(workspace.id)).toBe(false);
    expect(takeLetterGone(workspace.id)).toBe(false);
    act(() => app.history.push(`/w/${workspace.id}/zoeken`));
    await screen.findByRole("heading", { level: 1, name: "Zoeken" });
    expect(screen.getByRole("searchbox", { name: "Zoeken in je post" })).toHaveValue("");
  });

  it("does not get a late answer to what the person before saved", async () => {
    const late = gate();
    let saving = false;
    let answered = false;
    server.use(
      http.patch(`${base}/documents/${documentSummary.id}/details`, async () => {
        saving = true;
        await late.opened;
        answered = true;
        return HttpResponse.json({ ...documentDetail, sender: SECRET, never_to_ai: true });
      }),
    );
    const app = await maraReads();
    await app.u.click(screen.getByRole("checkbox", { name: /^Niet naar AI/ }));
    await waitFor(() => expect(saving).toBe(true));
    await sessionExpires();
    hold.open();
    await signIn(app, "bram");
    await screen.findByRole("heading", { level: 1, name: "Mijn post" });
    late.open();
    await waitFor(() => expect(answered).toBe(true));
    await pause();
    expect(inMemory(app)).not.toContain(SECRET);
  });

  it("who signed in in another tab sees nothing once this tab comes back", async () => {
    const app = await maraReads();
    session = "bram";
    comeBack();
    await screen.findByRole("heading", { level: 1, name: "Mijn post" });
    expect(document.body).not.toHaveTextContent(SECRET);
    expect(inMemory(app)).not.toContain(SECRET);
    expect(app.history.location.pathname).toBe(`/w/${workspace.id}/mijn-post`);
  });

  it("who signed in in another tab sees nothing when moving on in this tab", async () => {
    const app = await maraReads();
    act(() => app.history.push("/account/wachtwoord"));
    await screen.findByRole("heading", { level: 1, name: "Wachtwoord wijzigen" });
    session = "bram";
    const seen = watchSecret();
    act(() => app.history.push(letterPath));
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { level: 1, name: "Wachtwoord wijzigen" }),
      ).not.toBeInTheDocument(),
    );
    await pause();
    hold.open();
    await pause();
    expect(seen()).toBe(false);
    expect(inMemory(app)).not.toContain(SECRET);
  });
});

describe("what the person before left on the open page", () => {
  it("is gone at once for who signed in in another tab, also a term that was only typed", async () => {
    const app = open(`/w/${workspace.id}/mijn-post`);
    await screen.findAllByText(SECRET);
    const field = () => screen.getByRole("searchbox", { name: "Zoeken in je post" });
    await app.u.type(field(), "scheiding");
    expect(field()).toHaveValue("scheiding");

    // The start page is held back: the page of the person before must be empty before it opens.
    const start = gate();
    let starting = false;
    server.use(
      http.get(`*${API}/setup`, async () => {
        starting = true;
        await start.opened;
        return HttpResponse.json({ needs_setup: false });
      }),
    );
    session = "bram";
    comeBack();
    try {
      await waitFor(() => expect(field()).toHaveValue(""));
      expect(document.body).not.toHaveTextContent(SECRET);
      await waitFor(() => expect(starting).toBe(true));
    } finally {
      start.open();
      hold.open();
    }
    // `/` leads back to this same page.
    await pause();
    expect(app.history.location.pathname).toBe(`/w/${workspace.id}/mijn-post`);
    expect(await screen.findByRole("heading", { level: 1, name: "Mijn post" })).toBeInTheDocument();
    expect(field()).toHaveValue("");
  });

  it("does not throw somebody out of the invitation page with a late refusal", async () => {
    session = null;
    const app = open("/uitnodiging#invite-token");
    const title = { level: 1, name: /Anna nodigt je uit/ };
    await screen.findByRole("heading", title);
    await act(async () => {
      await app.queryClient
        .fetchQuery({
          queryKey: ["late"],
          queryFn: () => {
            throw new ApiFailure({ code: "not_authenticated", message: "Je bent niet ingelogd." });
          },
        })
        .catch(() => undefined);
    });
    await pause();
    expect(screen.getByRole("heading", title)).toBeInTheDocument();
    expect(app.history.location.pathname).toBe("/uitnodiging");
  });
});

describe("the login screen after an expired session", () => {
  it("has nothing of the person in memory, and the closed page asked nothing again", async () => {
    const app = await maraReads();
    await sessionExpires();
    await pause();
    expect(inMemory(app)).not.toContain(SECRET);
    const personal = app.queryClient
      .getQueryCache()
      .getAll()
      .filter((query) => query.state.data !== null && query.queryKey[0] !== "setup-status");
    expect(personal.map((query) => query.queryKey)).toEqual([]);
    expect(app.queryClient.getMutationCache().getAll()).toEqual([]);
    // Once, when the tab came back.
    expect(letterRefusals).toBe(1);
    expect(screen.getByRole("heading", { level: 1, name: "Inloggen" })).toBeInTheDocument();
  });

  it.each([
    ["the password", false],
    ["the password and a code", true],
  ])("brings the same person back to the letter after %s", async (_way, code) => {
    const app = await maraReads();
    await sessionExpires();
    await signIn(app, "mara", { code });
    expect(await screen.findByRole("heading", { level: 1, name: SECRET })).toBeInTheDocument();
    expect(app.history.location.pathname).toBe(letterPath);
  });

  it.each(["//evil.com", "https://evil.com", "/\\evil"])(
    "does not follow the redirect %s outside the app, also for the same person",
    async (target) => {
      const app = await maraReads();
      await sessionExpires();
      act(() => app.history.replace(`/login?redirect=${encodeURIComponent(target)}`));
      await signIn(app, "mara");
      expect(await screen.findByRole("heading", { name: "Mijn post" })).toBeInTheDocument();
      expect(app.history.location.href).toBe(`/w/${workspace.id}/mijn-post`);
    },
  );
});

/** Every upload waits for the test's answer; `sent` has the names of the files that left. */
function holdUploads() {
  const sent: string[] = [];
  const answers = new Map<string, (answer: object) => void>();
  const original = api.POST.bind(api);
  vi.spyOn(api, "POST").mockImplementation(((
    path: string,
    init: { bodySerializer: () => FormData },
  ) => {
    if (!path.endsWith("/documents/files")) return original(path as never, init as never);
    const { name } = init.bodySerializer().get("file") as File;
    sent.push(name);
    return new Promise((resolve) => answers.set(name, resolve as (answer: object) => void));
  }) as typeof api.POST);
  const answer = (name: string, body: object) => act(async () => answers.get(name)?.(body));
  return {
    sent,
    accept: (name: string) => answer(name, { data: documentSummary, response: new Response() }),
    refuse: (name: string) =>
      answer(name, {
        error: errorBody("not_authenticated", "Je bent niet ingelogd."),
        response: new Response(null, { status: 401 }),
      }),
  };
}

describe("the upload queue of the person before", () => {
  const names = [1, 2, 3, 4, 5].map((n) => `brief-${n}.pdf`);
  const firstThree = names.slice(0, 3);
  const ADDED = "Toegevoegd. Brievie leest de brief nu.";

  afterEach(() => vi.restoreAllMocks());

  /** Mara adds five letters: three are on their way (the most at once), two wait. */
  async function maraUploads() {
    const uploads = holdUploads();
    const app = open(`/w/${workspace.id}/archief`);
    const files = names.map((name) => new File(["%PDF-1.4"], name, { type: "application/pdf" }));
    await app.u.upload(await screen.findByTestId("letter-files"), files);
    await waitFor(() => expect(uploads.sent).toHaveLength(3));
    expect([...uploads.sent].sort()).toEqual(firstThree);
    return { app, uploads };
  }

  async function finishTheFirstThree({ accept }: ReturnType<typeof holdUploads>) {
    for (const name of firstThree) await accept(name);
    await pause();
  }

  it("sends nothing more once somebody else signed in in another tab", async () => {
    const { uploads } = await maraUploads();
    session = "bram";
    await uploads.accept("brief-1.pdf");
    await screen.findByRole("heading", { level: 1, name: "Mijn post" });
    await finishTheFirstThree(uploads);
    expect(uploads.sent).toHaveLength(3);
    expect(document.body).not.toHaveTextContent("brief-");
    expect(screen.queryByText(/niet geüpload/)).not.toBeInTheDocument();
  });

  const NOTE =
    "Het uploaden stopte omdat je niet meer was ingelogd. 2 bestanden zijn niet geüpload. Kies ze opnieuw. Controleer ook of je andere bestanden zijn aangekomen.";

  /** Only the person who chose the files hears how many did not go, and only once. */
  async function hearsAboutTheRest(app: Opened, who: "mara" | "bram") {
    if (who === "bram") {
      expect(screen.queryByText(/niet geüpload/)).not.toBeInTheDocument();
      return;
    }
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
    act(() => app.history.push(`/w/${workspace.id}/zoeken`));
    await screen.findByRole("heading", { level: 1, name: "Zoeken" });
    expect(screen.queryByText(/niet geüpload/)).not.toBeInTheDocument();
  }

  const nextInThisTab = [
    ["bram", "Mijn post"],
    ["mara", "Archief"],
  ] as const;

  // Also for Mara: the queue was forgotten with the rest at the login screen.
  it.each(nextInThisTab)("sends nothing more after %s signs in in this tab", async (who, page) => {
    const { app, uploads } = await maraUploads();
    await sessionExpires();
    await signIn(app, who);
    await screen.findByRole("heading", { level: 1, name: page });
    await finishTheFirstThree(uploads);
    expect(uploads.sent).toHaveLength(3);
    expect(document.body).not.toHaveTextContent("brief-");
    await hearsAboutTheRest(app, who);
  });

  it.each(nextInThisTab)("that finds the session over tells only Mara (%s)", async (who, page) => {
    const { app, uploads } = await maraUploads();
    session = null;
    // The queue asks who is signed in for the next file, and the page asks its lists again.
    await uploads.accept("brief-1.pdf");
    await screen.findByRole("heading", { level: 1, name: "Inloggen" });
    await signIn(app, who);
    await screen.findByRole("heading", { level: 1, name: page });
    await hearsAboutTheRest(app, who);
    expect(uploads.sent).toHaveLength(3);
  });

  it("tells Mara also when another page was open when the session ended", async () => {
    const { app, uploads } = await maraUploads();
    act(() => app.history.push(`/w/${workspace.id}/mijn-post`));
    await screen.findByRole("heading", { level: 1, name: "Mijn post" });
    session = null;
    await uploads.accept("brief-1.pdf");
    await screen.findByRole("heading", { level: 1, name: "Inloggen" });
    await signIn(app, "mara");
    await screen.findByRole("heading", { level: 1, name: "Mijn post" });
    await hearsAboutTheRest(app, "mara");
    expect(uploads.sent).toHaveLength(3);
  });

  it("sends nothing more once the person is forgotten, as after signing out", async () => {
    const { app, uploads } = await maraUploads();
    act(() => forgetPerson(app.queryClient));
    await finishTheFirstThree(uploads);
    expect(uploads.sent).toHaveLength(3);
    expect(document.body).not.toHaveTextContent("brief-");
  });

  it("stops at a refused session and says how many files to choose again", async () => {
    const { uploads } = await maraUploads();
    await uploads.refuse("brief-2.pdf");
    await uploads.accept("brief-1.pdf");
    await uploads.accept("brief-3.pdf");
    expect(
      await screen.findByText(
        "Je bent niet meer ingelogd. 3 bestanden zijn niet geüpload. Log opnieuw in en kies ze opnieuw.",
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByText(ADDED)).toHaveLength(2);
    expect(screen.getAllByText("Niet geüpload.")).toHaveLength(3);
    await pause();
    expect(uploads.sent).toHaveLength(3);
  });

  it("sends every file while the same person stays signed in", async () => {
    const { uploads } = await maraUploads();
    for (const name of names) {
      await waitFor(() => expect(uploads.sent).toContain(name));
      await uploads.accept(name);
    }
    await waitFor(() => expect(screen.getAllByText(ADDED)).toHaveLength(5));
    expect([...uploads.sent].sort()).toEqual(names);
  });
});

describe("the back-up banner of a server admin", () => {
  const REGION = { name: "Stand van de back-up" };

  /** Mara is a server admin with a visible banner. Counts what others ask of the back-up. */
  async function maraSeesTheBanner() {
    const asked = { byOthers: 0 };
    server.use(
      http.get(`*${API}/me`, () => {
        if (session === null) return ended();
        return HttpResponse.json(session === "bram" ? bram : { ...mara, is_server_admin: true });
      }),
      http.get(`*${API}/server/backup-status`, () => {
        if (session !== "mara") {
          asked.byOthers += 1;
          return HttpResponse.json(errorBody("forbidden", "Nee."), { status: 403 });
        }
        return HttpResponse.json({
          destination: "none",
          last_success_at: null,
          last_success_size_bytes: null,
          last_failure_at: null,
          last_failure_reason: "",
          last_check_at: null,
          running: false,
          late: false,
          destination_ready: true,
          first_backup_at: null,
          running_too_long: false,
        });
      }),
      http.post(`*${API}/auth/logout`, () => {
        session = null;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const app = open(`/w/${workspace.id}/mijn-post`);
    await screen.findByRole("region", REGION);
    hideBackupProblem("first", mara.id);
    return { app, asked };
  }

  async function nothingIsLeft(asked: { byOthers: number }) {
    await screen.findByRole("button", { name: "Account: Bram" });
    await pause();
    expect(asked.byOthers).toBe(0);
    expect(screen.queryByRole("region", REGION)).not.toBeInTheDocument();
    expect(isBackupProblemHidden("first", mara.id)).toBe(false);
  }

  it("is gone for a member who signs in after Mara signed out", async () => {
    const { app, asked } = await maraSeesTheBanner();
    await app.u.click(screen.getByRole("button", { name: "Account: Mara" }));
    await app.u.click(await screen.findByRole("button", { name: "Uitloggen" }));
    await screen.findByRole("heading", { level: 1, name: "Inloggen" });
    await signIn(app, "bram");
    await nothingIsLeft(asked);
  });

  it("is gone for a member who signed in in another tab, without asking for them", async () => {
    const { asked } = await maraSeesTheBanner();
    session = "bram";
    comeBack();
    await nothingIsLeft(asked);
  });
});
