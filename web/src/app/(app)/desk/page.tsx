import type { Metadata } from "next";
import { Suspense } from "react";

import { DeskView } from "@/features/desk";
import { SURFACES } from "@/lib/brand";

export const metadata: Metadata = { title: SURFACES.desk };

export default function DeskPage() {
  return (
    <Suspense fallback={null}>
      <DeskView />
    </Suspense>
  );
}
