# PowerShell wrapper -> gateway/agent_cli.py doctor
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root "gateway\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }
& $Py (Join-Path $Root "gateway\agent_cli.py") doctor @args
exit $LASTEXITCODE
