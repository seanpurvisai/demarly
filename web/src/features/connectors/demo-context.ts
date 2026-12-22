"use client";
import { createContext, useContext, type ReactNode } from "react";

/** Set only inside <ConnectorsDemoProvider>. Signed-in pages always read null. */
export interface ConnectorsDemo {
  /** A bundled app mark, or null for the monogram. Demo pages never load provider logos. */
  mark: (toolkit: string) => ReactNode;
  /** Tell the visitor that the action is off. Every write calls this instead of the API. */
  blocked: () => void;
}

export const ConnectorsDemoContext = createContext<ConnectorsDemo | null>(null);

export function useConnectorsDemo(): ConnectorsDemo | null {
  return useContext(ConnectorsDemoContext);
}
