/** Trend Mintt tokens ported from tmi/web/static/app.css; colours come from CSS variables so dark/light swap at runtime. */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: ["class", '[data-theme="dark"]'],
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        bg2: "var(--bg-2)",
        panel: "var(--panel)",
        glass: "var(--glass)",
        line: "var(--line)",
        line2: "var(--line-2)",
        panel2: "var(--panel-2)",
        faint: "var(--faint)",
        text: "var(--text)",
        muted: "var(--muted)",
        user: "var(--user)",
        code: "var(--code)",
        accent: "var(--accent)",
        accent2: "var(--accent-2)",
        ink: "var(--accent-ink)",
        danger: "var(--danger)",
      },
      fontFamily: {
        sans: ["Inter", "Segoe UI Variable", "Segoe UI", "Noto Sans Telugu", "system-ui", "sans-serif"],
        mono: ["Cascadia Code", "JetBrains Mono", "Consolas", "monospace"],
      },
      borderRadius: { tm: "10px" },
      boxShadow: { tm: "var(--shadow)" },
    },
  },
  plugins: [],
};
