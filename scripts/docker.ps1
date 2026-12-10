<#
.SYNOPSIS
    Docker 构建/启动的快捷入口。
.EXAMPLE
    .\scripts\docker.ps1 build
    .\scripts\docker.ps1 up
    .\scripts\docker.ps1 up -Proxy
    .\scripts\docker.ps1 logs
    .\scripts\docker.ps1 down
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('build', 'up', 'down', 'logs', 'ps', 'restart')]
    [string]$Action = 'up',

    # 连 Caddy 一起（需要域名/端口 80、443）
    [switch]$Proxy
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $compose = @('compose')
    if ($Proxy) { $compose += @('--profile', 'proxy') }

    switch ($Action) {
        'build' { & docker @compose build }
        'up' { & docker @compose up -d --build }
        'down' { & docker @compose down }
        'logs' { & docker @compose logs -f --tail 100 app }
        'ps' { & docker @compose ps }
        'restart' { & docker @compose restart app }
    }

    if ($Action -in @('up', 'restart')) {
        Write-Host "`n界面: http://127.0.0.1:8000  （口令 = 你设置的 AGENT_WEB_PASSWORD）" -ForegroundColor Green
    }
} finally {
    Pop-Location
}
