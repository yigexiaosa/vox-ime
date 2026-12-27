[CmdletBinding()]
param(
    [string]$Model = '',
    [ValidatePattern('\A[A-Za-z0-9_-]{1,32}\z')][string]$DeviceId = 'android_phone',
    [switch]$PrepareOnly,
    [switch]$IncludeNetBird,
    [switch]$IncludeClipboard
)

$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$adb = Join-Path $root 'tools\platform-tools\adb.exe'
$packages = @(
    'self-signed/org.fcitx.fcitx5.android-0.1.3-0-g048f581c-arm64-v8a-release-selfsigned.apk'
    'self-signed/org.fcitx.fcitx5.android.plugin.rime-0.1.3-0-g048f581c-arm64-v8a-release-selfsigned.apk'
)
if ($IncludeClipboard) {
    $packages += 'self-signed/fcitx5-syncclipboard-v0.1.3-app-release-selfsigned.apk'
}

function Get-AndroidSignerDigest([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing APK: $Path" }
    $output = & $signer verify --print-certs $Path
    if ($LASTEXITCODE -ne 0) { throw "Invalid APK signature: $Path" }
    $digests = @($output | Select-String '^Signer #\d+ certificate SHA-256 digest: ([a-fA-F0-9]{64})\s*$')
    if ($digests.Count -ne 1) { throw "Expected one signing certificate: $Path" }
    return $digests[0].Matches[0].Groups[1].Value
}

function Invoke-DeviceAdb {
    & $adb -s $serial @args
    if ($LASTEXITCODE -ne 0) { throw 'ADB command failed. Check USB installation confirmation.' }
}

function Install-DevicePackage([string]$Apk) {
    $startInfo = [System.Diagnostics.ProcessStartInfo]::new($adb)
    $startInfo.WorkingDirectory = $root
    $startInfo.UseShellExecute = $false
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    foreach ($arg in '-s', $serial, 'install', '-r', "downloads/android/$Apk") {
        $startInfo.ArgumentList.Add($arg)
    }
    Write-Output "Installing $Apk"
    $process = [System.Diagnostics.Process]::Start($startInfo)
    try {
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(60000)) {
            $process.Kill()
            throw "ADB timed out for $Apk. Check the installation prompt and package status on the device."
        }
        $result = ($stdout.Result + $stderr.Result).Replace($serial, '[device]').Trim()
        if ($process.ExitCode -ne 0 -or $result -notmatch '(?m)^Success\s*$') {
            throw "Installation stopped for $Apk. $result"
        }
        Write-Output $result
    } finally {
        $process.Dispose()
    }
}

Push-Location $root
try {
    $buildTools = Get-ChildItem "$env:LOCALAPPDATA/Android/Sdk/build-tools" -Directory |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' -and (Test-Path "$($_.FullName)/apksigner.bat") } |
        Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
    if (-not $buildTools) { throw 'Android SDK apksigner not found.' }
    $signer = Join-Path $buildTools.FullName 'apksigner.bat'
    $personalDigest = $null
    foreach ($apk in $packages) {
        $digest = Get-AndroidSignerDigest "downloads/android/$apk"
        if ($personalDigest -and $digest -ne $personalDigest) { throw "Fcitx5 certificate mismatch: $apk" }
        $personalDigest = $digest
    }
    Write-Output "Fcitx5 certificate SHA-256: $personalDigest"
    if ($IncludeNetBird) {
        $netbird = 'netbird-v0.6.5.apk'
        $expectedHash = '4D72832F01531E9E93E6D116FA4F83E3440E85CAFB46FCD9DCA0D6B292A2ED92'
        if ((Get-FileHash "downloads/android/$netbird" -Algorithm SHA256).Hash -ne $expectedHash) {
            throw 'Unexpected NetBird checksum.'
        }
        $packages += $netbird
    }
    $source = 'downloads/rime-ice'
    $stage = "downloads/rime-ice-$DeviceId"
    foreach ($required in 'cn_dicts','en_dicts','lua','opencc','rime_ice.dict.yaml','rime_ice.schema.yaml','default.yaml') {
        if (-not (Test-Path "$source/$required")) { throw "Missing Rime Ice data: $required" }
    }
    if (Test-Path $stage) {
        $existing = Get-Item $stage -Force
        if ($existing.LinkType -or -not (Test-Path "$stage/.phase2-bundle")) { throw 'Refusing to replace an unrelated staging folder.' }
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
    New-Item -ItemType Directory $stage | Out-Null
    New-Item -ItemType File "$stage/.phase2-bundle" | Out-Null
    Get-ChildItem $source | Where-Object {
        $_.Name -in 'cn_dicts','en_dicts','opencc','lua','custom_phrase.txt' -or
        ($_.Extension -eq '.yaml' -and $_.Name -notin 'recipe.yaml','weasel.yaml','squirrel.yaml')
    } | Copy-Item -Destination $stage -Recurse
    Copy-Item rime/default.custom.yaml $stage
    Set-Content -LiteralPath "$stage/installation.yaml" -Value "installation_id: '$DeviceId'" -Encoding utf8NoBOM
    Write-Output "APK verification passed. Rime Ice bundle ready in $stage."
    if ($PrepareOnly) { return }

    $devices = @(& $adb devices | Select-Object -Skip 1 | Where-Object { $_.Trim() })
    if ($LASTEXITCODE -ne 0 -or $devices.Count -ne 1 -or $devices[0] -notmatch '^\S+\s+device$') {
        throw 'Connect only the authorized device and allow USB debugging.'
    }
    $serial = ($devices[0] -split '\s+')[0]
    $connectedModel = (Invoke-DeviceAdb shell getprop ro.product.model).Trim()
    $abi = (Invoke-DeviceAdb shell getprop ro.product.cpu.abi).Trim()
    if (($Model -and $connectedModel -ne $Model) -or $abi -ne 'arm64-v8a') { throw "Expected $Model arm64-v8a, got $connectedModel $abi." }
    $remote = "/sdcard/Download/rime-ice-$DeviceId"
    $exists = Invoke-DeviceAdb shell "if [ -e $remote ]; then echo present; else echo absent; fi"
    if ($exists -eq 'absent') {
        Invoke-DeviceAdb push $stage '/sdcard/Download/'
    } else {
        Write-Output 'Keeping existing download directory unchanged.'
    }
    $requiredFiles = 'rime_ice.schema.yaml','rime_ice.dict.yaml','installation.yaml','default.custom.yaml','cn_dicts/base.dict.yaml'
    foreach ($file in $requiredFiles) {
        $expected = (Get-FileHash "$stage/$file" -Algorithm SHA256).Hash
        $actual = Invoke-DeviceAdb shell sha256sum "$remote/$file"
        if (($actual -split '\s+')[0] -ne $expected) { throw "Unexpected content in $remote/$file. Kept the existing folder." }
    }
    Write-Output 'Rime Ice schema, device configuration and core dictionary verified on device.'
    foreach ($apk in $packages) {
        Install-DevicePackage $apk
    }
    Write-Output "Enable Fcitx5 and Rime. Import Download/rime-ice-$DeviceId into the Rime user directory, then deploy."
    if ($IncludeNetBird) { Write-Output 'Sign in to NetBird and connect to the private network.' }
} finally {
    Pop-Location
}
