[CmdletBinding()]
param([string]$SdkVersion = '10.0.26100.0')

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$source = Join-Path $root 'downloads\weasel'
$boost = Join-Path $root 'downloads\boost_1_84_0'
$patch = Join-Path $PSScriptRoot 'weasel_tsf.patch'
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products '*' -version '[17.0,18.0)' -requires Microsoft.VisualStudio.Component.VC.ATL -property installationPath
if (!$vs) { throw 'VS 2022 with Desktop C++ and ATL is required.' }
$dev = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
$vcVersion = (Get-Content "$vs\VC\Auxiliary\Build\Microsoft.VCToolsVersion.default.txt" -Raw).Trim()
$dump = Join-Path $vs "VC\Tools\MSVC\$vcVersion\bin\Hostx64\x64\dumpbin.exe"
if ((git -C $source rev-parse HEAD) -ne '4a21139c6cbd7157da36e404369e9ab596b931e6') {
    throw 'Expected rime/weasel 0.18.0 in downloads/weasel.'
}
foreach ($bits in '64','32') {
    foreach ($lib in 'serialization','wserialization','thread','chrono') {
        if (!(Test-Path "$boost\stage\lib\libboost_$lib-vc143-mt-s-x$bits-1_84.lib")) {
            throw "Missing Boost 1.84 static Release library $lib ($bits-bit)"
        }
    }
}
git -C $source apply --reverse --check --quiet $patch
if ($LASTEXITCODE) {
    git -C $source apply --check $patch
    if (!$LASTEXITCODE) { git -C $source apply $patch }
    if ($LASTEXITCODE) { throw 'Upstream files do not match the bridge patch.' }
}
Copy-Item "$PSScriptRoot\VoiceBridge.h","$PSScriptRoot\VoiceBridge.cpp" -Destination "$source\WeaselTSF"
Copy-Item "$PSScriptRoot\afxres.h" -Destination "$source\include"
$properties = Get-Content "$source\weasel.props.template" -Raw
$values = @{
    '$BOOST_ROOT' = '$(SolutionDir)..\boost_1_84_0'
    '$PLATFORM_TOOLSET' = 'v143'
    '$VERSION_MAJOR' = '0'
    '$VERSION_MINOR' = '18'
    '$VERSION_PATCH' = '0'
    '$PRODUCT_VERSION' = '0.18.0.0'
    '$FILE_VERSION' = '0.18.0.0'
}
foreach ($key in $values.Keys) { $properties = $properties.Replace($key, $values[$key]) }
[IO.File]::WriteAllText("$source\weasel.props", $properties, [Text.UTF8Encoding]::new($true))

# Boost.Build and some resource tools misinterpret non-ASCII working directories.
$letter = 'W','X','Y','Z','V','U','T' | Where-Object {
    "${_}:\" -notin [IO.DriveInfo]::GetDrives().Name -and !(Get-PSDrive -Name $_ -ErrorAction SilentlyContinue)
} | Select-Object -First 1
if (!$letter) { throw 'No free build drive' }
$drive = "${letter}:"
$mapped = $false
try {
    subst.exe $drive $root
    if ($LASTEXITCODE) { throw 'Cannot map the build directory' }
    $mapped = $true
    $solution = "$drive\downloads\weasel\"
    foreach ($platform in 'x64','Win32') {
        $command = "call `"$dev`" -no_logo -host_arch=x64 -arch=x64 && cd /d $solution && MSBuild.exe WeaselTSF\WeaselTSF.vcxproj /m /t:Build /p:Configuration=Release /p:Platform=$platform /p:SolutionDir=$solution /p:WindowsTargetPlatformVersion=$SdkVersion /nologo /v:minimal /clp:Summary"
        cmd.exe /d /c $command
        if ($LASTEXITCODE) { throw "MSBuild failed for $platform" }
        $name, $machine = if ($platform -eq 'x64') { 'weaselx64.dll','8664' } else { 'weasel.dll','14C' }
        $dll = Get-Item "$source\output\$name"
        $headers = & $dump /headers $dll.FullName
        if ($LASTEXITCODE -or !($headers -match "^\s*$machine machine") -or !($headers -match '^\s*DLL$')) { throw "Invalid PE: $name" }
        $exports = & $dump /exports $dll.FullName
        foreach ($entry in 'DllGetClassObject','DllCanUnloadNow','DllRegisterServer','DllUnregisterServer') {
            if (!($exports -match "\b$entry\b")) { throw "Missing $entry in $name" }
        }
        Write-Output "Verified $name ($platform), $($dll.Length) bytes, all COM exports"
    }
} finally {
    if ($mapped) { subst.exe $drive /D }
}
