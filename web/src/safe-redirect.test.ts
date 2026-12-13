import { describe, expect, it } from "vitest";
import { safeRedirect } from "./safe-redirect";

describe("safeRedirect", () => {
  it.each([
    "/account/wachtwoord",
    "/w/0b6f9a2e/documenten?status=open",
    "/",
  ])("keeps the path %s", (path) => {
    expect(safeRedirect(path)).toBe(path);
  });

  it.each([
    "//evil.com",
    "//evil.com/pad",
    "https://evil.com",
    "http://evil.com/x",
    "javascript:alert(1)",
    "/\\evil",
    "/\\\\evil.com",
    "\\evil.com",
    "/\t/evil.com",
    "/\n/evil.com",
    "evil.com",
    "",
    undefined,
    null,
    42,
  ])("falls back to the start page for %j", (value) => {
    expect(safeRedirect(value)).toBe("/");
  });
});
