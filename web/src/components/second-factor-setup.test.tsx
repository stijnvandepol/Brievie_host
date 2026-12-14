import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { API, errorBody, HttpResponse, http, server } from "../test-utils";
import { SecondFactorSetup } from "./second-factor-setup";

const SETUP = `*${API}/me/second-factor/setup`;
const CONFIRM = `*${API}/me/second-factor/setup/confirm`;
const secret = { secret: "ABCD EFGH", otpauth_uri: "otpauth://totp/Brievie?secret=ABCDEFGH" };

function renderSetup(props: { pending?: boolean } = {}) {
  const onDone = vi.fn();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <SecondFactorSetup onDone={onDone} {...props} />
    </QueryClientProvider>,
  );
  return { onDone };
}

describe("second factor setup", () => {
  it("shows the key and the steps, strips spaces from the code and shows the recovery codes once", async () => {
    let sent: unknown;
    server.use(
      http.post(SETUP, () => HttpResponse.json(secret)),
      http.post(CONFIRM, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ recovery_codes: ["aaaa-1111", "bbbb-2222"] });
      }),
    );
    const u = userEvent.setup();
    const { onDone } = renderSetup();
    await u.click(screen.getByRole("button", { name: "Tweestapsverificatie aanzetten" }));

    expect(await screen.findByText("ABCD EFGH")).toBeInTheDocument();
    await u.type(screen.getByLabelText("Code uit de app"), "123 456");
    await u.click(screen.getByRole("button", { name: "Aanzetten" }));

    expect(await screen.findByRole("heading", { name: "Je herstelcodes" })).toBeInTheDocument();
    expect(sent).toEqual({ code: "123456" });
    expect(screen.getByRole("list", { name: "Herstelcodes" })).toHaveTextContent("aaaa-1111");
    // The dialog cannot be dismissed: only "Ik heb ze bewaard" ends the set-up.
    await u.keyboard("{Escape}");
    expect(screen.getByRole("heading", { name: "Je herstelcodes" })).toBeInTheDocument();
    expect(onDone).not.toHaveBeenCalled();
    await u.click(screen.getByRole("button", { name: "Ik heb ze bewaard" }));
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("keeps the form and shows the server's sentence for a wrong code", async () => {
    server.use(
      http.post(SETUP, () => HttpResponse.json(secret)),
      http.post(CONFIRM, () =>
        HttpResponse.json(errorBody("second_factor_invalid", "Die code klopt niet."), {
          status: 400,
        }),
      ),
    );
    const u = userEvent.setup();
    const { onDone } = renderSetup();
    await u.click(screen.getByRole("button", { name: "Tweestapsverificatie aanzetten" }));
    await u.type(await screen.findByLabelText("Code uit de app"), "000000");
    await u.click(screen.getByRole("button", { name: "Aanzetten" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Die code klopt niet.");
    expect(screen.queryByRole("heading", { name: "Je herstelcodes" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Code uit de app")).toBeInTheDocument();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("asks the password again in an older session and stays there on a wrong one", async () => {
    server.use(
      http.post(SETUP, () =>
        HttpResponse.json(errorBody("reauthentication_required", "Vul eerst je wachtwoord in."), {
          status: 403,
        }),
      ),
      http.post(`*${API}/auth/reauthenticate`, () =>
        HttpResponse.json(errorBody("wrong_password", "Je wachtwoord klopt niet."), {
          status: 400,
        }),
      ),
    );
    const u = userEvent.setup();
    renderSetup();
    await u.click(screen.getByRole("button", { name: "Tweestapsverificatie aanzetten" }));
    await u.type(await screen.findByLabelText("Wachtwoord"), "fout");
    await u.click(screen.getByRole("button", { name: "Bevestigen" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Je wachtwoord klopt niet.");
    expect(screen.getByLabelText("Wachtwoord")).toBeInTheDocument();
    expect(screen.queryByText("ABCD EFGH")).not.toBeInTheDocument();
  });

  it("never asks a password in a pending sign-in: the server's refusal is shown", async () => {
    server.use(
      http.post(SETUP, () =>
        HttpResponse.json(errorBody("reauthentication_required", "Vul eerst je wachtwoord in."), {
          status: 403,
        }),
      ),
    );
    const u = userEvent.setup();
    renderSetup({ pending: true });
    await u.click(screen.getByRole("button", { name: "Tweestapsverificatie aanzetten" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Vul eerst je wachtwoord in.");
    expect(screen.queryByLabelText("Wachtwoord")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Tweestapsverificatie aanzetten" })).toBeEnabled();
  });
});
