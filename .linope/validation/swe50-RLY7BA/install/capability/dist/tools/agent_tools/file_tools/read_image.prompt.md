# tools.read_image

现在能够使用 read_image 工具读取 PNG、JPEG、WebP 或 GIF 文件，并返回图片本身。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.read_image
```

工具启动后，按下面的格式读取图片。把 `<pid>` 换成当前进程号，把 `<path>` 换成图片路径：

```text
load tool <pid> -- {"file_path":"<path>"}
```

## Parameters

- `file_path` (required): path to the image.

## Notes

The current model must accept image input. Use `tools.read` for UTF-8 text.
