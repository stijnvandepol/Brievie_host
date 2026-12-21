import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { API, HttpResponse, http, loggedInHandlers, renderApp, server, user } from "../test-utils";

const serverAdmin = { ...user, is_server_admin: true };

const ownTunnel = {
  hostname: "192.168.1.20",
  vpn_hostname: "",
  public_hostname: "brievie.example.nl",
  addresses: [
    { url: "https://192.168.1.20:443", kind: "home", certificate: "private_ca" },
    { url: "https://brievie.example.nl", kind: "public", certificate: "public" },
  ],
  public_web: false,
  tunnel: { token_set: false, connected: "not_set" },
  trusted_proxies: ["192.168.1.20/32"],
  second_factor_available: true,
  seen_as: { route: "private", secure: true, client_ip: "192.168.1.30", peer_ip: "172.18.0.1" },
  checks: [
    { code: "public_web_off", level: "ok" },
    { code: "public_name_from_untrusted_source", level: "warning" },
    { code: "app_update_needed", level: "warning" },
  ],
  docs_url: "https://brievie.com/nl/install/#publieke-toegang",
};

function asServerAdmin(found: object) {
  server.use(
    http.get(`*${API}/me`, () => HttpResponse.json(serverAdmin)),
    ...loggedInHandlers(),
    http.get(`*${API}/server/external-access`, () => HttpResponse.json(found)),
  );
}

describe("the external access page", () => {
  it("shows one panel per way with on/off", async () => {
    asServerAdmin(ownTunnel);
    renderApp("/server/van-buiten");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Van buiten bereikbaar" }),
    ).toBeInTheDocument();
    const home = await screen.findByRole("region", { name: /Thuisnetwerk/ });
    expect(within(home).getByText("Aan")).toBeInTheDocument();
    expect(within(home).getByText("https://192.168.1.20:443")).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: /VPN/ })).getByText("Uit"),
    ).toBeInTheDocument();
    const own = screen.getByRole("region", { name: /Eigen tunnel of reverse proxy/ });
    expect(within(own).getByText("Aan")).toBeInTheDocument();
    expect(within(own).getByText("https://brievie.example.nl")).toBeInTheDocument();
    expect(within(own).getByText("192.168.1.20/32")).toBeInTheDocument();
    expect(within(own).getByText("brievie.example.nl")).toBeInTheDocument();
    // Brievie runs no tunnel any more: nothing about a token or a Cloudflare panel.
    expect(screen.queryByRole("region", { name: /Cloudflare Tunnel/ })).not.toBeInTheDocument();
  });

  it("shows each check with text and icon, not colour alone", async () => {
    asServerAdmin(ownTunnel);
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("In orde");
    expect(items[0]).toHaveTextContent("Via het publieke adres werkt alleen de app.");
    expect(items[1]).toHaveTextContent("Let op");
    expect(items[1]).toHaveTextContent("Er kwamen verzoeken voor de publieke naam binnen");
    for (const item of items) {
      expect(item.querySelector("svg")).not.toBeNull();
    }
  });

  it("says when Brievie cannot read post, and when it reads without the network shield", async () => {
    asServerAdmin({
      ...ownTunnel,
      checks: [
        { code: "parser_unavailable", level: "problem" },
        { code: "parser_unfiltered", level: "warning" },
      ],
    });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Probleem");
    expect(items[0]).toHaveTextContent(
      "Brievie kan nu geen post lezen. Een PDF neemt Brievie hier niet aan",
    );
    expect(items[1]).toHaveTextContent("Let op");
    expect(items[1]).toHaveTextContent("zonder afscherming van het netwerk");
  });

  it("says when the server could not read its own addresses", async () => {
    asServerAdmin({
      ...ownTunnel,
      checks: [{ code: "own_addresses_unknown", level: "problem" }],
    });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Probleem");
    expect(items[0]).toHaveTextContent(
      "Brievie kon bij het starten de eigen netwerkadressen niet lezen.",
    );
  });

  it("says when Brievie sees only Docker's own address", async () => {
    asServerAdmin({ ...ownTunnel, checks: [{ code: "docker_gateway_only", level: "warning" }] });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Let op");
    expect(items[0]).toHaveTextContent("Brievie ziet alleen het adres van Docker zelf");
    expect(items[0]).toHaveTextContent("BRIEVIE_TRUST_DOCKER_GATEWAY=true");
  });

  it("says when old copies of the keys may still be in Docker volumes", async () => {
    asServerAdmin({ ...ownTunnel, checks: [{ code: "old_key_copies", level: "warning" }] });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Let op");
    expect(items[0]).toHaveTextContent(
      "Er kunnen nog oude kopieën van je sleutels in Docker-volumes staan.",
    );
  });

  it("says that reading is unavailable here, with the reason", async () => {
    asServerAdmin({ ...ownTunnel, checks: [{ code: "reading_unavailable", level: "problem" }] });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Probleem");
    expect(items[0]).toHaveTextContent("Brieven lezen is op deze server niet beschikbaar.");
    expect(items[0]).toHaveTextContent("de kernel mist het filter");
    expect(items[0]).toHaveTextContent("het compose-bestand met de aparte parsercontainer");
  });

  it("says that the separate parser container reads the post", async () => {
    asServerAdmin({ ...ownTunnel, checks: [{ code: "reading_external", level: "ok" }] });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("In orde");
    expect(items[0]).toHaveTextContent(
      "Brieven worden gelezen in de aparte parsercontainer, die geen netwerk heeft.",
    );
  });

  it("warns, without refusing, when the port or the back-up folder is not last start's", async () => {
    asServerAdmin({
      ...ownTunnel,
      checks: [
        { code: "https_port_changed", level: "warning" },
        { code: "backup_folder_gone", level: "warning" },
      ],
    });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Let op");
    expect(items[0]).toHaveTextContent("De HTTPS-poort is anders dan bij de vorige start");
    expect(items[1]).toHaveTextContent("De back-upmap is niet meer gekoppeld");
  });

  it("shows the PostgreSQL version, the collation advice and the old volume", async () => {
    asServerAdmin({
      ...ownTunnel,
      checks: [
        { code: "postgres_version", level: "ok", value: "18.4" },
        { code: "collation_differs", level: "warning" },
        { code: "secrets_postgres_may_exist", level: "warning" },
      ],
    });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("In orde");
    expect(items[0]).toHaveTextContent("PostgreSQL 18.4 draait in deze container.");
    expect(items[1]).toHaveTextContent("andere versie van de sorteerregels");
    expect(items[2]).toHaveTextContent("secrets-postgres");
  });

  it("shows the address Brievie sees", async () => {
    asServerAdmin(ownTunnel);
    renderApp("/server/van-buiten");
    const seen = await screen.findByRole("region", { name: "Zo ziet Brievie jouw verbinding" });
    expect(within(seen).getByText("192.168.1.30")).toBeInTheDocument();
    expect(within(seen).getByText("172.18.0.1")).toBeInTheDocument();
    expect(within(seen).getByText("Thuisnetwerk of VPN")).toBeInTheDocument();
  });

  it("links to the website docs", async () => {
    asServerAdmin(ownTunnel);
    renderApp("/server/van-buiten");
    const link = await screen.findByRole("link", { name: "Uitleg en voorbeelden op de website" });
    expect(link).toHaveAttribute("href", "https://brievie.com/nl/install/#publieke-toegang");
  });

  it("links to the English install page in English", async () => {
    asServerAdmin(ownTunnel);
    server.use(http.get(`*${API}/me`, () => HttpResponse.json({ ...serverAdmin, language: "en" })));
    renderApp("/server/van-buiten");
    const link = await screen.findByRole("link", {
      name: "Explanation and examples on the website",
    });
    expect(link).toHaveAttribute("href", "https://brievie.com/en/install/#public-access");
  });

  it("has no input fields and shows no token", async () => {
    asServerAdmin(ownTunnel);
    renderApp("/server/van-buiten");
    await screen.findByRole("list", { name: "Controles" });
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryAllByRole("switch")).toHaveLength(0);
    expect(screen.queryByText(/token/i)).not.toBeInTheDocument();
  });

  it("renders the red line for public web without a second factor", async () => {
    asServerAdmin({
      ...ownTunnel,
      public_web: true,
      second_factor_available: false,
      checks: [{ code: "public_web_without_second_factor", level: "problem" }],
    });
    renderApp("/server/van-buiten");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "Inloggen op de webinterface kan van buiten zonder tweede stap.",
    );
    expect(screen.getByText("Probleem")).toBeInTheDocument();
  });

  it("says the second step is required outside, without a red line", async () => {
    asServerAdmin({
      ...ownTunnel,
      public_web: true,
      checks: [
        { code: "public_web_second_factor_required", level: "ok" },
        { code: "public_web_admin_without_second_factor", level: "warning" },
      ],
    });
    renderApp("/server/van-buiten");
    const list = await screen.findByRole("list", { name: "Controles" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("In orde");
    expect(items[0]).toHaveTextContent("vraagt altijd om tweestapsverificatie");
    expect(items[1]).toHaveTextContent("Let op");
    expect(items[1]).toHaveTextContent("Niet elke serverbeheerder heeft tweestapsverificatie aan.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("is hidden from members who are not server admins", async () => {
    server.use(...loggedInHandlers());
    const u = userEvent.setup();
    renderApp("/koppel-app");
    await u.click(await screen.findByRole("button", { name: /^Account/ }));
    const menu = await screen.findByRole("dialog", { name: "Account" });
    expect(
      within(menu).queryByRole("link", { name: "Van buiten bereikbaar" }),
    ).not.toBeInTheDocument();
  });

  it("is in a server admin's menu", async () => {
    asServerAdmin(ownTunnel);
    const u = userEvent.setup();
    renderApp("/koppel-app");
    await u.click(await screen.findByRole("button", { name: /^Account/ }));
    const menu = await screen.findByRole("dialog", { name: "Account" });
    expect(within(menu).getByRole("link", { name: "Van buiten bereikbaar" })).toBeInTheDocument();
  });
});

describe("what the server saw on the way in", () => {
  it("names the local address that asked for the public name", async () => {
    asServerAdmin({
      ...ownTunnel,
      trusted_proxies: [],
      untrusted_public_name_peer: "192.168.1.5",
      checks: [{ code: "public_name_from_untrusted_source", level: "problem" }],
    });
    renderApp("/server/van-buiten");
    const proxy = await screen.findByRole("region", { name: /Eigen tunnel of reverse proxy/ });
    expect(within(proxy).getByText("192.168.1.5")).toBeInTheDocument();
    expect(proxy).toHaveTextContent("alleen in BRIEVIE_TRUSTED_PROXIES als dit je eigen proxy is");
    const list = screen.getByRole("list", { name: "Controles" });
    expect(list).toHaveTextContent("Er kwamen verzoeken voor de publieke naam binnen");
  });
});
