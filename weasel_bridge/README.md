# Windows 小狼毫原生语音编辑

代码基于 [rime/weasel 0.18.0](https://github.com/rime/weasel/tree/0.18.0)。补丁只接入 `WeaselTSF`，分别构建 x64 和 x86 DLL。保留原版小狼毫服务、librime、雾凇配置及个人词库。构建和隔离测试不会安装组件。

## 使用方式

- 选中小狼毫，按住右 Alt 听写。状态条显示“原生”时，草稿在当前控件内更新，松开后直接提交。按 Esc 请求取消预编辑。应用控制预编辑的实际外观和生命周期。
- 先选中文字再说改写指令。“原生改写”模式下，浮窗显示指令，校对成功且选区和前文仍匹配才提交。校对失败保留选区。
- Ctrl+Alt+Z 尝试将光标前匹配的定稿恢复为语音原稿。成功的原生写入与恢复无需模拟按键或操作剪贴板。无法安全恢复时原有快捷键逻辑会复制原稿并提示。
- 应用提前终止预编辑后，下一次预览或提交会被拒绝，避免重复追加。应用可能已保留上一版草稿，请先检查输入框。若提交超时或结果不明，客户端不会再次粘贴，可从托盘取回定稿。

## 从源码构建

从仓库根目录运行以下 PowerShell 7 命令。使用普通 PowerShell 会话，编译 Boost 前不要先运行 VS 开发者环境脚本。需要 Git、Visual Studio 2022、使用 C++ 的桌面开发、MSVC v143 x86/x64、对应 ATL 和 Windows SDK 10.0.26100.0。示例使用 Community 版和小狼毫随附的 7-Zip，其他安装位置按实际情况调整。

### 准备源码

以下命令适合新工作区。保留已有的源码和构建目录，重复构建可直接跳到“生成组件”。

```powershell
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force downloads | Out-Null
git clone --branch 0.18.0 --depth 1 https://github.com/rime/weasel.git downloads/weasel
if ((git -C downloads/weasel rev-parse HEAD) -ne '4a21139c6cbd7157da36e404369e9ab596b931e6') { throw 'Unexpected Weasel revision' }
$archive = 'downloads\boost_1_84_0.7z'
Invoke-WebRequest 'https://archives.boost.io/release/1.84.0/source/boost_1_84_0.7z' -OutFile $archive
if ((Get-FileHash -LiteralPath $archive).Hash -ne '81A4D10075731966477276C47324ECD9CAC02DA49899D36C48EBA66E40014F25') { throw 'Unexpected Boost archive' }
& 'C:\Program Files (x86)\Rime\weasel-0.18.0\7z.exe' x $archive -odownloads
if ($LASTEXITCODE) { throw 'Boost extraction failed' }
```

### 编译 Boost 静态库

部分 Boost 构建工具会错误解析中文路径。以下命令只在 W 盘空闲时建立临时映射。显式指定 `vcvarsall.bat` 可避免工具链选错初始化目录。

```powershell
$vs = 'C:/Program Files/Microsoft Visual Studio/2022/Community'
$setup = "$vs/VC/Auxiliary/Build/vcvarsall.bat"
if (!(Test-Path -LiteralPath $setup)) { throw 'Check Visual Studio installation path' }
if (Get-PSDrive -Name W -ErrorAction SilentlyContinue) { throw 'W is in use' }
subst.exe W: (Get-Location).Path
if ($LASTEXITCODE) { throw 'Drive mapping failed' }
try {
    $boost = 'W:\downloads\boost_1_84_0'
    cmd.exe /d /c "cd /d $boost && bootstrap.bat"
    if ($LASTEXITCODE) { throw 'Boost bootstrap failed' }
    @"
import option ;
using msvc : 14.3 : : <setup>"$setup" ;
option.set keep-going : false ;
"@ | Set-Content -LiteralPath "$boost\project-config.jam" -Encoding ascii
    foreach ($bits in 64,32) {
        cmd.exe /d /c "cd /d $boost && b2.exe -j8 --reconfigure --with-serialization --with-thread variant=release link=static runtime-link=static threading=multi define=BOOST_USE_WINAPI_VERSION=0x0603 toolset=msvc-14.3 architecture=x86 address-model=$bits stage"
        if ($LASTEXITCODE) { throw "Boost $bits failed" }
    }
} finally {
    subst.exe W: /D
}
```

### 生成组件

```powershell
pwsh -NoProfile -File .\weasel_bridge\build_tsf.ps1
```

[构建脚本](build_tsf.ps1)检查上游提交、两种架构的八个静态库和[补丁](weasel_tsf.patch)，再复制桥接源码与资源兼容头、生成属性并运行 MSBuild。输出在 `downloads\weasel\output`，应看到两个 `Verified` 和全部四个 COM 导出通过检查。该目录的文件不随 Git 分发。

## 测试

先退出语音客户端，避免覆盖正在使用的会话令牌。使用可交互的 Windows 桌面，测试期间保持测试窗口在前台，不要操作剪贴板。Python 侧使用已经安装项目依赖的 Windows 虚拟环境。

```powershell
$dev = 'C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\Tools\VsDevCmd.bat'
cmd.exe /d /c "call `"$dev`" -no_logo -arch=x64 -host_arch=x64 && cl.exe /nologo /std:c++17 /utf-8 /EHsc /MT /DUNICODE /D_UNICODE /Iweasel_bridge\test_stubs /Iweasel_bridge /Fo:downloads\weasel\output\ /Fe:downloads\weasel\output\test_bridge.exe weasel_bridge\test_bridge.cpp weasel_bridge\VoiceBridge.cpp"
if ($LASTEXITCODE) { throw 'Host build failed' }
& .\downloads\weasel\output\test_bridge.exe
if ($LASTEXITCODE) { throw 'TSF host test failed' }
.\pc\.venv\Scripts\python.exe -m pytest -q pc/tests/test_weasel_bridge.py -ra
```

独立宿主应输出 `12 bridge checks passed`。Python 测试会自动启动 `--serve` 子进程，检查两次更新、定稿、选区改写、恢复、取消、密码控件拒绝及剪贴板序号。缺少宿主或令牌已存在时，跨进程用例会跳过，需检查测试摘要。

已验证 x64/x86 组件构建，以及 x64 隔离宿主和 Python 跨进程联调。宿主直接编译[桥接实现](VoiceBridge.cpp)，使用真实 RichEdit、TSF 编辑会话和精简的小狼毫接口，不加载完整输入法。仍需安装后验证完整输入法激活、雾凇键盘输入、浏览器、Electron、VS Code 及 32 位应用兼容性。

## 安装与回滚

仅适用于本机小狼毫 0.18.0 的以下布局。安装前确认来源可信、版本与架构一致。如果已有 `.orig` 备份，请先核实它确实来自同版本原版组件。安装脚本不会覆盖已有备份。

| 目标 | 架构 |
| --- | --- |
| `C:\Program Files (x86)\Rime\weasel-0.18.0\weaselx64.dll` | x64 |
| `C:\Program Files (x86)\Rime\weasel-0.18.0\weasel.dll` | x86 |
| `C:\Windows\System32\weasel.dll` | x64 |
| `C:\Windows\SysWOW64\weasel.dll` | x86 |

后两项是本机注册的 COM 加载位置。退出语音客户端并关闭使用输入法的应用，保存工作。在仓库根目录打开 **64 位管理员 PowerShell**，执行[安装脚本](install_tsf.ps1)。

```powershell
.\weasel_bridge\install_tsf.ps1 -Install
```

脚本会在各目标旁创建缺失的 `.orig` 备份，校验副本，再逐个替换并比对哈希。发生异常时尝试恢复已替换文件。若出现恢复警告，保留备份和提示的旧文件，先核实四个位置的状态。

若要恢复原版，在相同环境执行以下命令。

```powershell
.\weasel_bridge\install_tsf.ps1 -Rollback
```

安装或回滚后重新打开应用和语音客户端。若旧 DLL 仍驻留，保存工作并注销后重新登录。只需关闭客户端原生功能时，在设置页「输入」中关闭「小狼毫原生预览」（或在 `pc/config.json` 中设置 `input.weasel_native_bridge: false`）保存即可，磁盘上的组件会保持原样。

## 安全与隐私

- [Windows 客户端](../pc/voice_pc/weasel_bridge.py)核对前台焦点、进程、线程和响应窗口。启用时会更新当前用户的 `HKCU\Software\Rime\Weasel\VoiceBridgeToken`，退出时只清理自己的令牌。请只运行一个客户端。令牌用于减少误发，同一用户权限下的其他进程仍可读取它。
- UI Automation 或 TSF 标记为密码的字段会被拦截，不自动降级。控件提供的敏感属性可能不完整，涉及机密内容时请勿启用听写。
- 切换到其他输入法、非 TSF 编辑器或权限受限的窗口时，桥接可能不可用。仅在原有 UI Automation 流程能确认目标时才尝试浮窗和临时剪贴板路径。Windows 权限限制仍然有效。
- 原生桥接只更改本机编辑方式。原有云端精转、校对和识屏的处理范围见[架构说明](../docs/architecture.md)。
