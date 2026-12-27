import { randomUUID } from "node:crypto";
const id = () => randomUUID().replaceAll("-", "");
export class TextBlock {
    text;
    type = "text";
    id = id();
    constructor(text) {
        this.text = text;
    }
}
export class ThinkingBlock {
    thinking;
    extra;
    type = "thinking";
    id = id();
    constructor(thinking, extra = {}) {
        this.thinking = thinking;
        this.extra = extra;
    }
}
export class HintBlock {
    hint;
    source;
    type = "hint";
    id = id();
    constructor(hint, source = null) {
        this.hint = hint;
        this.source = source;
    }
}
export class Base64Source {
    data;
    media_type;
    type = "base64";
    constructor(data, media_type) {
        this.data = data;
        this.media_type = media_type;
    }
}
export class URLSource {
    url;
    media_type;
    type = "url";
    constructor(url, media_type) {
        this.url = url;
        this.media_type = media_type;
    }
}
export class DataBlock {
    source;
    name;
    type = "data";
    id = id();
    constructor(source, name = null) {
        this.source = source;
        this.name = name;
    }
}
export var ToolCallState;
(function (ToolCallState) {
    ToolCallState["PENDING"] = "pending";
    ToolCallState["ASKING"] = "asking";
    ToolCallState["ALLOWED"] = "allowed";
    ToolCallState["SUBMITTED"] = "submitted";
    ToolCallState["FINISHED"] = "finished";
})(ToolCallState || (ToolCallState = {}));
export var ToolResultState;
(function (ToolResultState) {
    ToolResultState["SUCCESS"] = "success";
    ToolResultState["ERROR"] = "error";
    ToolResultState["INTERRUPTED"] = "interrupted";
    ToolResultState["DENIED"] = "denied";
    ToolResultState["RUNNING"] = "running";
})(ToolResultState || (ToolResultState = {}));
export class ToolCallBlock {
    id;
    name;
    input;
    state;
    suggested_rules;
    type = "tool_call";
    constructor(id, name, input, state = ToolCallState.PENDING, suggested_rules = []) {
        this.id = id;
        this.name = name;
        this.input = input;
        this.state = state;
        this.suggested_rules = suggested_rules;
    }
}
export class ToolResultBlock {
    id;
    name;
    output;
    state;
    metadata;
    type = "tool_result";
    constructor(id, name, output, state = ToolResultState.RUNNING, metadata = {}) {
        this.id = id;
        this.name = name;
        this.output = output;
        this.state = state;
        this.metadata = metadata;
    }
}
