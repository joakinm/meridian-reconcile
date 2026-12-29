/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        entra: {
          blue: "#0F6CBD",
          blueDark: "#115EA3",
          blueTint: "#EBF3FC",
          canvas: "#F5F5F5",
          border: "#E0E0E0",
          ink: "#242424",
          muted: "#616161"
        }
      },
      fontFamily: {
        sans: ['"Segoe UI"', "Inter", "system-ui", "-apple-system", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "SFMono-Regular", "Consolas", "monospace"]
      }
    }
  },
  plugins: []
};
