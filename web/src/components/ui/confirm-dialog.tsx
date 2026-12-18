"use client";
// Confirmation for irreversible or outward-facing actions (revoke a token, cancel a handoff,
// delete a page). Built on the Base UI alert dialog so focus starts on Cancel.
//
//   <ConfirmDialog
//     open={open} onOpenChange={setOpen}
//     title="Revoke this token?"
//     description="Agents using it lose access at once. This cannot be undone."
//     confirmLabel="Revoke token" destructive
//     onConfirm={async () => { await api.del(`/links/${id}/tokens/${t}`); }}
//   />
//
// If onConfirm throws, the dialog stays open and shows the error message.
import { AlertDialog } from "@base-ui/react/alert-dialog";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { backdropClass, dialogPopupClass } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/notice";
import { cn } from "@/lib/utils";

export type ConfirmDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  /** Red confirm button for destructive work. */
  destructive?: boolean;
  onConfirm: () => void | Promise<void>;
};

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  destructive = false,
  onConfirm,
}: ConfirmDialogProps) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const confirm = async () => {
    setPending(true);
    setError(null);
    try {
      await onConfirm();
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not work. Try again.");
    } finally {
      setPending(false);
    }
  };

  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (pending) return;
        if (!next) setError(null);
        onOpenChange(next);
      }}
    >
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className={backdropClass} />
        <AlertDialog.Popup className={cn(dialogPopupClass, "max-w-md")}>
          <div className="flex flex-col gap-2">
            <AlertDialog.Title className="font-display text-section">{title}</AlertDialog.Title>
            {description ? (
              <AlertDialog.Description className="text-small text-muted-foreground">{description}</AlertDialog.Description>
            ) : null}
          </div>
          {children}
          {error ? <Notice tone="danger" title={error} /> : null}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <AlertDialog.Close render={<Button variant="secondary" />} disabled={pending}>
              {cancelLabel}
            </AlertDialog.Close>
            <Button variant={destructive ? "danger" : "primary"} pending={pending} onClick={confirm}>
              {confirmLabel}
            </Button>
          </div>
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
