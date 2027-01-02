# VoxIME

按住右 Alt 或手机空格说话，边说边看本机 SenseVoice 草稿。松手后可直接用本机结果，也可直连自己的语音识别和文字精校模型生成定稿。支持 Windows 和 Android，中文与中英混说均可。

![Windows 原生行内语音听写与精校演示](docs/assets/windows-demo.gif)

<sub>Windows 原生行内预览、松手精校动画与托盘状态演示（隐藏原生悬浮窗模式）。</sub>

| 场景 | 需要什么 | 能做什么 |
|---|---|---|
| 日常语音听写 | Windows 客户端或 Android 应用，本机 SenseVoice 模型 | 离线草稿，直连云端转写、上下文精校和选区改写 |
| 跨端同步 | 任意 WebDAV 服务 | 同步 Rime 个人词库快照与剪贴板文字 |
| 原生行内体验 | 小狼毫 TSF 桥接或定制小企鹅 | Windows 光标内实时预览，Android 长按空格说话，可选本机识屏 |

```mermaid
flowchart LR
  A[按住听写键说话] --> B[本机 SenseVoice 实时草稿]
  B --> C[光标行内预览或浮窗]
  A --> D[云端语音精转 ASR]
  D --> E[上下文文字精校 LLM]
  B --> E
  E --> F[核对焦点后写入]
```

## Windows 快速开始

安装 Windows 10/11 x64 版 **Python 3.12** 后，直接双击仓库根目录的 [`VoxIME.bat`](VoxIME.bat)：

- 首次运行会自动调用 `pc\setup_pc.ps1` 创建虚拟环境、安装依赖并下载 SenseVoice 离线模型（带下载进度）；
- 首次启动若未填写云端密钥，会自动弹出设置页引导；日常启动后会常驻系统托盘，**左键单击托盘图标**即可随时打开设置页，右键提供复制原稿 / 定稿与退出。

也可以在 PowerShell 中手动运行：

```powershell
.\pc\setup_pc.ps1
.\pc\run_pc.ps1
```

光标放在任意文本框，按住 **右 Alt** 说话，松手自动提交；`Esc` 取消，`Ctrl+Alt+Z` 尝试恢复校对前原稿。

### 设置页与试说

左键点击托盘图标打开原生设置页（纯 PySide6 绘制，无内嵌浏览器）：

- **模型**：顶部卡片默认展示上一句的 **三阶段文稿流转**，说话时自动切为实时音柱。点击 `01 本地草稿` 即可按听写键安全试说，也可直接输入文字按回车或点 **「试精校 ▶」** 测试精校效果。下方两张卡片分别管理语音转文字（ASR）与文字精校（LLM）的多预设、密钥和连接测试；两个开关都关闭即进入纯本机离线模式。
- **输入**：选择麦克风、听写键、触发方式、小狼毫原生预览、隐藏浮窗与登录时启动。
- **同步**：开启本机屏幕上下文识别（OCR），配置 WebDAV 地址与凭据（支持一键 **「测试连接」**）、剪贴板同步、Rime 同步目录以及编辑 / 刷新常用词。
- 打开右上角 **高级设置** 后，顶栏展开 **校对**（系统提示词编辑器、短/中/长分档阈值与固定纠错表）和 **参数**（备用识别预设、本地 SenseVoice、VAD 分段、识屏显存预算等）。

### 文件优先与 AI 友好配置

所有设置均落在本机 JSON 文件中，与界面双向热重载：

| Windows 文件 | 用途 |
|---|---|
| `pc/config.json` | 非敏感配置，参考 [配置示例](pc/config.example.json) 与 [中文 JSON Schema](pc/config.schema.json)，可直接让 AI 按 Schema 编辑 |
| `pc/secrets.json` | 仅保存 API Key 与 WebDAV 密码（参考 [密钥示例](pc/secrets.example.json)），已被 `.gitignore` 忽略，请勿分享或上传 |
| `pc/state.json` | 剪贴板同步游标，无需手改 |
| `pc/hotwords.txt` | 个人常用词表，每行一个词 |

使用 UTF-8 保存。外部修改文件后客户端自动校验并热生效（格式错误时保留上次有效设置；本地 SenseVoice 变更需重启）。

安装脚本支持 `-InstallAutostart`、`-RemoveAutostart` 和 `-SkipModels`。`run_pc.ps1 --debug` 会记录详细日志到 `pc/logs/voice_pc.log`，请勿直接分享日志。

## Android

VoxIME 安卓应用适用于 Android 10 及以上的 arm64-v8a 设备，采用与 Windows 一致的原生界面（`模型 · 输入 · 同步`，开右上角 **高级** 展开 `校对`）。

1. **安装与权限**：安装签名后的 APK（构建方式见 [架构与构建指南](docs/architecture.md#android-构建与安装)），在 **输入** 页授权麦克风权限，可一键跳转输入法设置或直接弹出切换输入法面板。
2. **试说与模型配置**：在 **模型** 页分别开启/配置语音转文字与文字精校（支持 HTTPS 及局域网带 `/v1` 路径的服务地址）并测试连接。点击顶部 `01 本地草稿` 即可弹起键盘长按空格现场试说，或直接输入文字点 **「试精校 ▶」** 验证提示词和固定纠错。
3. **跨端同步**：在 **同步** 页填写 WebDAV 地址、账号密码并点 **「测试连接」**，授权小企鹅 `sync` 目录即可同步词库；剪贴板无感上传可配合小企鹅的 SyncClipboard 插件共用同一 WebDAV。
4. **长按空格（可选）**：给上游 Fcitx5 Android 0.1.3 应用 [语音补丁](android/fcitx5-patch/fcitx5-android-0.1.3-voice.patch)，并用同一把私钥签名 VoxIME、定制小企鹅与插件即可在任意应用长按空格说话。

Windows 原生行内预览需额外编译并安装 [Weasel 0.18.0 桥接](weasel_bridge/README.md)；不装桥接时可正常使用悬浮窗模式。

## 数据去向

| 功能 | 处理内容与去向 |
|---|---|
| 本机听写 | 录音、SenseVoice 草稿、焦点检查与可选屏幕 OCR 均在本机完成 |
| 云端转写 | 仅在开启语音转文字开关时，将录音与热词发往你配置的 ASR 接口 |
| 文字精校 | 仅在开启文字精校开关时，将转写文本、应用名、光标前文、选区与可选屏幕文本发往你配置的 LLM 接口 |
| WebDAV 同步 | 仅向你自己配置的 WebDAV 同步 Rime 词库快照与剪贴板文字 |

> 可选历史组件：仓库仍保留自托管 Hub 与 Docker Compose 脚本，详见 [docs/architecture.md](docs/architecture.md)。日常直连 + WebDAV 使用完全不需要部署中枢。

## 许可

VoxIME 使用 [GNU GPL 3.0](LICENSE)。上游补丁、模型与依赖的条款见 [第三方声明](THIRD_PARTY_NOTICES.md)。
