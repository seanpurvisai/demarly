import type { Metadata } from "next";
import { Suspense, type ReactNode } from "react";

import { DemoWorkspace } from "@/features/sample/workspace";

export const metadata: Metadata = { title: "Interactive demo", robots: { index: false, follow: false } };

export default function DemoLayout({ children }: { children: ReactNode }) {
  return <DemoWorkspace><Suspense>{children}</Suspense></DemoWorkspace>;
}
