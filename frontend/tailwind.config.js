/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        brand: {
          50: "#eef4ff",
          100: "#dfe9ff",
          200: "#c5d6ff",
          300: "#a2baff",
          400: "#7d94fb",
          500: "#5f6ff0",
          600: "#4a50e2",
          700: "#3d40c6",
          800: "#33399e",
          900: "#2f367c",
        },
      },
    },
  },
  plugins: [],
};
