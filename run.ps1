# Starts the FastAPI backend and Vite React frontend together on Windows PowerShell.
# Stop both cleanly with Ctrl+C.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$PyExe = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $PyExe)) {
    Write-Error "Backend virtualenv not found at $PyExe. Create it and install backend\requirements.txt first."
}

Write-Host "Starting MEXC ICT/SMC Lab Backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
$BackendProc = Start-Process -FilePath $PyExe `
    -ArgumentList "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000", "--reload" `
    -WorkingDirectory $Root `
    -PassThru `
    -NoNewWindow

try {
    Write-Host "Starting Frontend (Vite) on http://localhost:5173 ..." -ForegroundColor Cyan
    npm --prefix (Join-Path $Root "frontend") run dev
} finally {
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Write-Host "Stopping backend (PID $($BackendProc.Id))..." -ForegroundColor Yellow
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
