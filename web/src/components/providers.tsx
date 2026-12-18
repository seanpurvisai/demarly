"use client";

import type { ReactNode } from "react";

import { ToastProvider } from "@/components/ui/toast";
import { TooltipProvider } from "@/components/ui/tooltip";
import { SWRProvider } from "@/lib/swr";

/** App-wide client providers, mounted once in the root layout. */
export function Providers({ children }: { children: ReactNode }) {
  return (
    <SWRProvider>
      <TooltipProvider>
        <ToastProvider>{children}</ToastProvider>
      </TooltipProvider>
    </SWRProvider>
  );
}
