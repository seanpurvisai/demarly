"use client";
// The theme choice: Dark, Light or System. Lives in the shell (rail footer); any page may also
// render it.
//
//   <ThemeSwitch />                 segmented control with icon + word (expanded rail, settings)
//   <ThemeSwitch compact />         one icon button that opens a menu (collapsed rail, toolbars)
import { Monitor, Moon, Sun } from "lucide-react";

import { THEME_LABEL, THEME_PREFERENCES, type ThemePreference } from "@/components/theme/theme-core";
import { useTheme } from "@/components/theme/theme-provider";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Tooltip } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const ICON: Record<ThemePreference, typeof Moon> = { dark: Moon, light: Sun, system: Monitor };

export function ThemeSwitch({
  compact = false,
  showLabels = false,
  side = "right",
  className,
}: {
  /** One icon button with a menu, for narrow places. */
  compact?: boolean;
  /** Show the words next to the icons (segmented form). Icons only by default, with accessible names. */
  showLabels?: boolean;
  /** Where the compact menu and tooltip open. */
  side?: "top" | "right" | "bottom" | "left";
  className?: string;
}) {
  const { preference, theme, setPreference } = useTheme();
  const current: ThemePreference = preference ?? "dark";

  if (compact) {
    const Icon = ICON[current === "system" ? theme : current];
    return (
      <DropdownMenu>
        <Tooltip content={`Theme: ${THEME_LABEL[current]}`} side={side}>
          <DropdownMenuTrigger
            render={<Button variant="ghost" size="icon-sm" className={className} aria-label={`Theme: ${THEME_LABEL[current]}`} />}
          >
            <Icon aria-hidden="true" />
          </DropdownMenuTrigger>
        </Tooltip>
        <DropdownMenuContent side={side} align="end" className="min-w-40">
          <DropdownMenuLabel>Theme</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={current} onValueChange={(v) => setPreference(v as ThemePreference)}>
            {THEME_PREFERENCES.map((p) => {
              const I = ICON[p];
              return (
                <DropdownMenuRadioItem key={p} value={p}>
                  <I aria-hidden="true" />
                  {THEME_LABEL[p]}
                </DropdownMenuRadioItem>
              );
            })}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    );
  }

  return (
    <SegmentedControl<ThemePreference>
      aria-label="Theme"
      size="sm"
      variant="tray"
      fullWidth
      className={cn("w-full", className)}
      value={current}
      onChange={setPreference}
      options={THEME_PREFERENCES.map((p) => {
        const I = ICON[p];
        return {
          value: p,
          icon: <I aria-hidden="true" />,
          label: showLabels ? THEME_LABEL[p] : undefined,
          ariaLabel: THEME_LABEL[p],
        };
      })}
    />
  );
}
