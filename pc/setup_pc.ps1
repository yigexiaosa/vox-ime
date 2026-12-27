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
$config = Join-Path $PSScriptRoot '.env'
if (!(Test-Path -LiteralPath $config)) {
    [IO.File]::Copy((Join-Path $PSScriptRoot '.env.example'), $config, $false)
}
if ($InstallAutostart) {
    if (!(Test-Path -LiteralPath $windowless)) { throw 'Missing pythonw.exe' }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $windowless
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Arguments = '-m voice_pc.main'
    $shortcut.Save()
}
Write-Output 'Setup complete. Start VoxIME with .\pc\run_pc.ps1'
