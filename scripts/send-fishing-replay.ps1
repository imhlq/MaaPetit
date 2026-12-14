param([switch]$Check)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$replayDir = Join-Path $projectRoot 'replays/fishing'
$localTelegramPath = Join-Path $projectRoot 'config/telegram_desktop_path.txt'
$telegramPaths = @(
    $(if (Test-Path -LiteralPath $localTelegramPath -PathType Leaf) {
        (Get-Content -LiteralPath $localTelegramPath -Raw).Trim()
    })
    (Join-Path $env:APPDATA 'Telegram Desktop/Telegram.exe')
    (Join-Path $env:LOCALAPPDATA 'Telegram Desktop/Telegram.exe')
    (Get-Command Telegram.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
)
$uninstallPaths = @(
    'HKCU:/Software/Microsoft/Windows/CurrentVersion/Uninstall/*'
    'HKLM:/Software/Microsoft/Windows/CurrentVersion/Uninstall/*'
    'HKLM:/Software/WOW6432Node/Microsoft/Windows/CurrentVersion/Uninstall/*'
)
foreach ($app in (Get-ItemProperty -Path $uninstallPaths -ErrorAction SilentlyContinue)) {
    if ($app.DisplayName -like 'Telegram Desktop*') {
        if ($app.InstallLocation) {
            $telegramPaths += Join-Path $app.InstallLocation 'Telegram.exe'
        }
        if ($app.DisplayIcon -match '^"?(.+[\\/]Telegram\.exe)"?(?:,-?\d+)?$') {
            $telegramPaths += $Matches[1]
        }
    }
}
$telegram = $telegramPaths | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
    Select-Object -First 1
if ($Check) {
    if (-not $telegram) { throw 'Telegram Desktop was not found.' }
    Write-Output $telegram
    return
}

Add-Type -AssemblyName System.Windows.Forms
if (-not (Test-Path -LiteralPath $replayDir -PathType Container)) {
    [void][System.Windows.Forms.MessageBox]::Show('No fishing replays have been saved yet.', 'MaaPetit')
    return
}
if (-not $telegram) {
    $appDialog = New-Object System.Windows.Forms.OpenFileDialog
    try {
        $appDialog.Title = 'Select your existing Telegram Desktop executable'
        $appDialog.Filter = 'Telegram Desktop (Telegram.exe)|Telegram.exe'
        if ($appDialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $telegram = $appDialog.FileName
        New-Item -ItemType Directory -Path (Split-Path -Parent $localTelegramPath) -Force | Out-Null
        Set-Content -LiteralPath $localTelegramPath -Value $telegram -Encoding utf8
    } finally {
        $appDialog.Dispose()
    }
}
$clipDialog = New-Object System.Windows.Forms.OpenFileDialog
try {
    $clipDialog.Title = 'Choose a fishing replay to share in Telegram'
    $clipDialog.InitialDirectory = $replayDir
    $clipDialog.Filter = 'Fishing replays (*.mp4;*.avi)|*.mp4;*.avi'
    if ($clipDialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return }
    $clip = $clipDialog.FileName
    if ((Split-Path -Parent $clip) -ne $replayDir -or $clip -match '\.partial\.(avi|mp4)$') {
        [void][System.Windows.Forms.MessageBox]::Show('Choose a completed replay from the fishing replay folder.', 'MaaPetit')
        return
    }
    Start-Process -FilePath $telegram -ArgumentList @('-sendpath', ('"{0}"' -f $clip))
} finally {
    $clipDialog.Dispose()
}
