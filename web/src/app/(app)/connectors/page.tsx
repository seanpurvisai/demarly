import type { Metadata } from "next";
import { Suspense } from "react";

import { Page } from "@/components/ui/page";
import { SkeletonRows } from "@/components/ui/skeleton";
import { SURFACES } from "@/lib/brand";
import { ConnectorsView } from "@/features/connectors/connectors-view";

export const metadata: Metadata = { title: SURFACES.connectors };

export default function ConnectorsPage() {
  return (
    <Suspense
      fallback={
        <Page>
          <SkeletonRows rows={4} />
        </Page>
      }
    >
      <ConnectorsView />
    </Suspense>
  );
}
