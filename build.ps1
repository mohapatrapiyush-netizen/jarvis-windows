# Sets up Jarvis in .venv next to this file and, with -Exe, builds dist\Jarvis\Jarvis.exe.
#   powershell -ExecutionPolicy Bypass -File build.ps1          # install / update
#   powershell -ExecutionPolicy Bypass -File build.ps1 -Exe     # also build the standalone app
param([switch]$Exe)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = $null
foreach ($v in @("3.12", "3.11", "3.13")) {
    try { $p = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null); if ($LASTEXITCODE -eq 0 -and $p) { $py = $p.Trim(); break } } catch {}
}
if (-not $py) { $py = (Get-Command python -ErrorAction Stop).Source }
Write-Host "Using Python: $py"

if (-not (Test-Path .venv\Scripts\python.exe)) { & $py -m venv .venv }
& .venv\Scripts\python.exe -m pip install --upgrade pip --quiet
& .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

if ($Exe) {
    & .venv\Scripts\python.exe -m pip install pyinstaller --quiet
    & .venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name Jarvis `
        --collect-all faster_whisper --collect-all ctranslate2 --collect-data tokenizers `
        --collect-all edge_tts --collect-data certifi `
        --hidden-import pystray._win32 --hidden-import keyring.backends.Windows `
        jarvis_launcher.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
    Write-Host "Built dist\Jarvis\Jarvis.exe"
}
Write-Host "Done. Start Jarvis with run.bat"
