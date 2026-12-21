"use client";

import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { BrandMark } from "@/components/shell/brand";
import { ThemeSwitch } from "@/components/theme/theme-switch";
import { Tooltip } from "@/components/ui/tooltip";
import { SignOut } from "@/features/auth/sign-out";
import { PRODUCT_NAME } from "@/lib/brand";
import { isNavActive, NAV_FOOTER, NAV_MAIN, type NavItem } from "@/lib/nav";
import { cn } from "@/lib/utils";

export const RAIL_WIDTH = 232;
export const RAIL_WIDTH_COLLAPSED = 60;

function RailLink({
  item,
  active,
  collapsed,
  onNavigate,
}: {
  item: NavItem;
  active: boolean;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const Icon = item.icon;
  const link = (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      aria-label={collapsed ? item.label : undefined}
      onClick={onNavigate}
      className={cn(
        "group relative flex h-10 items-center gap-3 rounded-md text-sm font-medium pointer-coarse:h-11",
        "transition-colors duration-[var(--duration-fast)] focus-visible:outline-offset-[-2px]",
        collapsed ? "mx-auto w-9 justify-center px-0" : "px-2.5",
        active
          ? "bg-surface text-foreground shadow-[inset_0_0_0_1px_var(--rule),var(--elev-sm)]"
          : "text-muted-foreground hover:bg-hover hover:text-foreground",
      )}
    >
      {active && !collapsed ? (
        <span aria-hidden="true" className="absolute top-3 bottom-3 -left-3 w-[3px] rounded-full bg-accent" />
      ) : null}
      <Icon
        className={cn("size-[18px] shrink-0", active ? "text-accent" : "text-subtle-foreground group-hover:text-foreground")}
        aria-hidden="true"
      />
      {collapsed ? null : <span className="truncate">{item.label}</span>}
    </Link>
  );
  return (
    <li>
      {collapsed ? (
        <Tooltip content={item.label} side="right">
          {link}
        </Tooltip>
      ) : (
        link
      )}
    </li>
  );
}

/**
 * The left rail. Desktop: 232px, collapsible to 60px. Mobile: rendered inside a Sheet with
 * `collapsed={false}` and `onNavigate` closing the sheet. The footer holds Settings, the theme
 * switch and the collapse toggle.
 */
export function Rail({
  collapsed,
  onToggle,
  onNavigate,
  showToggle = true,
}: {
  collapsed: boolean;
  onToggle?: () => void;
  onNavigate?: () => void;
  showToggle?: boolean;
}) {
  const pathname = usePathname();
  return (
    <div className="flex h-full flex-col">
      <div className={cn("flex h-16 shrink-0 items-center", collapsed ? "justify-center" : "px-5")}>
        <Link
          href="/desk"
          onClick={onNavigate}
          className="inline-flex items-center rounded-sm focus-visible:outline-offset-4"
          aria-label={`${PRODUCT_NAME}, go to Desk`}
        >
          <BrandMark size={collapsed ? 24 : 26} />
          {!collapsed && <span className="ml-2 font-brand text-xl text-foreground">{PRODUCT_NAME}</span>}
        </Link>
      </div>

      <nav aria-label="Main" className="flex min-h-0 flex-1 flex-col justify-between overflow-y-auto pt-2 pb-3">
        <ul className={cn("flex flex-col gap-1", collapsed ? "px-2" : "px-3")}>
          {NAV_MAIN.map((item) => (
            <RailLink key={item.key} item={item} active={isNavActive(item, pathname)} collapsed={collapsed} onNavigate={onNavigate} />
          ))}
        </ul>
        <div className={cn("flex flex-col gap-2", collapsed ? "px-2" : "px-3")}>
          <ul className="flex flex-col gap-1">
            {NAV_FOOTER.map((item) => (
              <RailLink key={item.key} item={item} active={isNavActive(item, pathname)} collapsed={collapsed} onNavigate={onNavigate} />
            ))}
            <SignOut collapsed={collapsed} />
          </ul>
          <div className={cn("flex items-center gap-1 border-t border-rule pt-2", collapsed ? "flex-col" : "flex-row")}>
            {collapsed ? <ThemeSwitch compact side="right" /> : <ThemeSwitch className="min-w-0 flex-1" />}
            {showToggle && onToggle ? (
              <Tooltip content={collapsed ? "Expand navigation" : "Collapse navigation"} side="right">
                <button
                  type="button"
                  onClick={onToggle}
                  aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
                  aria-expanded={!collapsed}
                  className={cn(
                    "press flex size-7 shrink-0 items-center justify-center rounded-sm text-subtle-foreground hover:bg-hover hover:text-foreground",
                    "pointer-coarse:size-11 focus-visible:outline-offset-[-2px]",
                  )}
                >
                  {collapsed ? (
                    <PanelLeftOpen className="size-4" aria-hidden="true" />
                  ) : (
                    <PanelLeftClose className="size-4" aria-hidden="true" />
                  )}
                </button>
              </Tooltip>
            ) : null}
          </div>
        </div>
      </nav>
    </div>
  );
}
