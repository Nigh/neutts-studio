# NeuTTS Studio

基于 **NeuTTS Mini 1** 的自托管语音工作台。可用内置音色朗读文本，也可用一段已获授权的录音和逐字稿创建新音色。模型在本地 CPU 上运行，无需 GPU 或云端语音服务。

支持中文、日语、英语、韩语、法语、德语、西班牙语、葡萄牙语和意大利语。下图使用 Mei、Haruka 和 Amelia 分别合成中文、日语和英语。

![NeuTTS Studio 语音合成界面，最近合成中依次展示 Mei 中文、Haruka 日语和 Amelia 英语录音及播放、下载控件](docs/studio.png)

**三语试听**：[中文 · Mei](https://cdn.jsdelivr.net/gh/Nigh/neutts-studio@main/docs/audio/zh.mp3) · [日语 · Haruka](https://cdn.jsdelivr.net/gh/Nigh/neutts-studio@main/docs/audio/ja.mp3) · [英语 · Amelia](https://cdn.jsdelivr.net/gh/Nigh/neutts-studio@main/docs/audio/en.mp3)

## Docker Compose 部署

准备 Git、Docker 和 Docker Compose v2。以下命令适用于 Linux x86-64 容器环境。首次构建需要联网下载 Python 依赖、模型和日语词典。构建过程会校验模型文件，运行时可离线合成，宿主机无需安装 Python。

```sh
git clone https://github.com/Nigh/neutts-studio.git
cd neutts-studio
docker compose up -d --build --wait
docker compose exec studio cat /data/admin.token
```

打开 <http://127.0.0.1:8765>，用最后一条命令输出的管理员 Token 登录。选择音色和朗读语言，输入文本，点击「合成语音」。

- 每次最多 300 个字符、30 秒音频。长文本请分段合成。
- 浏览器支持时可边合成边听。「最近合成」支持回放和下载 24 kHz 单声道 WAV。合成或回放后保留 24 小时，重要录音请及时下载。
- 只需要固定音色朗读中、日、英三种语言时，可使用 [Maid K2 Studio](https://github.com/Nigh/maid-k2-studio)。

## 创建音色

1. 打开「音色库」，点击「新建音色」，填写名称并选择**录音本身的语言**。
2. 在浏览器中录音或上传一段清晰的单人语音。允许 2–20 秒，建议 5–8 秒，避免背景音乐、混响和其他人声。使用麦克风需要 HTTPS 或本机安全环境。
3. 逐字填写录音原文，核对停顿和标点。仅使用本人或已获授权的声音，确认授权后点击「创建音色」。
4. 在音色库中试听，或选用该音色并在合成页单独指定朗读语言。删除自建音色也会删除关联的合成缓存。

## 接入 API

在「API Token」页为应用创建独立的 Token。完整值只显示一次，请保存到环境变量 `NEUTTS_TOKEN`。API Token 可以列出并使用内置及自建音色，但不能管理音色、查看工作台历史或修改凭据。

```sh
curl -fsS http://127.0.0.1:8765/api/voices \
  -H "Authorization: Bearer $NEUTTS_TOKEN"

curl -fsS http://127.0.0.1:8765/api/tts \
  -H "Authorization: Bearer $NEUTTS_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"voice":"mei","language":"zh","text":"早上好，今天阳光明媚。"}' \
  -o speech.wav
```

`voice` 取音色列表中的 `id`，`text` 为朗读内容，两者必填。`language` 可选 `zh`、`ja`、`en`、`ko`、`fr`、`de`、`es`、`pt`、`it`，省略时使用音色的原始语言。成功时返回 WAV 文件，API 合成不会出现在工作台历史中。

## 配置与维护

在项目根目录新建 `.env` 可覆盖以下默认值。修改后运行 `docker compose up -d --wait`。

```dotenv
STUDIO_PORT=8765
NEUTTS_THREADS=3
```

- **网络**：`STUDIO_PORT` 是宿主机端口，`NEUTTS_THREADS` 是 CPU 推理线程数。默认只监听 `127.0.0.1`。远程访问请用 HTTPS 反向代理，并由代理设置 `X-Forwarded-Proto`。用 `curl -fsS http://127.0.0.1:8765/health` 检查服务。
- **登录**：浏览器会话有效期为 30 天。可在「API Token」页修改登录 Token（12–128 个可见 ASCII 字符，不含空格，不能以 `tts_` 开头）。修改后旧会话失效，已有 API Token 不变。
- **数据**：Docker 命名卷 `studio-data` 挂载到 `/data`，保存管理员 Token、会话、API Token 记录、自建音色、逐字稿和语音缓存。迁移前请停服备份整个卷。`docker compose down` 保留数据，**加 `-v` 会删除数据卷**。
- **更新**：在项目目录执行 `git pull --ff-only`，再执行 `docker compose up -d --build --wait`。启动失败时用 `docker compose logs --tail 100 studio` 查看日志。

## 模型与许可

工作台使用 [neutts](https://pypi.org/project/neutts/) 和 [NeuTTS Mini 1 量化模型](https://huggingface.co/lunahr/neutts-mini-1-ungated)。[构建脚本](models/prepare.py) 固定了模型版本和文件校验值。商用或再分发前，请查阅该版本的 [NeuTTS Open License](https://huggingface.co/lunahr/neutts-mini-1-ungated/blob/43e256bfa43f1f6d8e00427f716670acbc729819/LICENSE) 和[第三方声明](https://huggingface.co/lunahr/neutts-mini-1-ungated/blob/43e256bfa43f1f6d8e00427f716670acbc729819/THIRD_PARTY_NOTICES.md)，其中列出了内置音色的来源和许可。
