import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { meQuery } from "../api/queries";
import { MessageBar } from "./ui";

/** Shown to every member where the server cannot read letters at all (owner decision E1):
 * the letters are kept, and the reason comes from the server in the member's language. */
export function ReadingNotice() {
  const me = useQuery(meQuery);
  if (me.data?.reading_available !== false) return null;
  return (
    <MessageBar intent="info" role="status">
      <strong>{t`Brieven lezen is op deze server niet beschikbaar.`}</strong>{" "}
      {me.data.reading_unavailable_reason}
    </MessageBar>
  );
}
