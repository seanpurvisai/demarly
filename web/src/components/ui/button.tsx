// Adapted from shadcn/ui "base-nova" (MIT, https://github.com/shadcn-ui/ui) via the Demarly v1
// frontend. Proportions, states and the pressed micro-motion follow affectUI's clean button
// (MIT, https://github.com/flohoeller/affectui).
import { Button as ButtonPrimitive } from "@base-ui/react/button";
import { cva, type VariantProps } from "class-variance-authority";

import { WorkingDots } from "@/components/ui/working";
import { cn } from "@/lib/utils";

/**
 * Variants:
 * - primary       high contrast. ONE per view: the next useful action.
 * - secondary     raised surface with a quiet edge. The default for everything else.
 * - ghost         no fill until hover; toolbars, row actions, icon buttons.
 * - danger        solid red; only inside a confirm step (ConfirmDialog) for destructive work.
 * - danger-ghost  red text on a soft red wash on hover; a destructive row action that opens a confirm.
 * - link          lime underlined text.
 * Sizes: sm 28px, md 32px (default), lg 40px, icon 32px, icon-sm 28px. Touch screens get 44px.
 */
export const buttonVariants = cva(
  [
    "press inline-flex shrink-0 items-center justify-center gap-1.5 rounded-sm border font-sans font-medium whitespace-nowrap select-none",
    "[&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
    "disabled:cursor-not-allowed disabled:opacity-50 data-disabled:cursor-not-allowed data-disabled:opacity-50",
    "aria-busy:cursor-progress aria-busy:disabled:opacity-85",
  ],
  {
    variants: {
      variant: {
        primary: [
          "border-transparent bg-primary text-primary-foreground shadow-[var(--elev-xs)]",
          "hover:bg-primary-hover active:bg-primary-pressed aria-expanded:bg-primary-hover",
          "disabled:hover:bg-primary data-disabled:hover:bg-primary",
        ],
        secondary: [
          "border-rule-strong bg-surface text-foreground shadow-[var(--elev-xs)]",
          "hover:bg-raised active:bg-raised aria-expanded:bg-raised [&_svg]:text-muted-foreground hover:[&_svg]:text-foreground",
          "disabled:hover:bg-surface data-disabled:hover:bg-surface",
        ],
        ghost: [
          "border-transparent bg-transparent text-muted-foreground",
          "hover:bg-hover hover:text-foreground active:bg-hover aria-expanded:bg-hover aria-expanded:text-foreground",
          "disabled:hover:bg-transparent data-disabled:hover:bg-transparent",
        ],
        danger: [
          "border-transparent bg-danger text-danger-foreground shadow-xs",
          "hover:bg-danger-hover active:bg-danger-pressed",
          "disabled:hover:bg-danger data-disabled:hover:bg-danger",
        ],
        "danger-ghost": [
          "border-transparent bg-transparent text-danger hover:bg-danger-soft active:bg-danger-soft",
          "disabled:hover:bg-transparent data-disabled:hover:bg-transparent",
        ],
        link: [
          "h-auto border-transparent bg-transparent px-0 text-accent underline decoration-accent/50 underline-offset-4",
          "hover:decoration-accent active:scale-100",
        ],
      },
      size: {
        sm: "h-7 px-2.5 text-small pointer-coarse:min-h-11",
        md: "h-8 px-3 text-small pointer-coarse:min-h-11",
        lg: "h-10 px-4 text-small",
        icon: "size-8 p-0 pointer-coarse:size-11",
        "icon-sm": "size-7 p-0 pointer-coarse:size-11 [&_svg:not([class*='size-'])]:size-3.5",
      },
    },
    compoundVariants: [{ variant: "link", className: "h-auto px-0" }],
    defaultVariants: { variant: "secondary", size: "md" },
  },
);

export type ButtonProps = ButtonPrimitive.Props &
  VariantProps<typeof buttonVariants> & {
    /** Shows the working dots, disables the button and sets aria-busy. Keep the label visible. */
    pending?: boolean;
  };

export function Button({ className, variant, size, pending = false, disabled, children, ...props }: ButtonProps) {
  return (
    <ButtonPrimitive
      data-slot="button"
      data-variant={variant ?? "secondary"}
      className={cn(buttonVariants({ variant, size }), className)}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      {...props}
    >
      {pending ? <WorkingDots /> : null}
      {children}
    </ButtonPrimitive>
  );
}
