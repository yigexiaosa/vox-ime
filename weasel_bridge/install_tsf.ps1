[CmdletBinding()]
param(
    [Parameter(Mandatory, ParameterSetName='Install')][switch]$Install,
    [Parameter(Mandatory, ParameterSetName='Rollback')][switch]$Rollback,
    [string]$WeaselDir = 'C:\Program Files (x86)\Rime\weasel-0.18.0'
)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) -or ![Environment]::Is64BitProcess) {
    throw 'Run in a 64-bit Administrator PowerShell to install or restore the registered Weasel files.'
}
if (!$Install -and !$Rollback) { throw 'Specify -Install or -Rollback.' }
$output = Join-Path (Split-Path $PSScriptRoot -Parent) 'downloads\weasel\output'
$stamp = Get-Date -Format 'yyyyMMddHHmmssfff'
$targets = [ordered]@{
    (Join-Path $WeaselDir 'weaselx64.dll') = 'weaselx64.dll'
    (Join-Path $WeaselDir 'weasel.dll') = 'weasel.dll'
    "$env:SystemRoot\System32\weasel.dll" = 'weaselx64.dll'
    "$env:SystemRoot\SysWOW64\weasel.dll" = 'weasel.dll'
}
$files = foreach ($current in $targets.Keys) {
    $name = $targets[$current]
    $backup = "$current.orig"
    $source = if ($Rollback) { $backup } else { Join-Path $output $name }
    foreach ($path in $source,$current) {
        $item = Get-Item -LiteralPath $path
        if ($item.LinkType -or !$item.Length) { throw "Unexpected DLL: $path" }
    }
    foreach ($path in $source,$current) {
        $info = [Diagnostics.FileVersionInfo]::GetVersionInfo($path)
        if ($info.FileMajorPart -ne 0 -or $info.FileMinorPart -ne 18 -or $info.FileBuildPart -ne 0) { throw "Unexpected version: $path" }
        $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($path))
        try {
            $reader.BaseStream.Position = 0x3c
            $reader.BaseStream.Position = $reader.ReadUInt32()
            $machine = if ($name -eq 'weaselx64.dll') { 0x8664 } else { 0x14c }
            if ($reader.ReadUInt32() -ne 0x4550 -or $reader.ReadUInt16() -ne $machine) { throw "Wrong architecture: $path" }
        } finally { $reader.Dispose() }
    }
    [pscustomobject]@{ Current=$current; Backup=$backup; Source=$source; Hash=(Get-FileHash -LiteralPath $source).Hash
        Previous=(Get-FileHash -LiteralPath $current).Hash; Old="$current.old.$stamp"; Staged="$current.new.$stamp" }
}
$changed = [Collections.Generic.Stack[object]]::new()
try {
    foreach ($file in $files) {
        if ($Install -and !(Test-Path -LiteralPath $file.Backup)) {
            if ($file.Hash -eq $file.Previous) { throw 'Current file already matches build but original backup is missing.' }
            [IO.File]::Copy($file.Current, $file.Backup, $false)
            if ((Get-FileHash -LiteralPath $file.Backup).Hash -ne $file.Previous) { throw 'Backup verification failed.' }
        }
        if ((Get-Item -LiteralPath $file.Backup).LinkType) { throw 'Cannot use a linked backup.' }
        [IO.File]::Copy($file.Source, $file.Staged, $false)
        if ((Get-FileHash -LiteralPath $file.Staged).Hash -ne $file.Hash) { throw 'Staging verification failed.' }
    }
    foreach ($file in $files) {
        if ($file.Hash -eq $file.Previous) { continue }
        if ((Get-FileHash -LiteralPath $file.Current).Hash -ne $file.Previous) { throw 'Installed version changed during staging.' }
        [IO.File]::Move($file.Current, $file.Old)
        $changed.Push($file)
        [IO.File]::Move($file.Staged, $file.Current)
        if ((Get-FileHash -LiteralPath $file.Current).Hash -ne $file.Hash) { throw 'Installed hash mismatch.' }
        Write-Output "Verified $($file.Current) $($file.Hash)"
    }
} catch {
    while ($changed.Count) {
        $file = $changed.Pop()
        try {
            if (Test-Path -LiteralPath $file.Current) { [IO.File]::Move($file.Current, "$($file.Current).failed.$stamp") }
            [IO.File]::Move($file.Old, $file.Current)
        } catch { Write-Warning "Restore $($file.Old) to $($file.Current): $_" }
    }
    throw
} finally {
    foreach ($file in $files) { Remove-Item -LiteralPath $file.Staged -ErrorAction SilentlyContinue }
}
foreach ($file in $files) {
    Get-ChildItem -LiteralPath (Split-Path $file.Current -Parent) -File -Filter "$(Split-Path $file.Current -Leaf).old.*" |
        Where-Object { !$_.LinkType -and $_.Name -match '\.old\.\d{17}$' } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -ErrorAction SilentlyContinue }
}
