import type { Metadata } from "next";
import { Suspense } from "react";

import { ConnectWizard } from "@/features/agents/wizard/connect-wizard";

export const metadata: Metadata = { title: "Connect an agent" };

export default function NewAgentPage() {
  return (
    <Suspense>
      <ConnectWizard />
    </Suspense>
  );
}
