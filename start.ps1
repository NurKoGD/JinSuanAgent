param([int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$taskRoot = $PSScriptRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Create .venv and install the project dependencies first.'
}
Set-Location -LiteralPath $taskRoot
Write-Host "JinSuanAgent: http://127.0.0.1:$Port"
& $taskPython -m uvicorn jinsuan.api:app --host 127.0.0.1 --port $Port
