import { useQuery } from "@tanstack/react-query";
import { aiExclusionsQuery } from "../api/queries";

/**
 * What stands on "Nooit naar AI", for somebody who may know it (`allowed`: an administrator).
 * Anybody else gets nothing, also when the browser still holds the list of an administrator who
 * used it before. After a read that failed the list is unknown (`isUnread`), whatever was known
 * before: a letter that seems to stay home may be on its way.
 */
export function useExclusionList(workspaceId: string, allowed: boolean) {
  const { data, isError, isPending } = useQuery({
    ...aiExclusionsQuery(workspaceId),
    enabled: allowed,
  });
  return {
    list: allowed && !isError ? data : undefined,
    isUnread: allowed && isError,
    isPending: allowed && isPending,
  };
}
