# Build the Windows app into windows\dist\better-posture\ (PowerShell).
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1
$ErrorActionPreference = "Stop"
$win = $PSScriptRoot
$venv = Join-Path $win ".venv"

# $ErrorActionPreference doesn't cover native commands; check each exit code.
function Invoke-Native([string]$what, [scriptblock]$cmd) {
  & $cmd
  if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" }
}

if (-not (Test-Path $venv)) { Invoke-Native "Creating the venv" { py -3 -m venv $venv } }
$py = Join-Path $venv "Scripts\python.exe"
# Also for a reused venv: onnxruntime 1.32 (the telemetry floor) needs 3.11+.
& $py -c "import sys; sys.exit(sys.version_info < (3, 11))"
if ($LASTEXITCODE -ne 0) { throw "$venv uses Python < 3.11; delete it and install Python 3.11+ (py -3.11)" }
Invoke-Native "Upgrading pip" { & $py -m pip install --upgrade pip }
Invoke-Native "Installing dependencies" { & $py -m pip install -r (Join-Path $win "requirements.txt") "pyinstaller>=6.6" }
Invoke-Native "PyInstaller" { & $py -m PyInstaller --noconfirm --clean --distpath (Join-Path $win "dist") --workpath (Join-Path $win "build") (Join-Path $win "better-posture.spec") }
$exe = Join-Path $win "dist\better-posture\better-posture.exe"
$reply = & $exe --worker --check-deps | Out-String
if ($LASTEXITCODE -ne 0 -or $reply -notmatch '"ok":\s*true') { throw "Bundled worker check failed: $reply" }
Write-Host "Worker: $($reply.Trim())"
Write-Host "Built: $exe"
