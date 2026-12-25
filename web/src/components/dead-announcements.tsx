import { useEffect } from "react";

/**
 * Takes away what React Aria still reads out for a button that is gone. A button that saves is
 * announced by an element that points at the button, and that element stays for 7 seconds: when
 * the button closes with its dialog, it points at nothing (axe `role-img-alt`).
 */
function dropDeadAnnouncements() {
  const spoken = document.querySelectorAll("[data-live-announcer] [aria-labelledby]");
  for (const node of spoken) {
    const ids = (node.getAttribute("aria-labelledby") ?? "").split(/\s+/);
    if (!ids.some((id) => document.getElementById(id))) node.remove();
  }
}

/** In a dialog: drops them when it opens, and its own once it is gone. */
export function NoDeadAnnouncements() {
  useEffect(() => {
    dropDeadAnnouncements();
    return dropDeadAnnouncements;
  }, []);
  return null;
}
