// Bundled brand fonts (SIL OFL 1.1; licences in ./fonts/*-OFL.txt and /licenses/).
// Young Serif has ONE weight (400): it is declared as 400 only and globals.css sets
// `font-synthesis: none`, so a stray font-bold never produces faux bold.
import localFont from "next/font/local";

export const youngSerif = localFont({
  src: "./fonts/YoungSerif-Regular.woff2",
  weight: "400",
  style: "normal",
  variable: "--font-young-serif",
  display: "swap",
  fallback: ["Georgia", "serif"],
  adjustFontFallback: "Times New Roman",
});

export const instrumentSans = localFont({
  src: "./fonts/InstrumentSans-Variable.woff2",
  weight: "400 700",
  style: "normal",
  variable: "--font-instrument-sans",
  display: "swap",
  fallback: ["Arial", "sans-serif"],
  adjustFontFallback: "Arial",
});
