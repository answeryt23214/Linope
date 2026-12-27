import { type Operations } from "../../index.js";
export declare const operations: Operations;
export declare const load: (kind: string, body: unknown) => Promise<unknown>;
export declare const capability_profile: (capability: string) => {
    capability: string;
    settings: {};
    resources: {
        kind: string;
        identity: {
            scope: string;
        };
        call_params: {};
    }[];
};
