# Windows 启动/停止/重启 gateway（Linux 用 scripts/gateway.sh）
#   .\scripts\gateway.ps1 start
#   .\scripts\gateway.ps1 stop
#   .\scripts\gateway.ps1 status
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "gateway\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }
$Action = if ($args.Count -gt 0) { $args[0] } else { "start" }
& $Py (Join-Path $Root "gateway\agent_cli.py") gateway $Action @($args | Select-Object -Skip 1)
exit $LASTEXITCODE
