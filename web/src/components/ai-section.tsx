import { type ReactNode, useState } from "react";

/**
 * One block of the page "AI en privacy": its name and one line that says how it stands, and
 * the choices when it is opened. A native `<details>`, so it works by keyboard and is found by
 * the browser's own search. `defaultOpen` counts for the first time only: a save never closes
 * a block someone is working in.
 */
export function AiSection({
  title,
  summary,
  defaultOpen = false,
  children,
}: {
  title: string;
  summary: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <details
      className="panel ai-section"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="ai-section-summary">
        <h2>{title}</h2>
        <span className="ai-section-now">{summary}</span>
      </summary>
      <div className="ai-section-body">{children}</div>
    </details>
  );
}
