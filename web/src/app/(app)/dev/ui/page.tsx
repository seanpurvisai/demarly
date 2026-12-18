// Kitchen sink: every primitive in every state. Not in the nav. Copy usage from kitchen-sink.tsx.
import type { Metadata } from "next";

import { KitchenSink } from "./kitchen-sink";

export const metadata: Metadata = { title: "UI kit", robots: { index: false } };

export default function DevUiPage() {
  return <KitchenSink />;
}
