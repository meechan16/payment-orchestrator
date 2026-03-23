$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot\..

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e .[dev]

if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
}

docker compose up -d db redis localstack

Start-Sleep -Seconds 8

docker run --rm --network host `
  -e AWS_ACCESS_KEY_ID=test `
  -e AWS_SECRET_ACCESS_KEY=test `
  -e AWS_DEFAULT_REGION=ap-south-1 `
  amazon/aws-cli:2.27.49 `
  --endpoint-url=http://127.0.0.1:4566 sqs create-queue --queue-name payments | Out-Null

docker run --rm --network host `
  -e AWS_ACCESS_KEY_ID=test `
  -e AWS_SECRET_ACCESS_KEY=test `
  -e AWS_DEFAULT_REGION=ap-south-1 `
  amazon/aws-cli:2.27.49 `
  --endpoint-url=http://127.0.0.1:4566 sqs create-queue --queue-name payments-dlq | Out-Null

docker run --rm --network host `
  -e AWS_ACCESS_KEY_ID=test `
  -e AWS_SECRET_ACCESS_KEY=test `
  -e AWS_DEFAULT_REGION=ap-south-1 `
  amazon/aws-cli:2.27.49 `
  --endpoint-url=http://127.0.0.1:4566 s3 mb s3://concord-audit-local | Out-Null

& .\.venv\Scripts\python.exe -m concord_orchestrator.bootstrap

Write-Host ""
Write-Host "Local setup completed."
Write-Host "Next:"
Write-Host "  powershell -ExecutionPolicy Bypass -File .\scripts\run-api.ps1"
Write-Host "  powershell -ExecutionPolicy Bypass -File .\scripts\run-outbox.ps1"
Write-Host "  powershell -ExecutionPolicy Bypass -File .\scripts\run-worker.ps1"
