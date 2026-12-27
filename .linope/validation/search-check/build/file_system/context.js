export function bindExecution(scope, requestId = scope.requestId) {
    return {
        pid: scope.pid,
        instanceId: scope.instanceId,
        taskId: scope.taskId,
        requestId,
        kernelEpoch: scope.kernelEpoch,
    };
}
