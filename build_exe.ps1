$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$TargetExe = Join-Path $ProjectDir "PDF-Batch-Commenter.exe"
$SpecFile = Join-Path $ProjectDir "PDF-Batch-Commenter.spec"
$BuildDir = Join-Path $ProjectDir "_build_tmp"
$DistDir = Join-Path $ProjectDir "_dist_tmp"

if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
if (Test-Path $DistDir) { Remove-Item -Recurse -Force $DistDir }

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --distpath $DistDir `
    --workpath $BuildDir `
    $SpecFile

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed (exit code: $LASTEXITCODE)."
}

$BuiltExe = Join-Path $DistDir "PDF-Batch-Commenter.exe"
Copy-Item -Force $BuiltExe $TargetExe

Remove-Item -Recurse -Force $BuildDir -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $DistDir -ErrorAction SilentlyContinue

$sizeMB = [math]::Round((Get-Item $TargetExe).Length / 1MB, 1)
Write-Host "Ready: $TargetExe ($sizeMB MB)"
