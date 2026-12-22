# RKS Digital Vault v0.2 - One-Click Windows 11 Launcher
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RootDir

Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "  RKS Digital Vault v0.2 (Local-First PWA)" -ForegroundColor Cyan
Write-Host "=====================================================" -ForegroundColor Cyan

# Activate Python virtual environment if present
$VenvActivate = Join-Path $RootDir ".venv\Scripts\Activate.ps1"
$PythonExe = "python"
if (Test-Path $VenvActivate) {
    Write-Host "[1/4] Activating virtual environment (.venv)..." -ForegroundColor Green
    & $VenvActivate
    $PythonExe = Join-Path $RootDir ".venv\Scripts\python.exe"
} else {
    Write-Host "[1/4] No .venv found; using system Python." -ForegroundColor Yellow
}

# Detect local Wi-Fi / LAN IPv4 address for mobile PWA install
$LanIp = (Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object {
        $_.IPAddress -notlike "127.*" -and
        $_.IPAddress -notlike "169.254.*" -and
        $_.InterfaceAlias -notmatch "Loopback|vEthernet|WSL|Hyper-V"
    } |
    Select-Object -First 1 -ExpandProperty IPAddress)

if (-not $LanIp) {
    $LanIp = "localhost"
}

Write-Host "[2/4] Starting FastAPI Backend on http://0.0.0.0:8000 ..." -ForegroundColor Green
Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000" `
    -WorkingDirectory $RootDir

Write-Host "[3/4] Starting Next.js PWA Frontend on http://0.0.0.0:3000 ..." -ForegroundColor Green
$NextBuildId = Join-Path $RootDir "frontend\.next\BUILD_ID"
if (-not (Test-Path $NextBuildId)) {
    Write-Host "      Production build not found; building frontend first..." -ForegroundColor Yellow
    & npm.cmd --prefix frontend run build
}
Start-Process -FilePath "npm.cmd" `
    -ArgumentList "--prefix", "frontend", "run", "start", "--", "-H", "0.0.0.0", "-p", "3000" `
    -WorkingDirectory $RootDir

Start-Sleep -Seconds 3

Write-Host ""
Write-Host "  Desktop URL : http://localhost:3000" -ForegroundColor White
Write-Host "  Mobile PWA  : http://${LanIp}:3000" -ForegroundColor Cyan
Write-Host "  API Docs    : http://localhost:8000/docs" -ForegroundColor White
Write-Host ""
Write-Host "[4/4] Opening http://localhost:3000 in your default browser..." -ForegroundColor Green
Start-Process "http://localhost:3000"
