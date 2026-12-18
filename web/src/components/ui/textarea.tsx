"use client";

import { useCallback, useLayoutEffect, useRef, type ComponentProps, type Ref } from "react";

import { controlClass } from "@/components/ui/input";
import { cn } from "@/lib/utils";

type TextareaProps = ComponentProps<"textarea"> & {
  /** Grow with the content (default true). */
  autoGrow?: boolean;
  /** Stop growing after this many rows and scroll instead. */
  maxRows?: number;
};

/** Textarea that grows with its content. Works controlled or uncontrolled. */
export function Textarea({
  className,
  autoGrow = true,
  maxRows = 12,
  rows = 3,
  onInput,
  ref,
  ...props
}: TextareaProps) {
  const inner = useRef<HTMLTextAreaElement | null>(null);

  const resize = useCallback(() => {
    const el = inner.current;
    if (!el || !autoGrow) return;
    const style = window.getComputedStyle(el);
    const line = parseFloat(style.lineHeight) || 20;
    const pad = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
    const border = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
    const max = line * maxRows + pad + border;
    el.style.height = "auto";
    const next = Math.min(el.scrollHeight + border, max);
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight + border > max ? "auto" : "hidden";
  }, [autoGrow, maxRows]);

  useLayoutEffect(() => {
    resize();
  }, [resize, props.value]);

  const setRef = (el: HTMLTextAreaElement | null) => {
    inner.current = el;
    if (typeof ref === "function") ref(el);
    else if (ref) (ref as { current: HTMLTextAreaElement | null }).current = el;
  };

  return (
    <textarea
      data-slot="textarea"
      ref={setRef as Ref<HTMLTextAreaElement>}
      rows={rows}
      className={cn(controlClass, "block resize-none px-2.5 py-1.5 leading-5",!autoGrow && "resize-y", className)}
      onInput={(e) => {
        resize();
        onInput?.(e);
      }}
      {...props}
    />
  );
}
