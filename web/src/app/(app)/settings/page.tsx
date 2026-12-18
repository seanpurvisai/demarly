import type { Metadata } from "next";

import { SettingsView } from "@/features/settings/settings-view";
import { SURFACES } from "@/lib/brand";

export const metadata: Metadata = { title: SURFACES.settings };

export default function SettingsPage() {
  return <SettingsView />;
}
