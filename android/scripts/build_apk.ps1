[CmdletBinding()]
param(
    [string]$Jdk = $env:JAVA_HOME,
    [string]$Sdk = $env:ANDROID_HOME,
    [string]$Python = '',
    [string]$KeystorePath = 'tools/signing/voxime.jks',
    [string]$KeystorePassFile = 'tools/signing/keystore.pass',
    [string]$KeyAlias = 'voxime',
    [string]$ExpectedCertSha256 = '',
    [switch]$TestOnly,
    [switch]$Unsigned
)
$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$previousJavaHome = $env:JAVA_HOME
$previousPassword = $env:VOXIME_BUILD_PASSWORD
Push-Location $root
try {
    if (!$Jdk) { $Jdk = Split-Path (Split-Path (Get-Command javac).Source) }
    $env:JAVA_HOME = $Jdk
    if (!$Sdk) { $Sdk = $env:ANDROID_SDK_ROOT }
    if (!$Sdk -and $env:LOCALAPPDATA) { $Sdk = Join-Path $env:LOCALAPPDATA 'Android/Sdk' }
    if (!$Python) {
        $Python = if (Test-Path 'hub/.venv/Scripts/python.exe') { 'hub/.venv/Scripts/python.exe' } else { 'python' }
    }
    $options = @('android/scripts/build_apk.py')
    if ($TestOnly) { $options += '--test-only' }
    else {
        if ($Sdk) { $options += @('--sdk', $Sdk) }
        if ($Unsigned) { $options += '--unsigned' }
        else {
            $env:VOXIME_BUILD_PASSWORD = (Get-Content -LiteralPath $KeystorePassFile -Raw).Trim()
            $options += @('--keystore', $KeystorePath, '--keystore-pass-env', 'VOXIME_BUILD_PASSWORD', '--alias', $KeyAlias)
            if ($ExpectedCertSha256) { $options += @('--expected-cert-sha256', $ExpectedCertSha256) }
        }
    }
    & $Python @options
    if ($LASTEXITCODE -ne 0) { throw "Android build exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
    $env:JAVA_HOME = $previousJavaHome
    $env:VOXIME_BUILD_PASSWORD = $previousPassword
}
