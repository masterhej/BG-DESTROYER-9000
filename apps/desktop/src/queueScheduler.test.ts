import { describe, expect, it } from "vitest";

import {
  isBatchSchedulerActive,
  reduceBatchScheduler,
  type BatchSchedulerPhase,
} from "./queueScheduler";

function step(
  phase: BatchSchedulerPhase,
  event: Parameters<typeof reduceBatchScheduler>[1],
) {
  return reduceBatchScheduler(phase, event);
}

describe("reduceBatchScheduler", () => {
  it("starts from idle into running", () => {
    expect(step("idle", { type: "start" })).toBe("running");
  });

  it("enters pausing without implying inference is paused", () => {
    expect(step("running", { type: "pause_requested" })).toBe("pausing");
  });

  it("finishes a pause into paused when nothing was cancelled", () => {
    expect(
      step("pausing", { type: "batch_finished", paused: true, cancelled: 0 }),
    ).toBe("paused");
  });

  it("treats a cancelled finish as idle even if pause was requested", () => {
    expect(
      step("pausing", { type: "batch_finished", paused: true, cancelled: 2 }),
    ).toBe("idle");
  });

  it("allows stop to override a pause request", () => {
    expect(step("pausing", { type: "stop_requested" })).toBe("stopping");
    expect(
      step("stopping", { type: "batch_finished", paused: false, cancelled: 3 }),
    ).toBe("idle");
  });

  it("resumes from paused back into running", () => {
    expect(step("paused", { type: "start" })).toBe("running");
  });

  it("marks running, pausing, and stopping as active", () => {
    expect(isBatchSchedulerActive("running")).toBe(true);
    expect(isBatchSchedulerActive("pausing")).toBe(true);
    expect(isBatchSchedulerActive("stopping")).toBe(true);
    expect(isBatchSchedulerActive("paused")).toBe(false);
    expect(isBatchSchedulerActive("idle")).toBe(false);
  });
});
