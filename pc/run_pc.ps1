param(
    [switch]$Console,
    [Parameter(ValueFromRemainingArguments)]
    [string[]]$ExtraArgs = @()
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$pythonw = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
$logFile = Join-Path $PSScriptRoot 'logs\voice_pc.log'
$foreground = $Console -or $ExtraArgs -contains '--debug'
if (!(Test-Path -LiteralPath $python) -or (!$foreground -and !(Test-Path -LiteralPath $pythonw))) {
    throw '找不到语音客户端的 Python 虚拟环境。'
}

function Stop-VoiceClient {
    $modulePattern = '^\s*(?:"[^"]+"|\S+)\s+-m\s+voice_pc\.main(?:\s|$)'
    $clients = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match $modulePattern })
    $launchers = @($clients | Where-Object { $_.ExecutablePath -in @($python, $pythonw) })
    # Windows 虚拟环境的启动器会等待实际运行客户端的 Python 子进程。
    $workers = @($clients | Where-Object { $_.ParentProcessId -in $launchers.ProcessId })
    foreach ($client in ($workers + $launchers)) {
        $process = Get-Process -Id $client.ProcessId -ErrorAction SilentlyContinue
        if (!$process -or $process.HasExited) { continue }
        $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($client.ProcessId)"
        if (!$current) { continue }
        if ($current.CreationDate -ne $client.CreationDate -or $current.CommandLine -ne $client.CommandLine) {
            throw '语音客户端进程已变化，请重新启动。'
        }
        if (!$process.HasExited) { Stop-Process -InputObject $process -Force }
        if (!$process.WaitForExit(3000)) { throw '旧语音客户端未能退出。' }
    }
}

Push-Location $PSScriptRoot
try {
    Stop-VoiceClient
    if ($foreground) {
        & $python -m voice_pc.main @ExtraArgs
        if ($LASTEXITCODE -ne 0) { throw "语音客户端退出，代码 $LASTEXITCODE。请查看 $logFile" }
        return
    }

    $launchArgs = @('-m', 'voice_pc.main')
    if ($ExtraArgs) { $launchArgs += $ExtraArgs }
    $previousReady = $env:VOICE_READY_FILE
    $ready = Join-Path ([IO.Path]::GetTempPath()) ('voxime-' + [guid]::NewGuid() + '.ready')
    try {
        $env:VOICE_READY_FILE = $ready
        $client = Start-Process -FilePath $pythonw -ArgumentList $launchArgs `
            -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
        $startup = [Diagnostics.Stopwatch]::StartNew()
        while ($startup.Elapsed.TotalSeconds -lt 15) {
            if ($client.HasExited) { throw "语音客户端已退出，请查看 $logFile" }
            if (Test-Path -LiteralPath $ready) {
                Write-Output '语音客户端已在系统托盘运行，可以关闭此窗口。'
                return
            }
            if ($client.WaitForExit(150)) { throw "语音客户端已退出，请查看 $logFile" }
        }
        throw "语音客户端未能在 15 秒内就绪，请查看 $logFile"
    } finally {
        $env:VOICE_READY_FILE = $previousReady
        Remove-Item -LiteralPath $ready -ErrorAction SilentlyContinue
    }
} finally {
    Pop-Location
}
