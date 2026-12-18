// Adapted from shadcn/ui (MIT, https://github.com/shadcn-ui/ui) via the Demarly v1 frontend.
import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// Teach tailwind-merge about our custom text sizes so `text-small` and `text-foreground`
// are not treated as the same group (both start with `text-`).
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [{ text: ["caption", "small", "body", "section", "title", "display"] }],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
