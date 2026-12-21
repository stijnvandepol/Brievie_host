/**
 * A notice of the server (the external AI notice, what each privacy preset sends) as
 * readable text. The server writes plain lines, the same the terminal command prints:
 * a line that starts with "- " is a bullet, consecutive bullets form one list, a short line
 * that ends in ":" right before a list is its heading, and every other line is a paragraph.
 * Nothing is added or left out: the words are the server's own.
 */

type Item = { key: number; term: string; text: string };

export type NoticeBlock =
  | { kind: "heading"; key: number; text: string }
  | { kind: "paragraph"; key: number; text: string }
  | { kind: "list"; key: number; items: Item[] };

/** A heading is a short line; a longer line that ends in ":" is a sentence that leads in. */
const HEADING_MAX = 40;
/** "Gemaskeerd (standaard): de tekst ..." shows its term in bold; a longer start is no term. */
const TERM_MAX = 30;

function item(key: number, line: string): Item {
  const colon = line.indexOf(": ");
  const term = colon > 0 && colon <= TERM_MAX ? line.slice(0, colon) : "";
  if (term === "" || term.includes(".")) return { key, term: "", text: line };
  return { key, term, text: line.slice(colon + 2) };
}

/** The server's text as headings, paragraphs and lists. */
export function noticeBlocks(text: string): NoticeBlock[] {
  const lines = text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "");
  const blocks: NoticeBlock[] = [];
  let key = 0;
  lines.forEach((line, index) => {
    key += 1;
    if (line.startsWith("- ")) {
      const last = blocks.at(-1);
      const entry = item(key, line.slice(2));
      if (last?.kind === "list") last.items.push(entry);
      else blocks.push({ kind: "list", key, items: [entry] });
      return;
    }
    const next = lines[index + 1] ?? "";
    if (line.endsWith(":") && line.length <= HEADING_MAX && next.startsWith("- ")) {
      blocks.push({ kind: "heading", key, text: line.slice(0, -1) });
      return;
    }
    blocks.push({ kind: "paragraph", key, text: line });
  });
  return blocks;
}

/** The notice; `level` is the level of its headings under the heading of where it stands. */
export function NoticeText({ text, level }: { text: string; level: 3 | 4 }) {
  const Heading = level === 3 ? "h3" : "h4";
  return (
    <div className="notice-text">
      {noticeBlocks(text).map((block) => {
        if (block.kind === "heading") {
          return (
            <Heading key={block.key} className="notice-heading">
              {block.text}
            </Heading>
          );
        }
        if (block.kind === "list") {
          return (
            <ul key={block.key} className="notice-list">
              {block.items.map((entry) => (
                <li key={entry.key}>
                  {entry.term ? (
                    <>
                      <strong>{entry.term}</strong>: {entry.text}
                    </>
                  ) : (
                    entry.text
                  )}
                </li>
              ))}
            </ul>
          );
        }
        return (
          <p key={block.key} className="notice-paragraph">
            {block.text}
          </p>
        );
      })}
    </div>
  );
}
