# VoxIME

按住右 Alt 或手机空格说话，边说边看本机草稿。松手后可以直接使用本机结果，也可以用自己的语音识别和校对服务生成定稿。支持 Windows 和 Android，中文和中英文混说均可。

![Windows 原生行内语音听写与精校演示](docs/assets/windows-demo.gif)

<sub>Windows 原生行内预览、松手精校动画与托盘状态演示（隐藏原生悬浮窗模式）。</sub>

| 从哪里开始 | 需要什么 | 能做什么 |
|---|---|---|
| 单机 | Windows 客户端或 Android 伴侣，SenseVoice 模型 | 离线听写，可选直连精转、校对和选区改写 |
| 跨端 | 自托管 Hub 与 WebDAV | 共用服务配置、热词、Rime 快照和可选的剪贴板文字同步 |
| 原生编辑 | 小狼毫 TSF 桥接或定制小企鹅 | Windows 输入框内预编辑，Android 长按空格说话，可另选本机识屏 |

```mermaid
flowchart LR
  A[录音] --> B[本机 SenseVoice 草稿]
  B --> C[输入框或浮窗预览]
  B --> D[本机定稿]
  A --> E[可选直连或自托管 Hub]
  B --> E
  E --> F[可选语音精转和文字校对]
  F --> D
  D --> G[核对焦点后写入]
```

## Windows 快速开始

在 Windows 10/11 x64 安装 Python 3.12，确认 `python --version`，从仓库根目录运行以下 PowerShell 命令。首次安装会联网下载依赖和模型，现有配置会保留。

```powershell
.\pc\setup_pc.ps1
.\pc\run_pc.ps1
```

光标放在普通文本框中，按住右 Alt 说话，松手提交。Esc 取消，Ctrl+Alt+Z 尝试恢复校对前的原稿。无小狼毫桥接时用浮窗和临时剪贴板。启动完成后可关闭终端，从托盘选择麦克风或退出。只运行一个客户端。

- 初次使用无需 API Key。按 [Windows 配置模板](pc/.env.example) 编辑本机 `pc/.env` 后重启。`VOICE_ROUTE=local` 强制本机听写，`direct` 直连，`hub` 固定中枢，`auto` 优先中枢，不可用时尝试已配置的直连，再回退本机。
- `CLOUD_ASR_FINALIZE=false` 禁止上传录音，已启用的文字校对仍会发送文本。只想本机使用，请选 `local` 并保持同步关闭。
- `setup_pc.ps1 -InstallAutostart` 添加登录启动，`-RemoveAutostart` 仅移除快捷方式，已有模型可用 `-SkipModels`。`run_pc.ps1 --debug` 会记录部分听写内容，请勿直接分享日志。

| 能力 | 配置 |
|---|---|
| 百炼千问 | 填 `DASHSCOPE_API_KEY`，默认 `qwen3-asr-flash`，按开通地域调整完整请求 URL |
| OpenAI 兼容语音识别 | 填 `FALLBACK_ASR_BASE_URL`、`FALLBACK_ASR_MODEL`、`FALLBACK_ASR_API_KEY`，使用 `/audio/transcriptions` |
| DeepSeek 或兼容校对 | 填 `LLM_API_KEY`，可改 `LLM_BASE_URL` 和 `LLM_MODEL`，使用 `/chat/completions`。SiliconFlow、OpenRouter 或本机 Ollama 需提供兼容接口。无需鉴权的本机服务可填非敏感占位值 |

兼容接口基础地址通常包含 `/v1`。如供应商不支持 `thinking`，可设 `LLM_DISABLE_THINKING=false`。以上配置适用于 Windows 与 Hub，Android 直连界面支持百炼和固定 `/v1` 路径的校对服务。服务费用由各自账户承担。

## 可选中枢

安装 Docker Compose v2。将 [Hub 模板](hub/.env.example) 复制为 `hub/.env`，分别运行两次 `python -c "import secrets; print(secrets.token_urlsafe(36))"`，把不同的值填入 `HUB_AUTH_TOKEN` 与 `WEBDAV_PASSWORD`，再按需填服务商配置。

```sh
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8765/health
```

Windows 同机使用时设 `HUB_URL=http://127.0.0.1:8765` 并填相同令牌。WebDAV 根地址使用端口 8767，用户默认 `voice`，密码独立。容器数据持久化到 `hub/data`。默认只允许宿主机访问。手机连接需要 HTTPS 反向代理，或将 [Compose 端口绑定](docker-compose.yml) 改到受限的私网接口并限制防火墙来源。不要直接向公网开放明文端口。停止用 `docker compose down`，备份时一并保护数据目录与配置。

## Android

伴侣适用于 Android 10 以上的 arm64-v8a 设备。可独立作为语音输入法，长按空格需要另外构建定制小企鹅。详见[构建、签名与实机设置](docs/architecture.md#android-构建与安装)。

1. 安装自己签名的伴侣，在系统中启用语音输入法并允许麦克风。离线使用或实时预览需单独放入 SenseVoice 模型。
2. 在伴侣中选择离线、直连或自动，按需填写 HTTPS 服务地址与自己的密钥。自动模式优先 Hub。
3. 如需长按空格，给上游 Fcitx5 Android 0.1.3 应用[补丁](android/fcitx5-patch/fcitx5-android-0.1.3-voice.patch)，用同一把密钥签名伴侣、定制键盘与相关插件。先备份词库，不同签名无法直接覆盖安装。普通版键盘没有此入口。

Windows 原生预览需额外编译并安装 [Weasel 0.18.0 桥接](weasel_bridge/README.md)。涉及系统组件，请先阅读回滚流程。基础听写无需更换系统 DLL。

## 数据去向

| 功能 | 处理内容与去向 |
|---|---|
| 本机听写 | Windows 运行时打开麦克风，默认在内存保留约 400 毫秒预录。识别、焦点检查、草稿和可选截图识别在本机进行 |
| 云端精转 | 语音和可用热词发送给识别服务，开启识屏时热词可能包含屏幕术语 |
| 校对与改写 | 转写、应用信息、光标前文、选区、热词及可选识屏文本可发给配置的模型服务。未配置或改写失败会保留选区 |
| 中枢 | 接收上述请求数据，持久化草稿、识别和定稿文字、词库及同步文件。不会单独保存音频和截图 |
| 同步 | WebDAV 保存 Rime 快照和最新剪贴板。Windows 文本同步默认关闭，启用后复制内容可能包括隐私信息，设备自己的历史可能长期保留 |

请保护配置、备份、日志和 API Key。敏感字段检测不能覆盖所有应用。更多细节见[架构与测试](docs/architecture.md)。

## 许可

VoxIME 使用 [GNU GPL 3.0](LICENSE)。上游补丁、模型与依赖的条款见[第三方声明](THIRD_PARTY_NOTICES.md)。
