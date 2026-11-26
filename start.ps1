$ErrorActionPreference = 'Stop'
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir
if (-not (Test-Path '.venv\Scripts\python.exe')) {
    throw 'Virtual environment not found. Follow the installation steps in README.md first.'
}
if (-not (Test-Path '.env')) {
    Copy-Item '.env.example' '.env'
    Write-Host 'Created .env from .env.example. Review its settings, then run start.ps1 again.' -ForegroundColor Yellow
    exit 1
}
& '.venv\Scripts\python.exe' 'app.py'
