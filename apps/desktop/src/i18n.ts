export type SupportedLocale = "en" | "pseudo";

export const EN_MESSAGES = {
  "app.title": "BG Destroyer 9000",
  "app.localIndicator": "All processing runs locally",
  "topbar.addImages": "Add images",
  "topbar.addFolder": "Add folder",
  "topbar.history": "HISTORY",
  "topbar.outputSettings": "OUTPUT SETTINGS",
  "topbar.system": "SYSTEM",
  "queue.heading": "INPUT QUEUE",
  "queue.emptyTitle": "DROP IMAGES / FOLDERS",
  "queue.emptySubtitle": "CLICK TO LOAD FILES",
  "queue.readySubtitle": "READY FOR TARGETS",
  "queue.clear": "CLEAR",
  "queue.clearDone": "CLEAR DONE",
  "queue.retry": "RETRY",
  "target.photoTitle": "PHOTO / PRODUCT",
  "target.photoSubtitle": "People, products, and real photos",
  "target.graphicsTitle": "LOGO / TEXT",
  "target.graphicsSubtitle": "Marks on smooth backgrounds",
  "target.formatTitle": "FORMAT / RESIZE",
  "target.formatSubtitle": "Convert, resize, or backdrop only",
  "action.destroy": "DESTROY BACKGROUNDS",
  "action.process": "PROCESS IMAGES",
  "action.pause": "PAUSE BATCH",
  "action.resume": "RESUME BATCH",
  "action.stop": "STOP BATCH",
  "summary.ready": "Ready",
  "summary.running": "Running",
  "summary.pausing": "Pausing",
  "summary.paused": "Paused",
  "summary.stopping": "Stopping",
  "summary.complete": "Complete",
  "summary.needsReview": "Needs review",
  "summary.finished": "Finished",
  "summary.batchCompleted":
    "{completed} completed · {skipped} skipped · {failed} failed · {cancelled} cancelled",
  "inspector.shortcuts":
    "1/2/3 view · +/-/0 zoom · Ctrl+Wheel zoom · Hold Space to peek original · Esc close",
  "license.summary":
    "GNU AGPLv3 License (AGPL-3.0-only) · Privacy-first local tool",
  "license.copyright":
    "Copyright (c) 2026 ALEKSANDR ORESHKIN & CYBER FRACTURE (cyberfracture.com)",
} as const;

export type MessageKey = keyof typeof EN_MESSAGES;

const PSEUDO_CHAR_MAP: Record<string, string> = {
  A: "Å",
  B: "Ɓ",
  C: "Ć",
  D: "Ď",
  E: "É",
  F: "Ƒ",
  G: "Ĝ",
  H: "Ĥ",
  I: "Î",
  J: "Ĵ",
  K: "Ķ",
  L: "Ļ",
  M: "Ḿ",
  N: "Ñ",
  O: "Ö",
  P: "Ƥ",
  Q: "Ɋ",
  R: "Ř",
  S: "Š",
  T: "Ţ",
  U: "Û",
  V: "Ṽ",
  W: "Ŵ",
  X: "Ẍ",
  Y: "Ý",
  Z: "Ž",
  a: "å",
  b: "ƀ",
  c: "ć",
  d: "ď",
  e: "é",
  f: "ƒ",
  g: "ĝ",
  h: "ĥ",
  i: "î",
  j: "ĵ",
  k: "ķ",
  l: "ļ",
  m: "ḿ",
  n: "ñ",
  o: "ö",
  p: "ƥ",
  q: "ɋ",
  r: "ř",
  s: "š",
  t: "ţ",
  u: "û",
  v: "ṽ",
  w: "ŵ",
  x: "ẍ",
  y: "ý",
  z: "ž",
};

/**
 * Deterministic pseudo-localization transform for layout-expansion testing:
 * preserves `{placeholder}` tokens intact, maps ASCII letters to accented
 * Unicode glyphs, pads length by ~35%, and wraps in `[...]` delimiters to
 * surface clipped or non-localized strings.
 */
export function pseudoLocalize(text: string): string {
  const segments = text.split(/(\{[a-zA-Z0-9_]+\})/g);
  const transformed = segments
    .map((segment) => {
      if (segment.startsWith("{") && segment.endsWith("}")) {
        return segment;
      }
      return Array.from(segment, (ch) => PSEUDO_CHAR_MAP[ch] ?? ch).join("");
    })
    .join("");
  const padCount = Math.max(2, Math.ceil(text.length * 0.35));
  const padding = "·".repeat(padCount);
  return `[${transformed} ${padding}]`;
}

export function resolveLocale(raw?: string | null): SupportedLocale {
  const normalized = (raw ?? "").trim().toLowerCase();
  if (normalized === "pseudo" || normalized === "qps-ploc") {
    return "pseudo";
  }
  return "en";
}

export function formatMessage(
  key: MessageKey,
  params?: Record<string, string | number>,
  locale: SupportedLocale = "en",
): string {
  const template: string = EN_MESSAGES[key];
  const localized = locale === "pseudo" ? pseudoLocalize(template) : template;
  if (!params) return localized;
  return localized.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, name: string) =>
    Object.prototype.hasOwnProperty.call(params, name)
      ? String(params[name])
      : match,
  );
}
