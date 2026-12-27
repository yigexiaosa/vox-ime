# VoxIME 第三方组件说明

VoxIME 自有代码使用 [GPL-3.0-only](LICENSE)。上游项目保留各自的版权和许可。仓库分发适配补丁，未打包完整输入法、用户词库或语音模型。再次分发二进制时请核对所用版本的许可、版权声明、NOTICE 和相应源码提供义务。

| 上游 | 用途 | 上游许可或条款 |
|---|---|---|
| [Weasel](https://github.com/rime/weasel/tree/0.18.0) | Windows TSF 编辑桥接和补丁 | GPL-3.0 |
| [Fcitx5 for Android](https://github.com/fcitx5-android/fcitx5-android) | 长按空格补丁 | LGPL-2.1，补丁中的上游代码沿用其许可 |
| [雾凇拼音](https://github.com/iDvel/rime-ice) | 可选 Rime 方案 | GPL-3.0，另见各词库的来源声明 |
| [SyncClipboard](https://github.com/Jeric-X/SyncClipboard) | WebDAV 文本协议兼容 | MIT |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | 离线识别运行库，含 Android AAR | Apache-2.0 |
| [SenseVoiceSmall](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) | 单独下载的模型权重 | 请单独阅读模型卡和模型许可，运行库的许可不授予模型再分发权 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR)、[RapidOcrAndroidNcnn](https://github.com/RapidAI/RapidOcrAndroidNcnn)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) | 本地 OCR、Android 原生库与模型 | Apache-2.0，另核对所用模型及原生依赖 |
| [ncnn](https://github.com/Tencent/ncnn)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[Kotlin stdlib](https://github.com/JetBrains/kotlin) | Android 推理和运行时 | BSD-3-Clause、MIT、Apache-2.0 |
| [FastAPI](https://github.com/fastapi/fastapi)、[Uvicorn](https://github.com/encode/uvicorn)、[HTTPX](https://github.com/encode/httpx)、[WsgiDAV](https://github.com/mar10/wsgidav) | API、客户端和 WebDAV | MIT、BSD-3-Clause、BSD-3-Clause、MIT |
| [PySide6](https://doc.qt.io/qtforpython-6/licenses.html)、[pynput](https://github.com/moses-palmer/pynput) | 托盘、界面和按键监听 | Qt for Python 按模块适用 LGPLv3、GPLv3 或商业许可，pynput 使用 LGPLv3 |
| [soundfile](https://github.com/bastibe/python-soundfile)、[sounddevice](https://github.com/spatialaudio/python-sounddevice)、[NumPy](https://github.com/numpy/numpy) | 录音与编码 | BSD-3-Clause、MIT、BSD-3-Clause。另见 libsndfile 及 PortAudio 声明 |

完整的 Python 直接依赖见 [Windows 依赖](pc/requirements.txt) 和 [Hub 依赖](hub/requirements.txt)。Android 构建时从上游下载并校验二进制依赖，版本、来源和 SHA-256 见 [构建脚本](android/scripts/build_apk.py)。使用第三方云服务还须遵守对应服务商的数据处理和计费条款。
