import Image from "next/image";

import { BRAND_ASSETS, PRODUCT_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";

// Paths copied from pattern-room/identity/mark-small.svg and mark.svg (single path each).
// Drawn with currentColor (text-accent by default) so the theme picks lime ink (light) or lime
// thread (dark).
const MARK_SMALL =
  "M10 6H24V31H10ZM31 12H51C77 12 94 28 94 50S77 88 51 88H32V74H51C68 74 80 64 80 50S68 26 51 26H31ZM4 38H49C62 38 68 42 68 50S62 62 49 62H31V49H4ZM10 56H24V94H10Z";
const MARK_FULL =
  "M28 23V12H51C76 12 94 28 94 50C94 72 76 88 51 88H49V77H51C69 77 82 66 82 50C82 34 69 23 51 23ZM49 44V33H51C64 33 73 39 73 50C73 61 64 67 51 67H28V56H51C58 56 62 54 62 50C62 46 58 44 51 44ZM4 33H30V44H4ZM30 88H4V77H30ZM45 27V52H34V27ZM24 48V73H13V48ZM13 5H24V29H13ZM45 71V95H34V71Z";

/**
 * The woven D. Sizes 16-24px use the kit's small optical cut; 25px and up the full cut.
 * Keep a clear space of a quarter of its width around it.
 */
export function BrandMark({ size = 24, className, title }: { size?: number; className?: string; title?: string }) {
  const d = size <= 24 ? MARK_SMALL : MARK_FULL;
  return (
    <svg
      viewBox="0 0 100 100"
      width={size}
      height={size}
      className={cn("shrink-0 text-accent", className)}
      role={title ? "img" : undefined}
      aria-hidden={title ? undefined : true}
      aria-label={title}
    >
      {title ? <title>{title}</title> : null}
      <path d={d} fill="currentColor" />
    </svg>
  );
}

/**
 * Horizontal Demarly lockup (the kit's masters, unmodified): the standard one (lime-ink D, ink
 * lettering) in light, the reverse one (flax) in dark. 24px high is the app's default; 28px is the
 * kit's screen minimum for marketing use. The swap follows the nearest [data-theme], so it is
 * right inside themed previews too.
 */
export function BrandLockup({ height = 28, className }: { height?: number; className?: string }) {
  const width = Math.round((741.363 / 142.753) * height);
  return (
    <span className={cn("inline-flex shrink-0", className)} style={{ height }}>
      <span className="light-only">
        <Image src={BRAND_ASSETS.lockup} alt={PRODUCT_NAME} width={width} height={height} priority />
      </span>
      <span className="dark-only">
        <Image src={BRAND_ASSETS.lockupReverse} alt={PRODUCT_NAME} width={width} height={height} priority />
      </span>
    </span>
  );
}
