/** Explicit batch scheduler phases. Inference may continue only while `running`. */
export type BatchSchedulerPhase =
  "idle" | "running" | "pausing" | "paused" | "stopping";

export type BatchSchedulerEvent =
  | { type: "start" }
  | { type: "pause_requested" }
  | { type: "stop_requested" }
  | { type: "batch_finished"; paused: boolean; cancelled: number };

export function reduceBatchScheduler(
  phase: BatchSchedulerPhase,
  event: BatchSchedulerEvent,
): BatchSchedulerPhase {
  switch (phase) {
    case "idle":
      if (event.type === "start") return "running";
      return phase;
    case "running":
      if (event.type === "pause_requested") return "pausing";
      if (event.type === "stop_requested") return "stopping";
      if (event.type === "batch_finished") {
        return event.paused && event.cancelled === 0 ? "paused" : "idle";
      }
      return phase;
    case "pausing":
      if (event.type === "stop_requested") return "stopping";
      if (event.type === "batch_finished") {
        return event.paused && event.cancelled === 0 ? "paused" : "idle";
      }
      return phase;
    case "paused":
      if (event.type === "start") return "running";
      return phase;
    case "stopping":
      if (event.type === "batch_finished") return "idle";
      return phase;
    default: {
      const exhaustive: never = phase;
      return exhaustive;
    }
  }
}

export function isBatchSchedulerActive(phase: BatchSchedulerPhase): boolean {
  return phase === "running" || phase === "pausing" || phase === "stopping";
}
