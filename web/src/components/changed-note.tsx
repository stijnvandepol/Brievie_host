import { type ReactNode, useEffect, useRef } from "react";
import { MessageBar } from "./ui";

/**
 * Says in an open question that what it asks has changed. The dialog can be scrolled down to
 * its button by then, so it goes back to the top and the focus goes to this message. Give it a
 * `key` that changes with the question, so a second change does the same.
 */
export function ChangedNote({ children }: { children: ReactNode }) {
  const place = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // The modal scrolls, and it stays when the question in it is another one.
    const scroller = place.current?.closest(".modal");
    if (scroller) scroller.scrollTop = 0;
    place.current?.focus({ preventScroll: true });
  }, []);
  return (
    <div ref={place} tabIndex={-1} role="alert">
      <MessageBar intent="warning">{children}</MessageBar>
    </div>
  );
}
