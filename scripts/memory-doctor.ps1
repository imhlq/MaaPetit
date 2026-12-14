#requires -Version 7.4
# Local checks only. No upstream requests, no desktop automation or game writes.
param([switch]$Live, [switch]$Regression, [int]$Samples = 1)
$ErrorActionPreference = 'Stop'
$timer = [Diagnostics.Stopwatch]::StartNew()
Push-Location "$PSScriptRoot/.."
try {
    $result = & ./python/python.exe -I -B -X utf8 scripts/memory-client.py status
    if ($LASTEXITCODE) { throw 'Desktop client unavailable' }
    $status = $result | ConvertFrom-Json
    if ($status.ready) {
        Write-Output "PetitRadar $($status.version) / API $($status.protocol)"
    } elseif ($status.reason -eq 'missing' -and !$Live) {
        Write-Output 'MaaPetit standard mode (optional service absent)'
    } else {
        throw "PetitRadar unavailable ($($status.reason))"
    }
    if ($Regression) {
        & ./.venv/Scripts/python.exe -m pytest -q tests/test_memory_reader.py
        if ($LASTEXITCODE) { throw 'Adapter regression failed' }
        Push-Location client
        try {
            node node_modules/vitest/vitest.mjs run radarStore memoryCollection memoryPublish petitMemory aggregatorDraft --maxWorkers=4
            if ($LASTEXITCODE) { throw 'UI regression failed' }
        } finally { Pop-Location }
    }
    if ($Live) {
        & ./python/python.exe -I -B scripts/memory-benchmark.py $Samples
        if ($LASTEXITCODE) { throw 'Live verification failed' }
    }
    Write-Output "PASS $($timer.ElapsedMilliseconds) ms"
} finally { Pop-Location }
