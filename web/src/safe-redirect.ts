/**
 * Where to go after signing in. Only a path inside this app is followed: one "/" first,
 * then no second "/" or "\" (browsers read both as the start of a host), no control
 * characters (a tab or newline is dropped by the browser, so "/\t/host" becomes "//host")
 * and no scheme. Anything else, or nothing, is the start page.
 */
export function safeRedirect(value: unknown): string {
  if (typeof value !== "string" || !value.startsWith("/")) return "/";
  if (value.startsWith("//") || value.includes("\\")) return "/";
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (code <= 0x1f || code === 0x7f) return "/";
  }
  try {
    // Resolved against a fake origin: the result must stay on it.
    if (new URL(value, "http://app.invalid").origin !== "http://app.invalid") return "/";
  } catch {
    return "/";
  }
  return value;
}
