# VoxIME 架构与维护

## 输入流程

Windows 用 SenseVoice 本机识别，语音键默认按住右 Alt，轻触少于 250 毫秒会取消，松手防抖默认 60 毫秒。`pythonw.exe` 托盘客户端默认写入 `pc/logs/voice_pc.log`，保留两份轮转备份。`-Console` 保持前台，`--debug` 开启详细日志。左键单击托盘图标打开设置页，右键提供复制原稿/定稿与退出；托盘图标红色表示错误，黄色表示服务降级。主动关闭云端开关即可离线使用。

Android 伴侣可独立录音，也可通过签名权限接收定制小企鹅的 PCM。开始时绑定输入框和选区，松手停止采集，先排完最后一块音频。等待云端期间，本机继续解码尾音并更新预编辑。定稿或取消后丢弃迟到的回调。上滑到取消区域再松开可放弃录音。单次 Android 最长 90 秒，Windows 最长 120 秒。

Windows 无桥接时使用 UI Automation、浮窗、临时剪贴板，支持时标记为不进入历史或同步。原生桥接通过 TSF 就地更新预编辑。改写在选区校验和模型处理都成功后才替换，焦点变化或提交状态不明确时停止补写。

## 识别、校对与降级

- Windows `local` 只取本机结果。`direct` 用本机配置直连。`hub` 只向中枢请求，失败时本机兜底。`auto` 若配置 Hub 则先请求 Hub，连接或请求失败时可转到直连。需要严格控制接收方时固定路线。WebDAV 同步独立配置。
- 直连优先百炼，失败时尝试 OpenAI 兼容 ASR。中枢还可在两者之间调用电脑的 `/v1/transcribe`，需要配置 `PC_ASR_URL` 和独立的 `PC_ASR_AUTH_TOKEN`。电脑默认监听 `127.0.0.1:8766`，令牌为空时拒绝转写。Windows 出站音频优先 Ogg Opus，失败时 WAV，Android 使用 WAV。
- 千问结果移除末尾连续的中文句号。普通听写按汉字和连续英文数字词组计数，简单短句默认 1–3 单位直出，4–12 轻校，13–40 去冗，41 起重组。口癖、重复、改口等会提前提高等级。可在设置页「校对」或 `pc/config.json` 中将 `refine.direct_max_units` 设为 `0` 关闭短句直出。选区走改写。模型输出过短会触发保留原文的保护。
- 识屏默认关闭。Windows 可在设置页「同步」或 `pc/config.json` 开启 `ocr.enabled`，本机截取光标附近区域，默认最多 32 个框、1200 个字符，可在「参数」页或 `ocr.device` 固定为 `cpu`。Android 可在「输入」页选择只用词库、无障碍文本、OCR 或自动。画面不随请求传输，提取的文字和术语可能发送到配置的服务器。关闭识屏不影响光标前文和选区。

## 自托管接口

[Compose](../docker-compose.yml) 同时运行 API 和 WebDAV，任一进程退出时终止另一个。默认宿主机回环端口为 8765 和 8767。也可用 PowerShell 7.3+ 执行 `./hub/scripts/deploy_ssh.ps1 -TargetHost user@example.org` 部署到有 Bash 和 Python 3.12 venv 的 Linux。首次生成独立凭据，后续保留远端配置。默认目录 `~/voxime-hub`，修改远端 `.env` 后执行 `scripts/run_hub.sh restart`。

| 请求 | 用途 |
|---|---|
| `GET /health` | 公开查看状态和已配置能力，不证明服务商密钥有效 |
| `POST /v1/voice/finalize` | JSON 传 `draft_text`、`asr_text`、`context`、可选 `mode`。有音频时用 multipart，`audio` 最多 16 MiB，`context` 编码成 JSON 字符串 |
| `GET /v1/history?limit=10` | 读取服务端文字历史 |
| `GET /v1/hotwords`、`PUT /v1/hotwords` | 查询词表、更新手工词与纠错映射 |
| `POST /v1/hotwords/refresh-rime` | 从快照提取热词 |

通过部署脚本或容器启动必须先设置非空令牌和密码。直接运行 ASGI 应用时也务必设置 `HUB_AUTH_TOKEN`，为空时原生 API 不校验身份。中枢按单一可信用户设计，共享令牌的人能读取同一份历史和词库。WebDAV 使用独立 Basic 凭据。用 HTTPS，或在端到端加密的受信网络内使用。私有地址本身不提供加密。

## 同步

Windows 在设置页底栏或「同步」页打开常用词会创建 `pc/hotwords.txt`。直连路线使用本地词表。Rime 需要为每个设备设置唯一 `installation_id`，使其匹配 `sync.rime_device_id` 或手机设备标识。配置 `sync.rime_sync_dir`（留空默认 `%APPDATA%\Rime\sync`）和 WebDAV 后执行 `pc/.venv/Scripts/python.exe pc/scripts/sync_rime.py`。Android 通过系统文件选择器授权 Rime 同步目录。同步交换 `*.userdb.txt` 快照，避免直接复制活动数据库。首次部署前备份词库。

Windows 在设置页「同步」启用剪贴板文字同步，配置 WebDAV 根地址和账号（可点击「测试连接」验证）。手机使用支持 SyncClipboard 协议的插件，指向同一 WebDAV 服务的 `/clipboard/` 目录。Windows 只处理 `SyncClipboard.json` 的文本，默认上限十万字符，每两秒检查远端。第一次启动跳过现有剪贴板。服务保存最近一条，历史由 Win+V 和各输入法各自管理。手机第三方插件可能另行处理文件，请单独核实权限。用户名密码、验证码和其他敏感文本仍可能被复制和同步。

## Android 构建与安装

需要 JDK 21、Python 3.12、Android SDK platform 35、build-tools 35.0.1。设置 `JAVA_HOME` 和 `ANDROID_HOME`，在仓库根目录建虚拟环境并激活后执行以下命令。脚本下载和核验 sherpa-onnx、Kotlin 与 RapidOcrAndroidNcnn，已缓存时复用。

```sh
python -m pip install -r hub/requirements.txt
python android/scripts/build_apk.py --test-only
python android/scripts/build_apk.py --unsigned
```

未签名包仅供构建检查。准备个人签名库，将密码通过本机安全的方式放入环境变量 `ANDROID_KEYSTORE_PASS`，密钥与库使用相同密码，示例别名为 `voxime`。不要把签名库、密码或环境文件提交到仓库。

```sh
python android/scripts/build_apk.py --keystore tools/signing/voxime.jks --keystore-pass-env ANDROID_KEYSTORE_PASS --alias voxime
adb install -r downloads/android/self-signed/com.crossime.companion-release.apk
```

Windows 也可使用 [PowerShell 入口](../android/scripts/build_apk.ps1)，支持 `-Jdk`、`-Sdk`、`-Python`、`-KeystorePath`、`-KeystorePassFile`、`-KeyAlias` 与 `-ExpectedCertSha256`。先打开一次伴侣，再从 [SenseVoice 模型下载脚本](../pc/scripts/download_models.py) 获取 2024-07-17 版的 `model.int8.onnx` 和 `tokens.txt`。在已授权设备上将两者放入 `/sdcard/Android/data/com.crossime.companion/files/models/`，在伴侣中确认模型就绪。请先查看模型许可。

长按空格需要在 [Fcitx5 Android](https://github.com/fcitx5-android/fcitx5-android) 的 0.1.3 源码根目录 `git apply --check` 并 `git apply` 仓库里的[语音补丁](../android/fcitx5-patch/fcitx5-android-0.1.3-voice.patch)，按上游说明构建并用伴侣相同的密钥签名。启用输入法，授权麦克风，在空格长按行为中选择语音。重签未打补丁的普通键盘无法获得此功能。

## 验证与发版

使用独立的 Python 3.12 虚拟环境分别安装 [Hub](../hub/requirements.txt) 和 [PC](../pc/requirements.txt) 依赖。Hub 在 `hub` 目录运行 `python -m pytest tests`，Windows 在项目根目录执行 `python -m pytest pc/tests -rs`。模型缺失和独立 TSF 宿主未就绪的测试会注明跳过原因。语音服务测试使用本地模拟，不需要真实 API Key。

[CI](../.github/workflows/ci.yml) 在推送和拉取请求时检查四个组件。[发布工作流](../.github/workflows/release.yml) 手动执行仅上传工作流产物。推送 `v*` 标签时需要配置 `ANDROID_KEYSTORE_BASE64`、`ANDROID_KEYSTORE_PASS`、`ANDROID_KEY_ALIAS`，通过检查后创建包含伴侣、两份补丁与校验和的发布。键盘与小狼毫仍需按各自上游构建。发布前复核签名和第三方许可，保护标签创建权限并离线备份签名库。
