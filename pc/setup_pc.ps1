[CmdletBinding()]
param(
    [switch]$SkipModels,
    [Parameter(ParameterSetName='Install')][switch]$InstallAutostart,
    [Parameter(ParameterSetName='Remove')][switch]$RemoveAutostart,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('Startup')) 'VoxIME.lnk'
if ($RemoveAutostart) {
    if (Test-Path -LiteralPath $shortcutPath) { Remove-Item -LiteralPath $shortcutPath }
    $pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if ((Test-Path $pythonExe) -and (Test-Path (Join-Path $PSScriptRoot 'config.json'))) {
        Push-Location $PSScriptRoot
        try {
            & $pythonExe -c 'from voice_pc.config import Settings, ROOT; from voice_pc.config_store import save_config_bundle; s=Settings(); s.app.ui.autostart=False; save_config_bundle(ROOT,s.app,s.secrets)'
            if ($LASTEXITCODE) { throw 'Could not update autostart setting.' }
        } finally { Pop-Location }
    }
    return
}
$interpreter = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$windowless = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (!(Test-Path -LiteralPath $interpreter)) {
    & $Python -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE) { throw 'Could not create the virtual environment. Install Python 3.12 x64.' }
}
& $interpreter -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE) { throw 'Could not install Windows dependencies.' }
if (!$SkipModels) {
    & $interpreter (Join-Path $PSScriptRoot 'scripts/download_models.py')
    if ($LASTEXITCODE) { throw 'SenseVoice download failed. Check connectivity and rerun setup.' }
}
if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot '.env'))) {
    foreach ($name in 'config', 'secrets') {
        $target = Join-Path $PSScriptRoot "$name.json"
        if (!(Test-Path -LiteralPath $target)) {
            [IO.File]::Copy((Join-Path $PSScriptRoot "$name.example.json"), $target, $false)
        }
    }
}
Push-Location $PSScriptRoot
try {
    & $interpreter -c 'from voice_pc.config import Settings; Settings()'
    if ($LASTEXITCODE) { throw 'Could not initialize VoxIME configuration.' }
} finally { Pop-Location }
if ($InstallAutostart) {
    if (!(Test-Path -LiteralPath $windowless)) { throw 'Missing pythonw.exe' }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $windowless
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Arguments = '-m voice_pc.main'
    $shortcut.Save()
    Push-Location $PSScriptRoot
    try {
        & $interpreter -c 'from voice_pc.config import Settings, ROOT; from voice_pc.config_store import save_config_bundle; s=Settings(); s.app.ui.autostart=True; save_config_bundle(ROOT,s.app,s.secrets)'
        if ($LASTEXITCODE) { throw 'Could not update autostart setting.' }
    } finally { Pop-Location }
}
Write-Output 'Setup complete. Start VoxIME with .\pc\run_pc.ps1'
