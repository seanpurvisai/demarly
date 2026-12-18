"use client";
// File drop target: a dashed, rounded well with an icon tile that turns lime on drag-over.
// Keyboard and click open the file picker.
//
//   <DropZone accept=".md,.txt,.pdf" multiple onFiles={(files) => startUploads(files)} />
import { Upload } from "lucide-react";
import { useId, useRef, useState, type ReactNode } from "react";

import { cn } from "@/lib/utils";

export function DropZone({
  onFiles,
  accept,
  multiple = true,
  disabled = false,
  title = "Drop files here or choose files",
  hint,
  children,
  className,
}: {
  onFiles: (files: File[]) => void;
  /** Same format as <input accept>. Files that do not match are still passed; validate in onFiles. */
  accept?: string;
  multiple?: boolean;
  disabled?: boolean;
  title?: ReactNode;
  hint?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const depth = useRef(0);
  const [over, setOver] = useState(false);
  const hintId = useId();

  const take = (list: FileList | null) => {
    if (!list || disabled) return;
    const files = Array.from(list);
    if (files.length) onFiles(multiple ? files : files.slice(0, 1));
  };

  return (
    <div
      data-slot="drop-zone"
      data-drag-over={over || undefined}
      role="button"
      tabIndex={disabled ? -1 : 0}
      aria-disabled={disabled || undefined}
      aria-describedby={hint ? hintId : undefined}
      className={cn(
        "group flex min-h-36 w-full cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed border-control bg-surface/50 px-6 py-8 text-center",
        "transition-[background-color,border-color] duration-[var(--duration-base)] hover:border-muted-foreground hover:bg-hover",
        over && "border-solid border-primary bg-selected hover:border-primary hover:bg-selected",
        disabled && "cursor-not-allowed opacity-60 hover:border-control hover:bg-surface/50",
        className,
      )}
      onClick={() => !disabled && input.current?.click()}
      onKeyDown={(e) => {
        if (disabled) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          input.current?.click();
        }
      }}
      onDragEnter={(e) => {
        e.preventDefault();
        if (disabled) return;
        depth.current += 1;
        setOver(true);
      }}
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) e.dataTransfer.dropEffect = "copy";
      }}
      onDragLeave={(e) => {
        e.preventDefault();
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setOver(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        depth.current = 0;
        setOver(false);
        take(e.dataTransfer.files);
      }}
    >
      <span
        aria-hidden="true"
        className={cn(
          "mb-1.5 flex size-9 items-center justify-center rounded-md border border-rule-strong bg-raised shadow-sm transition-transform duration-[var(--duration-base)]",
          over ? "-translate-y-0.5 border-primary text-accent" : "text-muted-foreground group-hover:-translate-y-0.5",
        )}
      >
        <Upload className="size-4" />
      </span>
      <p className={cn("text-small font-medium", over ? "text-accent" : "text-foreground")}>{title}</p>
      {hint ? (
        <p id={hintId} className="text-caption text-subtle-foreground">
          {hint}
        </p>
      ) : null}
      {children}
      <input
        ref={input}
        type="file"
        className="sr-only"
        tabIndex={-1}
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(e) => {
          take(e.target.files);
          e.target.value = "";
        }}
        onClick={(e) => e.stopPropagation()}
      />
    </div>
  );
}
