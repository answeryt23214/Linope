Linope 项目归档  2026-12-27

本包保留了当前工作区的项目源码、实验输出、两套测试集、评测程序和测试脚本。
benchmark/runs/ 下含原始作答、预测、评分、计时、复核页面和重试记录。
早期 SWE 实验及其评测脚本在 .linope/validation/ 下。
benchmark/.venv/ 下保留了两套评测源码。运行时需重新安装依赖并配置本机密钥。
未收录 Git 历史、本机凭据文件、依赖环境、编译缓存和临时目录。

查看结果可直接打开两组主实验的报告。
benchmark/runs/sab-full-02/codex-review/review.html
benchmark/runs/sab-dsh-full-02/codex-review/review.html

请求历史和文件快照
_archive/request-history.tar.zst 收录了 benchmark 下各次运行的 .linope/file_system 中的 history、live、records 目录。
查看答案、评分及两份主实验报告无需展开这个文件。若要恢复这部分原始日志，请在解压后的 Linope 目录中运行以下命令，约需 11.1 GB 空间。

tar.exe -xkf ./_archive/request-history.tar.zst

部分 CSV 和 JSON 保留了实验当时的本机路径。用浏览器打开 HTML 报告可通过相对路径查看图表。
早期 SWE 实验的评测工具保存在 .linope/swe-eval/，未复制指向这个目录的本机目录链接。

输入副本
原始测试集按原路径保存。实验目录中与原件逐字节相同的输入和标准答案只存一份。
input-copies.csv 按原副本路径、保留的源文件路径和 SHA-256 列出映射。
查看结果无需恢复副本。如果要在原实验目录里重新执行预测程序，可在解压后的 Linope 目录中运行以下 PowerShell 命令恢复副本。全部恢复约需 22.1 GB 额外空间。

Import-Csv -LiteralPath ./_archive/input-copies.csv | ForEach-Object {
    if (-not (Test-Path -LiteralPath $_.copy)) {
        [System.IO.Directory]::CreateDirectory((Join-Path $PWD (Split-Path -Parent $_.copy))) | Out-Null
        [System.IO.File]::Copy((Join-Path $PWD $_.source), (Join-Path $PWD $_.copy), $false)
    }
}
