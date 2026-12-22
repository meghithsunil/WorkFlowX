/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      colors: {
        brand: {
          ocean: {
            DEFAULT: "#203744",
            hover: "#294653",
            border: "#335565",
          },
          aqua: {
            DEFAULT: "#398A91",
            hover: "#2D737A",
            active: "#245F65",
            soft: "#D5EBEB",
            tint: "#EDF6F6",
            border: "#B5DADA",
          },
        },
        surface: {
          canvas: "#F5F9FA",
          card: "#FFFFFF",
          subtle: "#EBF2F4",
          line: "#E2EAED",
        },
        ink: {
          DEFAULT: "#26343B",
          muted: "#687B83",
        },
      },
      fontFamily: {
        sans: [
          "Inter",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          '"Segoe UI"',
          "Roboto",
          '"Helvetica Neue"',
          "Arial",
          "sans-serif",
        ],
      },
      boxShadow: {
        card: "0 1px 2px 0 rgba(32, 55, 68, 0.05), 0 1px 3px 0 rgba(32, 55, 68, 0.04)",
        "card-hover": "0 4px 12px -2px rgba(32, 55, 68, 0.08)",
      },
    },
  },
  plugins: [],
};
