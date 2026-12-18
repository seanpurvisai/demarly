import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { instrumentSans, youngSerif } from "@/app/fonts";
import { Providers } from "@/components/providers";
import { THEME_COLOR, THEME_SCRIPT } from "@/components/theme/theme-core";
import { ThemeProvider } from "@/components/theme/theme-provider";
import { PRODUCT_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: PRODUCT_NAME, template: `%s · ${PRODUCT_NAME}` },
  description: "One desk for the agents you already run: hand off work, share connectors and knowledge.",
  applicationName: PRODUCT_NAME,
};

export const viewport: Viewport = {
  // Dark is the default. The theme script updates this meta when the light theme is chosen.
  themeColor: THEME_COLOR.dark,
  colorScheme: "dark light",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // data-theme is the dark default for the server render; THEME_SCRIPT corrects it from the
    // stored choice before first paint, hence suppressHydrationWarning on <html> only.
    <html
      lang="en"
      data-theme="dark"
      style={{ colorScheme: "dark" }}
      suppressHydrationWarning
      className={cn(youngSerif.variable, instrumentSans.variable)}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <ThemeProvider>
          <Providers>{children}</Providers>
        </ThemeProvider>
      </body>
    </html>
  );
}
