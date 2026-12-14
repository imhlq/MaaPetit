#requires -Version 7.4
# Run inside a portable MaaPetit development checkout. Never replace MaaPetit.exe.
param([switch]$ClientOnly, [switch]$StageOnly)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/..").Path
if (!(Test-Path "$root/python/python.exe")) { throw 'Missing portable Python runtime' }
if ($StageOnly) {
    & "$PSScriptRoot/memory-doctor.ps1"
    return
}
Push-Location "$root/client"
try {
    node node_modules/typescript/bin/tsc
    if ($LASTEXITCODE) { throw 'TypeScript failed' }
    node node_modules/vite/bin/vite.js build
    if ($LASTEXITCODE) { throw 'Vite failed' }
    cargo build --manifest-path src-tauri/Cargo.toml --features tauri/custom-protocol --locked --release
    if ($LASTEXITCODE) { throw 'Desktop build failed' }
    $binary = 'src-tauri/target/release/mxu.exe'
    $target = "$root/MaaPetit.Memory.exe"
    Copy-Item -LiteralPath $binary -Destination $target
    if ((Get-FileHash $binary).Hash -ne (Get-FileHash $target).Hash) { throw 'Desktop hash mismatch' }
} finally { Pop-Location }
