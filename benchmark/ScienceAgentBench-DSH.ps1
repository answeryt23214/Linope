#Requires -Version 7.0
# 不带开关只检查题目。-Run 串行作答并评非视觉题，-ScoreOnly 只补评已有答案。
# pwsh -File benchmark/ScienceAgentBench-DSH.ps1 -Run -First 1 -Last 3 -Batch sab-dsh-test
# pwsh -File benchmark/ScienceAgentBench-DSH.ps1 -ScoreOnly -Batch sab-dsh-test
[CmdletBinding()]
param(
    [switch]$Run, [switch]$ScoreOnly,
    [ValidateRange(1,102)][int]$First=1, [ValidateRange(1,102)][int]$Last=102,
    [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Batch='sab-dsh-full-02'
)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$false
if ($Run -and $ScoreOnly) { throw 'Use either -Run or -ScoreOnly.' }
if ($First -gt $Last) { throw 'First must be <= Last.' }
$py=(Resolve-Path -LiteralPath "$PSScriptRoot/.venv/dsh-python/Scripts/python.exe").Path
$pythonArgs=@('-B','-E','-s','-X','utf8')
$scriptPath=Join-Path $PSScriptRoot 'run_dsh.py'
$root=Join-Path $PSScriptRoot "runs/$Batch"
$csv=Join-Path $root 'timing.csv'
$manifest=& $py @pythonArgs $scriptPath sab --list
if ($LASTEXITCODE) { throw 'Cannot load the verified split.' }
$plan=$manifest | ConvertFrom-Json
$jobs=@($plan.items | Where-Object { $_.id -ge $First -and $_.id -le $Last })
$vision=@($jobs | Where-Object vision).Count
Write-Host "DSH SAB verified: $($jobs.Count) tasks, $vision visual. Timing: $csv"
Write-Host "DSH Python: $py"
if ($plan.missing) { Write-Warning "Missing evaluation packages: $($plan.missing -join ', ')" }
if (!$Run -and !$ScoreOnly) { return }
if (Test-Path -LiteralPath $root) {
    if (Get-ChildItem -LiteralPath $root -Directory -Filter 'q???' | Where-Object {
        Test-Path -LiteralPath (Join-Path $_.FullName '.linope')
    }) { throw 'This is a Linope batch. Choose a separate -Batch for DSH.' }
} elseif ($ScoreOnly) {
    Write-Warning "找不到批次 $Batch。-ScoreOnly 只补评已有答案，首次作答请使用 -Run。"
    return
}

$judge=$null
if ($vision -and $ScoreOnly -and ![Console]::IsInputRedirected) {
    $judge=Read-Host '输入 OpenAI 视觉裁判密钥，直接回车继续暂缓视觉评分（不要输入 DeepSeek 密钥）' -AsSecureString
}
$deferVision=$null -eq $judge -or $judge.Length -eq 0
if ($vision -and $deferVision) {
    Write-Host '本次暂缓视觉评分。作答和计时照常，已提交的程序可用 -ScoreOnly 补评。'
}
$oldOpenAI,$oldDeepSeek=$env:OPENAI_API_KEY,$env:DEEPSEEK_API_KEY
try {
    $env:OPENAI_API_KEY=$null
    $env:DEEPSEEK_API_KEY=$null
    foreach ($job in $jobs) {
        $id=$job.id
        $case=Join-Path $root ('q{0:D3}' -f [int]$id)
        $meta=Join-Path $case '.dsh'
        $answer=Join-Path $meta 'answer.json'
        $report=Join-Path $meta 'score.json'
        if (Test-Path -LiteralPath $report) { continue }
        $answered=Test-Path -LiteralPath $answer -PathType Leaf
        if ($job.vision -and $deferVision -and $answered) { continue }
        if ($ScoreOnly -and !$answered) { continue }
        if (!$answered -and (Test-Path -LiteralPath $case)) {
            Write-Warning "Q$id incomplete workspace preserved. Use a fresh -Batch to retry this ID."
            continue
        }
        $started=Get-Date
        $clock=[Diagnostics.Stopwatch]::StartNew()
        $solve=$score=$success=$null
        $status='setup_error'
        Write-Host "[$id/102] $case"
        try {
            if (!$answered) {
                [void][IO.Directory]::CreateDirectory($case)
                $status='submit_error'
                $timer=[Diagnostics.Stopwatch]::StartNew()
                try {
                    $env:DEEPSEEK_API_KEY=$oldDeepSeek
                    $output=& $py @pythonArgs $scriptPath sab $id --workspace $case --submit-only 2>&1
                    $exitCode=$LASTEXITCODE
                    [void][IO.Directory]::CreateDirectory($meta)
                    Set-Content -LiteralPath "$meta/submit.log" -Value $output -Encoding utf8
                    if ($exitCode -eq 2) { $status='setup_error' }
                    if ($exitCode) { throw "See $meta/submit.log" }
                } finally {
                    $env:DEEPSEEK_API_KEY=$null
                    $solve=[math]::Round($timer.Elapsed.TotalSeconds,3)
                }
            }
            if (!(Test-Path -LiteralPath (Join-Path $case $job.program) -PathType Leaf)) { $status='no_program'; continue }
            if ($job.vision -and $deferVision) { $status='judge_pending'; continue }
            $status='score_error'
            $timer=[Diagnostics.Stopwatch]::StartNew()
            try {
                if ($job.vision) { $env:OPENAI_API_KEY=[Net.NetworkCredential]::new('judge',$judge).Password }
                & $py @pythonArgs $scriptPath sab $id --workspace $case --score-only *> "$meta/score-$($started.Ticks).log"
                if ($LASTEXITCODE) { throw "See score log in $meta" }
                $success=(Get-Content -LiteralPath $report -Raw | ConvertFrom-Json).success
                $status='scored'
            } finally {
                $env:OPENAI_API_KEY=$null
                $score=[math]::Round($timer.Elapsed.TotalSeconds,3)
            }
        } catch {
            Write-Warning "Q$id $status - $($_.Exception.Message)"
            if ($status -eq 'setup_error') { throw }
        } finally {
            $row=[pscustomobject]@{
                id=$id; status=$status; success=$success; start=$started.ToString('o'); end=(Get-Date).ToString('o')
                answer_s=$solve; score_s=$score; total_s=[math]::Round($clock.Elapsed.TotalSeconds,3); workspace=$case
            }
            $row | Export-Csv -LiteralPath $csv -Append -Encoding utf8
            Write-Host "Q$id $status success=$success elapsed=$($row.total_s)s"
        }
    }
    Write-Host "Done. Timing: $csv"
} finally {
    $env:OPENAI_API_KEY,$env:DEEPSEEK_API_KEY=$oldOpenAI,$oldDeepSeek
    if ($null -ne $judge) { $judge.Dispose() }
}
