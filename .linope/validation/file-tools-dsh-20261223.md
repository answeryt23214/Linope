# Linope 文件工具与超媒体实测

2026-12-23 · Windows · Rust 发布版 · DeepSeek Harness 0.3.0-rc.4 · deepseek-flash

## 真实模型

文本 2/2 通过。图片共 3/4 通过，其中补充调度提示后 2/2 通过。耗时从提交调度请求到收到最终答案，含模型等待和启动工具。模型请求和实际文件工具调用分别统计。单独一次沙箱联网失败未取得模型响应，未计入下表。

| 任务 | 测试目录后缀 | 耗时（毫秒） | 模型请求 | 工具进程启动 | 文件工具调用 | 结果 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| 文本初测 | JAZqAE | 18860 | 10 | 4 | 7 | 通过 |
| 图片初测 | mXQkya | 3204 | 3 | 1 | 1 | 通过，蓝红绿 |
| 文本复测 | la0cOj | 17854 | 10 | 4 | 7 | 通过 |
| 图片复测 | oaMMUq | 72610 | 12 | 11 | 0 | 失败，重复启动，未读图 |
| 更新提示后图一 | n1BbDG | 3934 | 3 | 1 | 1 | 通过，蓝红绿 |
| 更新提示后图二 | RmTfQ6 | 3195 | 3 | 1 | 1 | 通过，绿蓝红 |

- 文本任务先列目录、递归查找和读取随机标记，再写入 proof.txt、替换、插入和查看。两次均逐行核对磁盘文件，三行依次为随机标记、MIDDLE 和 DONE。
- 色带图的颜色顺序没有写入问题。模型需通过 read_image 识别实际图片。一次复测重复启动 11 个进程，返回 UNAVAILABLE。回放这次记录时，10 个后续请求均能在模型接口中生成 read_image 工具定义。已在现有调度提示中说明如何用启动结果里的 PID 直接调用。后两次各启动一次，均正确识别。样本量有限，无法保证模型今后不再重复启动。
- 详细记录取自 kernel/target/qa/linope-qa-对应后缀/.linope/file_system 下的本地历史和诊断，仅统计目标工具实例自身的请求，排除了上游重复记录。各工具耗时取自 duration_ms，包含首次加载依赖的时间。原始测试目录可能在清理构建产物时删除。

| 任务 | 工具 | 操作或路径 | 状态 | 毫秒 |
| --- | --- | --- | --- | ---: |
| 文本初测 | tools.find | . | ok | 39 |
| 文本初测 | tools.find | **/*.txt | ok | 795 |
| 文本初测 | tools.read | docs/source-da0144cc-6.txt | ok | 467 |
| 文本初测 | tools.write | proof.txt | ok | 294 |
| 文本初测 | tools.str_replace_editor | str_replace | ok | 83 |
| 文本初测 | tools.str_replace_editor | insert | ok | 13 |
| 文本初测 | tools.str_replace_editor | view | ok | 13 |
| 图片初测 | tools.read_image | tile.png | ok | 443 |
| 文本复测 | tools.find | . | ok | 30 |
| 文本复测 | tools.find | **/*.txt | ok | 600 |
| 文本复测 | tools.read | docs/source-74b674ba-9.txt | ok | 296 |
| 文本复测 | tools.write | proof.txt | ok | 410 |
| 文本复测 | tools.str_replace_editor | str_replace | ok | 144 |
| 文本复测 | tools.str_replace_editor | insert | ok | 19 |
| 文本复测 | tools.str_replace_editor | view | ok | 13 |
| 更新提示后图一 | tools.read_image | tile.png | ok | 556 |
| 更新提示后图二 | tools.read_image | tile.png | ok | 525 |

## 发布包与桌面

- 发布 37 个 LP。核对文件工具、调度器和模型接口共 13 个源码包与对应发布包，程序、提示和配置一致。旧工具无法发现或启动。find 只申请 list 和 stat，列目录只需 list，模式搜索不读正文。101 个文件的检查覆盖最新 100 条的顺序。
- 独立内核直接加载发布包，验证列目录、子目录查找、写入、编辑器四种操作、图片、read、grep、edit 与 file_ops。越界路径、重复创建和无效图片均被拒绝。Electron 文件组件点击子目录和图片后，确认图像可见、尺寸 5 × 5、首像素 RGBA 为 255、0、0、255。桌面、原生命令和终端共用内核的测试通过。
- 调试版可执行文件替换时 Windows 返回拒绝访问。实测使用项目启动器选中的 kernel/target/release/linope-kernel.exe。

## 内核与回归

- Rust 发布版单元测试 119/119、离线命令测试 2/2、插件测试 97/97 通过。更新调度提示后又复跑调度器测试 13/13 和 scripts/check-scheduler.mjs，均通过。桌面构建及 scripts/check-desktop.mjs 通过。
- 长输出用本地模型接口捕获请求进行逐字比较，未将大文本发送给外部模型。覆盖 4,097 字节、超过 50,000 个估算 Token 的结果和超出 16 MiB 缓存的结果。10,000 行文件的原始工具输出与下一次模型请求对应内容一致。缓存不足时仍完整返回，未登记失效引用。with_model=false 仍不回传正文。
- 预览上限 40,000 个 Unicode 字符，补读每页 200,000 个字符。已测中文、英文、代码和四字节字符在两个上限前一位、上限和后一位的结果，核对跨页拼接、撤权拒绝和多条历史链接超预算时的停止顺序。历史工具链接预算沿用上下文上限除以 4 的规则，按字节累计，限制在 160 至 256 KiB。
- 解除的是内核对单条工具结果的额外截断。工具自身的读取窗口、匹配条数与模型上下文限制保持原样。
