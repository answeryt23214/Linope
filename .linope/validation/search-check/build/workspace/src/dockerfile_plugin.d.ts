export declare const DEFAULT_BASE_IMAGE = "node:24-slim", CONTAINER_WORKDIR = "/workspace", IMAGE_REPO = "sandbox-workspace";
export interface ImageOptions {
    base_image?: string;
    container_workdir?: string;
    extra_npm?: string[];
}
export declare function render_dockerfile(options?: ImageOptions): string;
export declare function compute_image_tag(dockerfile: string, copy_files?: Record<string, Uint8Array>): string;
export declare function prepare_build_context(options?: ImageOptions): Promise<[string, string, Record<string, Uint8Array>]>;
export declare const PLUGIN_NAME = "sandbox_workspace_dockerfile";
export declare const PLUGIN_VERSION = "1.0";
