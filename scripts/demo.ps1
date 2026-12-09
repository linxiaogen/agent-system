# 演示脚本：把示例仓库复制到 .tmp\work，然后让 agent 修好它。
# 用法：.\scripts\demo.ps1
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path $root '.tmp\work'
$python = Join-Path $root '.venv\Scripts\agent.exe'

if (-not (Test-Path $python)) {
    Write-Host '找不到 .venv\Scripts\agent.exe，先按 README 建好环境。' -ForegroundColor Red
    exit 2
}
if (-not (Test-Path (Join-Path $root '.env'))) {
    Write-Host '缺少 .env。先 Copy-Item .env.example .env 并填上 LLM_API_KEY。' -ForegroundColor Red
    exit 2
}

Write-Host "准备演示工作区: $work" -ForegroundColor Cyan
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $root 'examples\buggy_calc') $work -Recurse

Write-Host '改动前，测试是失败的：' -ForegroundColor Yellow
Push-Location $work
& (Join-Path $root '.venv\Scripts\python.exe') -m pytest -q 2>&1 | Select-Object -Last 6
Pop-Location

Write-Host "`n交给 agent：`n" -ForegroundColor Cyan
& $python run "这个仓库里的测试是失败的。请找出原因、修好代码，然后跑测试确认全绿。" -w $work
