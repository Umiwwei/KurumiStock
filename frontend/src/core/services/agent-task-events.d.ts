declare module "@/core/services/agent-task-events.mjs" {
  export const RECOVERY_NOTICE: string;
  export function routeTaskEvent(
    event: string,
    id: number | null | undefined,
    snapshotSeq: number
  ): "dispatch" | "skip" | "notice";
}
