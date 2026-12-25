param(
    [string]$Source = "D:\backup\github\FullDestruc_Tool\addon",
    [string]$Destination = "C:\Users\saetanpee\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons\FullDestruc_Tool"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $Source)) {
    Write-Error "Source folder not found: $Source"
    exit 1
}

if (-not (Test-Path $Destination)) {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
}

# Copy addon source to Blender 5.2 addons folder, excluding dev/build artifacts.
# NOTE: no /MIR — the installed folder may hold extra files (bin/*.dll, locally
# developed modules) that are not part of this repo; mirroring would delete them.
robocopy $Source $Destination /E `
    /XD "__pycache__" ".git" "rust_engine" "target" "logs" `
    /XF "*.pyc" "*.pyo" "*.pdb" "*.rlib" "*.dll.old_*" "*.blend1" `
    /NFL /NDL /NJH /NJS | Out-Null

# Robocopy exit codes 0-7 indicate success
if ($LASTEXITCODE -gt 7) {
    Write-Error "Sync failed with robocopy exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

# Remove any legacy rust_engine folder previously copied inside the installed addon directory
$LegacyRust = Join-Path $Destination "rust_engine"
if (Test-Path -LiteralPath $LegacyRust) {
    Remove-Item -LiteralPath $LegacyRust -Recurse -Force
    Write-Host "[OK] Removed legacy rust_engine from $Destination" -ForegroundColor Yellow
}

Write-Host "[OK] Synced FullDestruc_Tool -> $Destination" -ForegroundColor Green
exit 0
