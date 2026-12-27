import { readFile } from "node:fs/promises";
import { object } from "./types.js";
export async function readJson(url) {
    return object(JSON.parse(await readFile(url, "utf8")));
}
