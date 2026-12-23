import { createTheme, type CSSVariablesResolver, type MantineColorsTuple } from "@mantine/core";

// The yellow of a price sticker on a second-hand game case. It always carries dark text.
// Shades 6 (light) and 8 (dark) are what Mantine fills with, 7 and 9 their hover.
const sticker: MantineColorsTuple = [
  "#fff9e0", "#fdf0b8", "#fae58c", "#f7d95c", "#f5d144",
  "#f3cd38", "#f2c92e", "#e3ba1e", "#f2c92e", "#e3ba1e",
];
// Neutral surfaces, so that the covers bring the color.
const gray: MantineColorsTuple = [
  "#fafafa", "#f4f4f5", "#e9e9eb", "#dedee1", "#d0d0d4",
  "#737378", "#626267", "#47474b", "#2b2b2e", "#171717",
];
const dark: MantineColorsTuple = [
  "#ededed", "#c6c6ca", "#a1a1a6", "#8c8c92", "#343437",
  "#2a2a2d", "#1e1e20", "#141415", "#0f0f10", "#0a0a0b",
];

export const theme = createTheme({
  primaryColor: "sticker",
  autoContrast: true,
  black: "#171717",
  colors: { sticker, gray, dark },
  fontFamily: "'IBM Plex Sans', system-ui, sans-serif",
  fontFamilyMonospace: "'IBM Plex Mono', ui-monospace, monospace",
  headings: {
    fontWeight: "500",
    sizes: {
      h1: { fontSize: "28px", lineHeight: "36px" },
      h2: { fontSize: "28px", lineHeight: "36px" },
      h3: { fontSize: "18px", lineHeight: "24px" },
      h4: { fontSize: "16px", lineHeight: "24px" },
    },
  },
  radius: { xs: "4px", sm: "6px", md: "8px", lg: "12px" },
  defaultRadius: "md",
  components: {
    // Lets screen readers announce the column of a cell.
    TableTh: { defaultProps: { scope: "col" } },
    Button: { styles: { label: { fontWeight: 500 } } },
    Badge: {
      defaultProps: { radius: "xs" },
      styles: { label: { fontWeight: 500, letterSpacing: 0 } },
    },
    Checkbox: { defaultProps: { radius: "xs" } },
    Modal: {
      defaultProps: { radius: "lg" },
      styles: { title: { fontSize: "18px", lineHeight: "24px", fontWeight: 500 } },
    },
    Loader: { defaultProps: { color: "gray" } },
  },
});

// Yellow is too light to be text on white, so text in the accent color gets its own shades.
export const cssVariablesResolver: CSSVariablesResolver = () => ({
  variables: {},
  light: {
    "--mantine-color-sticker-light-color": "#6b5506",
    "--mantine-color-sticker-outline": "#8f7209",
    "--mantine-color-anchor": "#171717",
    "--mantine-color-dimmed": "#626267",
    "--mantine-color-default-hover": "#f4f4f5",
    "--mantine-color-orange-light-color": "#b4480c",
    "--mantine-color-red-light-color": "#c22525",
    "--mantine-color-blue-light-color": "#1765ad",
    "--mantine-color-teal-light-color": "#08735a",
    "--ga-selected": "#ebebed",
    "--ga-focus": "#171717",
    "--ga-sidebar": "#fafafa",
    "--ga-line": "rgb(23 23 23 / 10%)",
    "--ga-have": "#2f7d4f",
    "--ga-partial": "#b4480c",
    "--ga-want": "#626267",
    "--ga-case": "#ececee",
    "--ga-case-spine": "#dcdcdf",
  },
  dark: {
    "--mantine-color-sticker-light-color": "#f7d95c",
    "--mantine-color-sticker-outline": "#f2c92e",
    "--mantine-color-anchor": "#ededed",
    "--ga-selected": "#2a2a2d",
    "--ga-focus": "#f2c92e",
    "--ga-sidebar": "#0f0f10",
    "--ga-line": "rgb(237 237 237 / 9%)",
    "--ga-have": "#5fb583",
    "--ga-partial": "#f08a4b",
    "--ga-want": "#a1a1a6",
    "--ga-case": "#222224",
    "--ga-case-spine": "#2e2e31",
  },
});
