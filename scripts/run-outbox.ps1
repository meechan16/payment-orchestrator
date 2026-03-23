$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..
& .\.venv\Scripts\python.exe -m concord_orchestrator.workers.run_outbox_publisher
