# 重建 .venv 之后跑一次：把 sitecustomize 装进 site-packages，
# 这样不依赖 PYTHONPATH 也能修好 Windows 上的临时目录权限问题。
# 用法：.\scripts\fix_venv.ps1
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root '.venv\Lib\site-packages\sitecustomize.py'

if (-not (Test-Path (Split-Path -Parent $target))) {
    Write-Host "找不到 .venv\Lib\site-packages，先创建虚拟环境。" -ForegroundColor Red
    exit 2
}

Copy-Item (Join-Path $root 'sitecustomize.py') $target -Force
Write-Host "已安装 sitecustomize -> $target" -ForegroundColor Green

$patched = & (Join-Path $root '.venv\Scripts\python.exe') -c "import os; print(os.mkdir.__module__)"
Write-Host "校验 (应当是 sitecustomize): $patched"
if ($patched -ne 'sitecustomize') {
    Write-Host '补丁未生效，检查 .venv 是否完整。' -ForegroundColor Red
    exit 1
}
