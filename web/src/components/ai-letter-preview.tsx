import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button, Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { aiStatusQuery } from "../api/queries";
import { OutgoingView } from "./ai-outgoing";
import { Icon } from "./icons";
import { ErrorAlert } from "./page";
import { Loading } from "./ui";

/**
 * The request of one letter, asked when the dialog opens and gone when it closes
 * (`gcTime: 0`): the server computes it now and stores nothing (`Cache-Control: no-store`).
 */
function LetterRequest({
  workspaceId,
  documentId,
  isPrivate,
}: {
  workspaceId: string;
  documentId: string;
  isPrivate: boolean;
}) {
  const preview = useQuery({
    // Its own key, outside the workspace's: a change elsewhere on the page must not ask the
    // server again (the preview is throttled). Each opening asks anew (`gcTime: 0`).
    queryKey: ["ai-request-preview", workspaceId, documentId],
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/documents/{document_id}/ai-preview",
        { params: { path: { workspace_id: workspaceId, document_id: documentId } } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    gcTime: 0,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
    refetchOnWindowFocus: false,
  });
  if (preview.error) return <ErrorAlert error={preview.error} />;
  if (!preview.data) return <Loading />;
  return (
    <>
      {/* During a pause nothing would go: the answer itself says so. */}
      {preview.data.kept === "paused" ? null : (
        <p className="muted">
          {t`Zo zou Brievie deze brief nu naar de AI sturen, met de privacy-instelling van deze werkruimte. Brievie bewaart dit niet.`}
        </p>
      )}
      <OutgoingView preview={preview.data} level={3} isPrivate={isPrivate} />
    </>
  );
}

/**
 * "Wat ziet de AI?" on a letter: what the workspace's AI would get for it now, under the
 * privacy setting in force. For everyone who may read the letter, while AI is on; not for
 * an own document (no AI reads those), which the caller leaves out.
 */
export function AiLetterPreview({
  workspaceId,
  documentId,
  isPrivate,
}: {
  workspaceId: string;
  documentId: string;
  /** Whether the letter is private now (`visibility` "restricted"). */
  isPrivate: boolean;
}) {
  const status = useQuery(aiStatusQuery(workspaceId));
  const [open, setOpen] = useState(false);
  if (!status.data || status.data.mode === "off") return null;
  return (
    <div className="panel-actions">
      <Button className="button secondary" onPress={() => setOpen(true)}>
        <Icon name="eye" />
        {t`Wat ziet de AI?`}
      </Button>
      <ModalOverlay isOpen={open} onOpenChange={setOpen} isDismissable className="overlay">
        <Modal className="modal modal-wide">
          <Dialog className="dialog">
            <Heading slot="title" level={2} className="dialog-title">
              {t`Wat ziet de AI?`}
            </Heading>
            {open ? (
              <LetterRequest
                workspaceId={workspaceId}
                documentId={documentId}
                isPrivate={isPrivate}
              />
            ) : null}
            <div className="dialog-actions">
              <Button className="button" onPress={() => setOpen(false)}>
                {t`Sluiten`}
              </Button>
            </div>
          </Dialog>
        </Modal>
      </ModalOverlay>
    </div>
  );
}
