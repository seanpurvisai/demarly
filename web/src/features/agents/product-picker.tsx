import { useId } from "react";
import { Check } from "lucide-react";

import { AgentLogo } from "./agent-logo";
import { products, selectableProducts, type AgentProduct } from "./products";

export function ProductPicker({ value, onChange }: { value: string; onChange: (p: AgentProduct) => void }) {
  const group = useId();
  return (
    <fieldset>
      <legend className="mb-2 text-small font-semibold">Agent product</legend>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(6.4rem,1fr))] gap-2">
        {selectableProducts.map((p) => (
          <label key={p} className="relative flex cursor-pointer flex-col items-center gap-2 rounded-[9px] border border-rule bg-surface px-2 py-3 text-center hover:bg-hover has-checked:border-accent has-checked:bg-selected has-focus-visible:outline-2 has-focus-visible:outline-accent">
            <input className="sr-only" type="radio" name={group} value={p} checked={value === p} onChange={() => onChange(p)} aria-label={products[p].label} />
            <AgentLogo product={p} size={30} />
            <span className="text-caption font-medium">{products[p].label}</span>
            {value === p && <Check className="absolute right-1.5 top-1.5 size-3 text-accent" aria-hidden="true" />}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
