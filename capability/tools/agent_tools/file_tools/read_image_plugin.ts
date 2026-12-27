import { tmpdir } from "node:os";
import { schemas } from "../../schema.js";
import { ok, type CapabilityContext, type JsonObject } from "../../../types.js";
import { access, fileTool, invoke } from "../harness.js";

export const tool_schemas = () => schemas("tools.read_image");

async function read_image(args: JsonObject, context: CapabilityContext) {
  const files = access(context);
  const file_path = String(args.file_path ?? args.path ?? "");
  const file = await files.resolve(file_path);
  const [tool, { LocalAttachmentStore, prepareImageFile }] = await Promise.all([
    import("@deepseek-ai/dsh-tool-fs"),
    import("@deepseek-ai/dsh-attachment-local"),
  ]);
  // The read-only grant has no stat right. Inspect the very same bytes DSH consumes.
  const data = await files.read(file);
  const fs = {
    resolve: () => ({ targetKey: file, displayPath: file }),
    stat: () => ({ type: "file", size: data.length }),
    processPath: () => file,
    readBytes(_target: unknown, _signal: unknown, limit: number) {
      if (data.length > limit) throw new Error("Image exceeds DSH byte limit");
      return data;
    },
  };
  // This route delivers a normalized image to Linope (desktop or model transport).
  const route = { provider: "linope", model: "image_url" };
  const llm = { resolveModelInfo: () => ({ inputModalities: ["image"] }) };
  // The caller consumes this attachment immediately. DSH validates and
  // normalizes it in memory without creating a second persistent store.
  let imageBytes: Uint8Array | undefined;
  class InlineAttachment extends LocalAttachmentStore {
    override async saveImage(input: Parameters<typeof prepareImageFile>[0]) {
      const prepared = await prepareImageFile(
        input,
        this.imageLimits,
        this.normalizationPolicy,
      );
      imageBytes = prepared.data;
      return prepared.ref;
    }
  }
  type Image = Awaited<ReturnType<InlineAttachment["saveImage"]>>;
  const { value } = await invoke<{ image: Image }>(
    "read_image",
    { file_path },
    context.signal,
    files.policy.cwd,
    { fs, llm },
    (ctx) => {
      const attachments = new InlineAttachment(ctx, { dshHome: tmpdir() });
      ctx.set("attachments", attachments);
      tool.apply(
        ctx,
        tool.Config({
          read: false,
          write: false,
          edit: false,
          readImage: true,
        }),
      );
    },
    { session: { requestHeader: () => ({ config: route }) } },
  );
  if (!imageBytes) throw new Error("Missing image attachment");
  context.signal?.throwIfAborted();
  const { mediaType, bytes, width, height } = value.image;
  return ok({
    path: file,
    mediaType,
    bytes,
    width,
    height,
    data: Buffer.from(imageBytes).toString("base64"),
  });
}

export const load = fileTool(read_image);

export const PLUGIN_NAME = "read_image";

export const PLUGIN_VERSION = "1.0";
