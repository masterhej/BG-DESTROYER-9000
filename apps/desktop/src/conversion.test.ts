import { describe, expect, it } from "vitest";
import {
  buildEncodeStage,
  describeSavedOutput,
  hexToRgb,
  outputFormatLabel,
  rgbToHex,
} from "./conversion";

describe("conversion helpers", () => {
  it("round-trips explicit JPEG matte colors", () => {
    expect(hexToRgb("#12aBcD")).toEqual({ red: 18, green: 171, blue: 205 });
    expect(rgbToHex({ red: 18, green: 171, blue: 205 })).toBe("#12abcd");
    expect(() => hexToRgb("white")).toThrow(/six-digit/i);
    expect(() => hexToRgb("white", "saved background color")).toThrow(
      /six-digit saved background color/i,
    );
  });

  it("builds only format-specific options", () => {
    expect(buildEncodeStage("png", 90, "#ffffff", "smallest")).toEqual({
      format: "png",
      compression: "smallest",
      metadata: "strip",
    });
    expect(buildEncodeStage("webp", 12, "#000000", "fast")).toEqual({
      format: "webp",
      metadata: "strip",
    });
  });

  it("describes persisted alpha and explicit JPEG flattening honestly", () => {
    expect(outputFormatLabel("webp")).toBe("WebP (lossless)");
    expect(
      describeSavedOutput({
        schemaVersion: 2,
        operations: { backgroundRemoval: null, size: null, composite: null },
        encode: {
          format: "jpeg",
          quality: 88,
          background: { red: 255, green: 255, blue: 255 },
          metadata: "strip",
        },
        persistence: {
          location: { kind: "alongsideInput" },
          naming: { kind: "sourceStemWithSuffix", suffix: "_out" },
          collision: "rename",
        },
      }),
    ).toContain("explicitly flattened over #ffffff at quality 88");
    expect(
      describeSavedOutput({
        schemaVersion: 2,
        operations: {
          backgroundRemoval: null,
          size: null,
          composite: {
            kind: "blurredSource",
            options: { radius: 18 },
          },
        },
        encode: { format: "png", compression: "balanced", metadata: "strip" },
        persistence: {
          location: { kind: "alongsideInput" },
          naming: { kind: "sourceStemWithSuffix", suffix: "_out" },
          collision: "rename",
        },
      }),
    ).toContain("opaque blurred source");
  });
});
