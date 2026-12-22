"use client";
// Lets a file be dropped anywhere on the knowledge screens. A quiet ruled banner appears while a
// file is dragged over the window. The DropZone handles its own drops (it cancels the event first).
import { Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { useUploads } from "./uploads";

function hasFiles(e: DragEvent): boolean {
  return Array.from(e.dataTransfer?.types ?? []).includes("Files");
}

export function PageDropTarget({ showUploads }: { showUploads: () => void }) {
  const { add } = useUploads();
  const [active, setActive] = useState(false);
  const depth = useRef(0);
  const latest = useRef({ add, showUploads });
  useEffect(() => {
    latest.current = { add, showUploads };
  }, [add, showUploads]);

  useEffect(() => {
    const enter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth.current += 1;
      setActive(true);
    };
    const over = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault(); // allow the drop, and stop the browser opening the file
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    };
    const leave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (depth.current === 0) setActive(false);
    };
    const drop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth.current = 0;
      setActive(false);
      if (e.defaultPrevented) return; // a DropZone already took it
      e.preventDefault();
      const files = Array.from(e.dataTransfer?.files ?? []);
      if (files.length) {
        // The explorer owns progress, errors and retry, even for drops outside it.
        latest.current.showUploads();
        latest.current.add(files);
      }
    };
    window.addEventListener("dragenter", enter);
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", enter);
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  }, []);

  if (!active) return null;
  return (
    <div
      role="status"
      className="pointer-events-none fixed inset-x-4 bottom-6 z-40 mx-auto flex max-w-md items-center gap-3 rounded-sm border-2 border-primary bg-surface px-4 py-3 text-small font-semibold text-foreground md:bottom-8"
    >
      <Upload className="size-4 shrink-0 text-accent" aria-hidden="true" />
      Drop to add as sources
    </div>
  );
}
