// Client entry for the theme system. Server components import THEME_SCRIPT and the constants
// from "@/components/theme/theme-core" directly.
export { ThemeProvider, useTheme } from "@/components/theme/theme-provider";
export { ThemeSwitch } from "@/components/theme/theme-switch";
export { onThemeChange, readThemeColor, useThemeColors } from "@/components/theme/theme-colors";
export {
  DEFAULT_PREFERENCE,
  THEME_LABEL,
  THEME_PREFERENCES,
  THEME_STORAGE_KEY,
  type Theme,
  type ThemePreference,
} from "@/components/theme/theme-core";
