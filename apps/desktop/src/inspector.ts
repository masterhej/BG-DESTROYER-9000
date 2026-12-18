import type { JobState } from "./types";

export const MIN_INSPECTOR_ZOOM = 50;
export const MAX_INSPECTOR_ZOOM = 200;
export const DEFAULT_INSPECTOR_ZOOM = 100;
export const INSPECTOR_ZOOM_STEP = 25;
export const DEFAULT_SPLIT_POSITION = 50;
export const DEFAULT_PREVIEW_COLOR = "#24302c";

export type InspectorMode = "original" | "result" | "split";
export type InspectorSurface = "checker" | "white" | "black" | "custom";

export interface ResultInspectorItem {
  id: string;
  name: string;
  inputPath: string;
  outputPath?: string;
  engineLabel: string;
  strength?: number;
  outputMeta?: string;
  outputDescription?: string;
}

export interface PreviewLayout {
  width: number;
  height: number;
  overflows: boolean;
}

export function canInspectResult(
  state: JobState,
  outputPath?: string,
): boolean {
  return (
    Boolean(outputPath) &&
    (state === "completed" || state === "failed" || state === "cancelled")
  );
}

function finiteOr(value: number, fallback: number): number {
  return Number.isFinite(value) ? value : fallback;
}

export function clampInspectorZoom(value: number): number {
  const rounded = Math.round(finiteOr(value, DEFAULT_INSPECTOR_ZOOM));
  return Math.min(MAX_INSPECTOR_ZOOM, Math.max(MIN_INSPECTOR_ZOOM, rounded));
}

export function stepInspectorZoom(value: number, direction: -1 | 1): number {
  return clampInspectorZoom(value + direction * INSPECTOR_ZOOM_STEP);
}

export function clampSplitPosition(value: number): number {
  const rounded = Math.round(finiteOr(value, DEFAULT_SPLIT_POSITION));
  return Math.min(100, Math.max(0, rounded));
}

export function resolveInspectorMode(
  requested: InspectorMode,
  hasOriginal: boolean,
  hasResult: boolean,
): InspectorMode {
  if (requested === "split" && hasOriginal && hasResult) return "split";
  if (requested === "original" && hasOriginal) return "original";
  if (requested === "result" && hasResult) return "result";
  if (hasResult) return "result";
  return "original";
}

export function normalizePreviewColor(value: string): string {
  return /^#[0-9a-f]{6}$/i.test(value)
    ? value.toLowerCase()
    : DEFAULT_PREVIEW_COLOR;
}

export function fitPreviewLayout(
  naturalWidth: number,
  naturalHeight: number,
  viewportWidth: number,
  viewportHeight: number,
  zoom: number,
): PreviewLayout {
  const width = finiteOr(naturalWidth, 0);
  const height = finiteOr(naturalHeight, 0);
  const availableWidth = finiteOr(viewportWidth, 0);
  const availableHeight = finiteOr(viewportHeight, 0);
  if (
    width <= 0 ||
    height <= 0 ||
    availableWidth <= 0 ||
    availableHeight <= 0
  ) {
    return { width: 0, height: 0, overflows: false };
  }

  const fitScale = Math.min(
    availableWidth / width,
    availableHeight / height,
    1,
  );
  const zoomScale = clampInspectorZoom(zoom) / 100;
  const fittedWidth = Math.max(1, Math.round(width * fitScale * zoomScale));
  const fittedHeight = Math.max(1, Math.round(height * fitScale * zoomScale));
  return {
    width: fittedWidth,
    height: fittedHeight,
    overflows:
      fittedWidth > availableWidth + 1 || fittedHeight > availableHeight + 1,
  };
}
