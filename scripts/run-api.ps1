$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..
& .\.venv\Scripts\uvicorn.exe concord_orchestrator.main:app --reload --host 0.0.0.0 --port 8000
