import { plural, t } from "@lingui/core/macro";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { meQuery } from "../api/queries";
import { clearUnsent, unsentOf } from "../upload-queues";
import { MessageBar } from "./ui";

/**
 * The session ended while files were still waiting to be uploaded: says it once, on the page
 * the same person lands on after signing in again.
 */
export function UnsentUploads() {
  const queryClient = useQueryClient();
  const [count] = useState(() => unsentOf(queryClient.getQueryData(meQuery.queryKey)?.id));
  useEffect(() => {
    if (count > 0) clearUnsent();
  }, [count]);
  if (count === 0) return null;
  return (
    <MessageBar intent="warning" role="alert">
      <p>
        {plural(count, {
          one: "Het uploaden stopte omdat je niet meer was ingelogd. # bestand is niet geüpload. Kies het opnieuw.",
          other:
            "Het uploaden stopte omdat je niet meer was ingelogd. # bestanden zijn niet geüpload. Kies ze opnieuw.",
        })}{" "}
        {t`Controleer ook of je andere bestanden zijn aangekomen.`}
      </p>
    </MessageBar>
  );
}
