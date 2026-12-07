import type { Config } from "tailwindcss";

/** Spec2Run design tokens — indigo accent (#5E6AD2, the v1 identity from the
 *  Swagger reskin) on a zinc workbench. Light and dark mirrors live in
 *  app/globals.css as CSS vars; this file only maps token names to vars.
 *  The v1 dark values are kept as the dark mirror, so existing screens
 *  render identically in dark. No gradients. */
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        canvas: "rgb(var(--s2r-canvas) / <alpha-value>)",
        surface: "rgb(var(--s2r-surface) / <alpha-value>)",
        elevated: "rgb(var(--s2r-elevated) / <alpha-value>)",
        accent: "rgb(var(--s2r-accent) / <alpha-value>)",
        "accent-deep": "rgb(var(--s2r-accent-deep) / <alpha-value>)",
        "accent-tint": "rgb(var(--s2r-accent-tint) / <alpha-value>)",
        "on-accent": "rgb(var(--s2r-on-accent) / <alpha-value>)",
        ink: "rgb(var(--s2r-ink) / <alpha-value>)",
        "ink-dim": "rgb(var(--s2r-ink-dim) / <alpha-value>)",
        "ink-faint": "rgb(var(--s2r-ink-faint) / <alpha-value>)",
        line: "rgb(var(--s2r-line) / <alpha-value>)",
        "line-2": "rgb(var(--s2r-line-2) / <alpha-value>)",
        ok: "rgb(var(--s2r-ok) / <alpha-value>)",
        warn: "rgb(var(--s2r-warn) / <alpha-value>)",
        danger: "rgb(var(--s2r-danger) / <alpha-value>)",
      },
      fontFamily: {
        sans: ["var(--font-inter)", "system-ui", "sans-serif"],
        mono: ["var(--font-jetbrains-mono)", "ui-monospace", "monospace"],
      },
      animation: {
        "fade-up": "fade-up 0.5s ease-out both",
        "fade-in": "fade-in 0.4s ease-out both",
      },
    },
  },
  plugins: [],
};
export default config;
