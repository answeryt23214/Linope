import { DEFAULT_BASE_IMAGE, CONTAINER_WORKDIR, type ImageOptions } from "./dockerfile_plugin.js";
import { DockerBackend } from "./backend_plugin.js";
import { type CapabilityContext, type JsonObject } from "../../types.js";
export { DEFAULT_BASE_IMAGE, CONTAINER_WORKDIR };
export declare class DockerWorkspace {
    readonly options: ImageOptions & {
        commands: NonNullable<CapabilityContext["commands"]>;
        workspace_id?: string;
        host_workdir?: string;
        workdir?: string;
        env?: Record<string, string>;
    };
    readonly workspace_id: string;
    readonly workdir = "/workspace";
    readonly instructions = "Docker-based workspace at /workspace. File and command work runs inside the container.";
    is_alive: boolean;
    private backend;
    private container;
    constructor(options: ImageOptions & {
        commands: NonNullable<CapabilityContext["commands"]>;
        workspace_id?: string;
        host_workdir?: string;
        workdir?: string;
        env?: Record<string, string>;
    });
    get is_persistent(): boolean;
    get_backend(): DockerBackend;
    get_instructions(): Promise<string>;
    private run;
    initialize(): Promise<void>;
    close(): Promise<void>;
}
export declare function load(kind: string, body: unknown, _params?: JsonObject, context?: CapabilityContext): Promise<DockerWorkspace>;
export declare const PLUGIN_NAME = "sandbox_workspace";
export declare const PLUGIN_VERSION = "1.0";
