import type { Dispatch, ReactNode } from "react";

import type { WizardAction, WizardState } from "./reducer";

export type StepProps = { state: WizardState; dispatch: Dispatch<WizardAction> };

export function StepFooter({ children }: { children: ReactNode }) {
  return <div className="mt-8 flex flex-wrap items-center gap-3 border-t border-rule pt-5">{children}</div>;
}
