[CmdletBinding()]
param(
    [Parameter(Mandatory)][string[]]$InputApks,
    [string]$OutputDir = "$PSScriptRoot/../../downloads/android/self-signed",
    [string]$KeystorePath = "$PSScriptRoot/../../tools/signing/voxime.jks",
    [string]$PasswordFile = "$PSScriptRoot/../../tools/signing/keystore.pass",
    [string]$Alias = 'voxime',
    [string]$ExpectedSourceCertSha256 = ''
)

$ErrorActionPreference = 'Stop'
$buildTools = Get-ChildItem "$env:LOCALAPPDATA/Android/Sdk/build-tools" -Directory |
    Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' -and (Test-Path "$($_.FullName)/apksigner.bat") } |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (-not $buildTools) { throw 'Android SDK apksigner not found.' }
$signer = Join-Path $buildTools.FullName 'apksigner.bat'
$keytool = (Get-Command keytool.exe).Source
$KeystorePath = [IO.Path]::GetFullPath($KeystorePath, $PWD.Path)
$PasswordFile = [IO.Path]::GetFullPath($PasswordFile, $PWD.Path)
$OutputDir = [IO.Path]::GetFullPath($OutputDir, $PWD.Path)

function Get-ApkCertificateDigest([string]$Path) {
    $output = & $signer verify --print-certs $Path
    if ($LASTEXITCODE -ne 0) { throw "APK verification failed: $Path" }
    $digests = @($output | Select-String '^Signer #\d+ certificate SHA-256 digest: ([a-fA-F0-9]{64})\s*$')
    if ($digests.Count -ne 1) { throw "Expected one signing certificate: $Path" }
    return $digests[0].Matches[0].Groups[1].Value
}

function Protect-SigningFile([string]$Path) {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $Path /inheritance:r /grant:r "*${sid}:F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Cannot secure signing file: $Path" }
}

$inputs = foreach ($path in $InputApks) {
    $file = Get-Item -LiteralPath $path
    if ($file.Extension -ne '.apk') { throw "Expected APK: $path" }
    if ($ExpectedSourceCertSha256 -and (Get-ApkCertificateDigest $file.FullName) -ne $ExpectedSourceCertSha256) {
        throw "Unexpected source certificate: $($file.Name)"
    }
    $file
}
if (-not $inputs) { throw 'Provide at least one APK.' }
[IO.Directory]::CreateDirectory($OutputDir) | Out-Null
try {
    if (-not (Test-Path -LiteralPath $KeystorePath)) {
        if (Test-Path -LiteralPath $PasswordFile) { throw 'Password file already exists. Restore its matching keystore first.' }
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($KeystorePath)) | Out-Null
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($PasswordFile)) | Out-Null
        New-Item -ItemType File -Path $PasswordFile | Out-Null
        Protect-SigningFile $PasswordFile
        $random = [Security.Cryptography.RandomNumberGenerator]::GetBytes(24)
        $env:CROSS_IME_KS_PASS = [Convert]::ToBase64String($random).Replace('+', '-').Replace('/', '_')
        [IO.File]::WriteAllText($PasswordFile, $env:CROSS_IME_KS_PASS, [Text.UTF8Encoding]::new($false))
        & $keytool -genkeypair -noprompt -keystore $KeystorePath -storetype PKCS12 -alias $Alias `
            -keyalg RSA -keysize 2048 -validity 10000 -dname 'CN=VoxIME Local, OU=Local, O=VoxIME, L=Local, ST=Local, C=CN' `
            -storepass:env CROSS_IME_KS_PASS 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Failed to create personal signing key.' }
        Protect-SigningFile $KeystorePath
    }
    $env:CROSS_IME_KS_PASS = [IO.File]::ReadAllText($PasswordFile).Trim()
    $personalDigest = $null
    foreach ($file in $inputs) {
        $outputName = "$($file.BaseName)-selfsigned.apk"
        $destination = Join-Path $OutputDir $outputName
        & $signer sign --ks $KeystorePath --ks-key-alias $Alias --ks-pass env:CROSS_IME_KS_PASS `
            --in $file.FullName --out $destination
        if ($LASTEXITCODE -ne 0) { throw "Failed to sign $($file.Name)" }
        $digest = Get-ApkCertificateDigest $destination
        if ($personalDigest -and $digest -ne $personalDigest) { throw 'Output APK signing certificates differ.' }
        $personalDigest = $digest
        Write-Output $outputName
    }
    Write-Output "Personal certificate SHA-256: $personalDigest"
} finally {
    Remove-Item Env:CROSS_IME_KS_PASS -ErrorAction SilentlyContinue
}
