export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const unit = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  const value = bytes / 1024 ** unit;
  return `${value.toFixed(value >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatSizeChange(
  inputBytes: number,
  outputBytes: number,
): string {
  if (
    !Number.isFinite(inputBytes) ||
    !Number.isFinite(outputBytes) ||
    inputBytes < 0 ||
    outputBytes < 0
  ) {
    return "Size change unavailable";
  }
  const difference = outputBytes - inputBytes;
  if (difference === 0) return "No size change";
  if (inputBytes === 0) {
    return `${formatBytes(Math.abs(difference))} ${difference > 0 ? "larger" : "smaller"}`;
  }
  const percentage = (Math.abs(difference) / inputBytes) * 100;
  return `${formatBytes(Math.abs(difference))} ${difference > 0 ? "larger" : "smaller"} (${percentage.toFixed(1)}%)`;
}

export function compactPath(path: string, maxLength = 58): string {
  if (path.length <= maxLength) return path;
  const separator = path.includes("\\") ? "\\" : "/";
  const parts = path.split(separator);
  const filename = parts.at(-1) ?? path;
  const parent = parts.at(-2);
  const tail = parent ? `${parent}${separator}${filename}` : filename;
  return `…${separator}${tail.slice(-(maxLength - 2))}`;
}

export function stateLabel(state: string): string {
  return state.charAt(0).toUpperCase() + state.slice(1);
}

export function stageLabel(stage: string): string {
  switch (stage) {
    case "decoding":
      return "Decoding";
    case "preprocessing":
      return "Preparing engine input";
    case "inference":
      return "Running removal engine";
    case "postprocessing":
      return "Building alpha";
    case "resizing":
      return "Resizing";
    case "compositing":
      return "Building background";
    case "encoding":
      return "Encoding output";
    case "persisting":
      return "Saving atomically";
    default:
      return stateLabel(stage);
  }
}

export function formatElapsed(milliseconds: number): string {
  if (!Number.isFinite(milliseconds) || milliseconds <= 0) return "0.0s";
  if (milliseconds < 60_000) return `${(milliseconds / 1_000).toFixed(1)}s`;
  const seconds = Math.ceil(milliseconds / 1_000);
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${String(seconds % 60).padStart(2, "0")}s`;
}

export function formatEta(milliseconds: number | null): string {
  if (milliseconds === null || !Number.isFinite(milliseconds)) {
    return "ETA calibrating after first saved image";
  }
  if (milliseconds <= 1_000) return "ETA less than a second";
  return `ETA ${formatElapsed(milliseconds)}`;
}
