import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { API, HttpResponse, http, loggedInHandlers, renderApp, server, user } from "../test-utils";

vi.mock("qrcode.react", () => ({
  QRCodeSVG: ({ title }: { title?: string }) => <svg role="img" aria-label={title} />,
}));

const DUE = "2026-12-27T12:00:00Z";
const adminWithoutFactor = {
  ...user,
  is_server_admin: true,
  has_second_factor: false,
  second_factor_due: DUE,
  second_factor_setup_only: false,
};

function asMe(me: object) {
  server.use(
    http.get(`*${API}/me`, () => HttpResponse.json(me)),
    ...loggedInHandlers(),
  );
}

describe("a server admin without two-step verification", () => {
  it("sees a banner with the day and a way to switch it on", async () => {
    asMe(adminWithoutFactor);
    renderApp("/koppel-app");
    expect(
      await screen.findByText(
        "Als serverbeheerder heb je tweestapsverificatie nodig. Zet het aan vóór 27 december.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Tweestapsverificatie aanzetten" })).toHaveAttribute(
      "href",
      "/account/beveiliging",
    );
  });

  it("sees no banner once it is on", async () => {
    asMe({ ...adminWithoutFactor, has_second_factor: true, second_factor_due: null });
    renderApp("/koppel-app");
    await screen.findByRole("button", { name: /^Account/ });
    expect(
      screen.queryByRole("link", { name: "Tweestapsverificatie aanzetten" }),
    ).not.toBeInTheDocument();
  });

  it("is sent to Beveiliging while the session may only set it up", async () => {
    asMe({ ...adminWithoutFactor, second_factor_setup_only: true });
    server.use(
      http.get(`*${API}/me/second-factor`, () =>
        HttpResponse.json({
          enabled: false,
          required: true,
          required_by: "server",
          required_by_workspaces: [],
          grace_until: DUE,
          recovery_codes_left: 0,
        }),
      ),
    );
    renderApp("/koppel-app");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Beveiliging" }),
    ).toBeInTheDocument();
  });
});
