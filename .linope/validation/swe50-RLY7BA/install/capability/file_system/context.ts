import type { ExecutionScope } from "./protocol.js";

export function bindExecution(scope: ExecutionScope, requestId = scope.requestId): ExecutionScope {
  return {
    pid: scope.pid,
    instanceId: scope.instanceId,
    taskId: scope.taskId,
    requestId,
    kernelEpoch: scope.kernelEpoch,
  };
}
