import { describe, expect, it } from "vitest";
import {
  compactPath,
  formatBytes,
  formatElapsed,
  formatEta,
  formatSizeChange,
  stageLabel,
  stateLabel,
} from "./format";

describe("formatBytes", () => {
  it("formats useful human sizes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(10 * 1024 * 1024)).toBe("10 MB");
  });
});

describe("formatSizeChange", () => {
  it("reports exact direction and percentage without a visually-lossless claim", () => {
    expect(formatSizeChange(1_000, 750)).toBe("250 B smaller (25.0%)");
    expect(formatSizeChange(1_000, 1_250)).toBe("250 B larger (25.0%)");
    expect(formatSizeChange(0, 1_024)).toBe("1.0 KB larger");
    expect(formatSizeChange(500, 500)).toBe("No size change");
  });

  it("rejects invalid numeric summaries", () => {
    expect(formatSizeChange(Number.NaN, 10)).toBe("Size change unavailable");
    expect(formatSizeChange(10, -1)).toBe("Size change unavailable");
  });
});

describe("compactPath", () => {
  it("preserves short paths and the filename of long paths", () => {
    expect(compactPath("/tmp/cat.png")).toBe("/tmp/cat.png");
    expect(compactPath(`/very/${"long/".repeat(20)}cat.png`, 24)).toContain(
      "cat.png",
    );
  });
});

it("makes wire states presentable", () => {
  expect(stateLabel("processing")).toBe("Processing");
  expect(stageLabel("inference")).toBe("Running removal engine");
  expect(formatElapsed(1_250)).toBe("1.3s");
  expect(formatElapsed(61_200)).toBe("1m 02s");
  expect(formatEta(null)).toBe("ETA calibrating after first saved image");
  expect(formatEta(950)).toBe("ETA less than a second");
});
