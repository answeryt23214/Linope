import { ModelTurn } from "./blocks.js";
export declare class BlockAssembler {
    private text;
    private reasoning;
    private tools;
    private finishReason;
    private usage;
    private errors;
    push(raw: unknown): void;
    finish(): ModelTurn;
}
export declare function assemble(parts: unknown[]): ModelTurn;
