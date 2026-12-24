// Stands in for react-remove-scroll in the live bundle (vite.config.ts alias). cmdk's bundled Radix Dialog imports RemoveScroll, but only
// Command.Dialog renders it and the palette never does (dash/Palette.tsx). The real one carries a style-element injector the app's CSP must not see.
export const RemoveScroll = () => null;
