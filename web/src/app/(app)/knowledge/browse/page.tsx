import type { Metadata } from "next";
import { BrowsePages } from "@/features/knowledge/browse-pages";
export const metadata: Metadata = { title: "Browse pages" };
export default function Browse() {
  return <BrowsePages />;
}
