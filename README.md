<div align="center">

# 聚合点歌

13 个音源 · AI 点歌 · 歌词查询 · 歌单与扫码登录

![version](https://img.shields.io/badge/version-1.0.2-4e9a06)
[![KiraAI](https://img.shields.io/badge/KiraAI-%E2%89%A53.5.2-3d7fbf)](https://github.com/KiraAI-Dev/KiraAI)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab)](https://www.python.org/)
[![license](https://img.shields.io/badge/license-AGPL--3.0-9aa0a6)](LICENSE)

[30 秒上手](#30-秒上手) · [怎么用](#怎么用) · [配置速查](#配置速查) · [注意事项](#注意事项) · [常见问题](#常见问题) · [开发与测试](#开发与测试) · [来源与许可](#来源与许可)

</div>

> [!WARNING]
> 本插件所有文件内容由 AI 编写，作者主要负责架构设计和上游插件聚合。

> [!WARNING]
> 本插件和文档由 AI 生成，内容仅供参考，请仔细甄别。



**聚合点歌** 是给 KiraAI 用的多音源点歌、歌词和歌单插件，从 AstrBot 插件 `astrbot_plugin_music` v3.6.8 迁移。
聊天入口只注册四个由 AI **主动调用**的工具，不监听消息来点歌，也没有命令、触发词、按钮或等待选择状态；插件只负责干活和交事实，聊天里怎么说由主模型按当前人设决定。
收藏、歌单、历史和 QQ 音乐/酷狗扫码登录在插件 WebUI 里管理。

| 工具 | 作用 |
| --- | --- |
| `search_music` | 按歌名搜索（可带歌手、音源），返回带编号的候选、最匹配结果和候选批次 `selection_id`，不自动播放。默认不发图；仅当 AI 传入 `show_candidates=true` 且配置允许 `image` 时尝试发图 |
| `play_music` | 点歌或播放请求直接调用；按歌名（可附歌手、音源）搜索并发送最匹配的一首，或用 `candidate_index` 发送最近一次搜索的候选；`send_mode` 可要求文件、语音、链接或 QQ 音乐卡片；提交后台任务后立即返回已选歌曲的歌名、歌手和音源 |
| `get_lyrics` | 按歌名查询歌词（可带歌手、音源），返回歌词正文；找不到会说明尝试过哪些音源 |
| `get_listening_room` | 返回配置好的听歌房链接；未配置时如实说明 |

## 30 秒上手

1. **安装插件**：在 KiraAI 插件页上传 zip，或用仓库 `https://github.com/BA7LCY/kira_plugin_music` 在线安装/更新；也可以把整个 `kira_plugin_music` 目录放到 `KiraAI/data/plugins/` 后启用。缺依赖时在 KiraAI 运行环境安装插件 `requirements.txt`（例如 `uv pip install -r requirements.txt`）。
2. **准备环境**：需要 KiraAI 3.5.2+、Python 3.10+；支持 Windows/macOS/Linux（x86_64/ARM64）。插件额外依赖 `mutagen>=1.47` 和 `aiofiles>=25.1.0`；Pillow、aiohttp、aiosqlite 等由 KiraAI 宿主提供。
3. **配置音源**：在插件配置页至少启用一个音源（13 个平台默认启用 12 个，Subsonic 默认关闭）；QQ 音乐和酷狗在 WebUI 的“登录”里扫码，其他平台按各自 section 的提示填写 Cookie、账号或服务地址。`listening_room_url` 留空就不提供听歌房链接。
4. **确认加载**：重新加载或重启 KiraAI，加载日志不应报错；侧边栏会出现“聚合点歌”，也可以直接打开 `/page/plugin/kira_plugin_music/music/`。然后直接跟 AI 说歌名，不用记命令。

## 怎么用

没有命令或固定口令，AI 按你的要求调用工具。例如“来一首《K歌之王》”走 `play_music`；“搜一下《K歌之王》有哪些版本”走 `search_music`。

| 你的需求 | AI 的调用 | 结果 |
| --- | --- | --- |
| “来一首周杰伦的《晴天》” | `play_music(song_name="晴天", artist="周杰伦")` | 直接按歌名搜索并发送最匹配的一首，不先调用 `search_music` |
| 点歌没找到，AI 换个歌名再查 | `search_music(song_name="晴天")` | 只把候选返回给 AI，不向聊天发图 |
| “搜一下《晴天》有哪些版本” | `search_music(song_name="晴天", show_candidates=true)` | 允许 `image` 时尝试发候选图，否则 AI 可以用文字列出候选 |
| “第二首” | `play_music(candidate_index=2, selection_id=上一轮的批次)` | 后台发送选中的候选；提交后立即返回受理提示 |
| “用文件发第二首” | `play_music(candidate_index=2, send_mode="file")` | 只尝试本地文件和文件链接，不重新搜索、不用语音顶替 |
| “那换成语音” | `play_music(candidate_index=2, send_mode="voice")` | 复用同一批候选，只尝试本地语音和语音链接 |
| “查一下《晴天》的歌词” | `get_lyrics(song_name="晴天")` | 返回歌词正文；找不到会列出尝试过的音源 |
| “一起听链接是什么” | `get_listening_room()` | 返回配置的链接，或未配置说明 |

- 普通点歌直接调用 `play_music`。`search_music` 只搜索和缓存候选，不自动播放。AI 纠正歌名、查找指定版本时默认静默搜索；只有你明确想看候选列表时，才应传 `show_candidates=true`。不指定 `platform` 时按配置优先级逐个音源尝试，遇到只提供试听片段的音源会自动跳过并继续；所有音源都只有试听时，回退到第一组试听候选并标注“试听”。Apple Music 和汽水音乐默认跳过，明确指定 `platform` 时仍可使用。指定后只查这个音源，不可用时不会自动换源。每次候选数量由 `search_config.song_limit` 决定，`select_modes` 含 `single` 时只留 1 首。需要你选择时，AI 会自然询问，不需要你回数字命令；候选图发送失败时仍返回文字候选。
- 候选只保存在插件内存，按会话隔离；默认保留 30 分钟、最多 64 个会话。同一会话连续搜索到同一音源、同一组候选时，复用原批次和 `selection_id`，候选图只发一次；候选内容或音源变化时才会新建批次。新的搜索会覆盖旧候选，旧 `selection_id` 会被拒绝，重启或卸载后清空。AI 用清单里的编号调用 `play_music` 即可。
- `play_music` 用于普通点歌或播放请求，不必先调用 `search_music`；`candidate_index` 和 `song_name` 只能给一个。用 `candidate_index` 不重新搜索；用 `song_name` 会重新搜索并取最匹配结果。指定 `platform` 时不自动回退。`send_mode` 支持 `file`（本地文件→文件链接）、`voice`（本地语音→语音链接）、`link`（文本链接）、`card`（QQ 音乐卡片，仅 QQ 平台和部分音源），也可直接写 `file_local`、`file_link`、`record_local`、`record_link`、`text`、`card`；不传时按 `send_config.send_modes` 的顺序尝试，无效值会在搜索前报错。以非卡片方式发送试听音频时，会在消息前先说明“当前音源仅提供试听片段，并非完整版”。
- 同一首歌发过之后，只要候选还在有效期内，就可以用同一个编号和 `send_mode` 再次调用，不必重新搜索。点歌提交后台任务后立即返回“已受理”和已选歌曲的歌名、歌手、音源，引导主模型在当轮回复里自然带出歌名；成功或取消不通知，只有最终失败才会通过后台完成通知把可读原因交给主模型，由它按当前人设解释。开启热评或歌词时，发送成功后仍会按配置额外发评论或歌词图。
- `get_lyrics` 的 `platform` 指定后只查该音源；找不到时返回尝试过的音源。`get_listening_room` 不接受参数，`listening_room_url` 为空时返回未配置。

### 插件 WebUI

从侧边栏“聚合点歌”进入，或打开 `/page/plugin/kira_plugin_music/music/`。页面和 KiraAI 主界面共用同源登录状态，接口走 `/api/plugin/kira_plugin_music/`。

- 搜索与播放：按音源搜索，点击歌曲播放；播放器会解析音频地址并记录历史。
- 收藏、歌单与历史：收藏独立于歌单；歌单可新建、重命名、删除、调整顺序和从远程歌单导入；历史支持按音源筛选、随机播放、单条删除和清空。
- 登录管理：点击“登录”，用 QQ 音乐或酷狗扫码登录；二维码和登录状态只在页面里显示。登录成功后的 Cookie（QQ 音乐还包括 UIN）写入插件数据目录的 `login_credentials.json`，不会写回 KiraAI 配置；聊天里不提供扫码登录。

## 配置速查

在 KiraAI 插件配置页填写；每个字段的提示写了默认值、范围、取值格式和填错后果，下面只列关键项与默认值。

| 分组 | 关键项与默认值 |
| --- | --- |
| `listening_room_url` | 默认留空（不提供）；填自己的听歌房链接。旧版本保存的默认链接在运行时按未配置处理；设置页里可能还需要手动清空旧值 |
| `search_config` | `song_limit=5`（1–20；含 `single` 时只取 1 首候选）；`select_modes=["text"]`（`text`/`image`/`single`）；`cards_per_row=3`（1–5）；`candidate_ttl_minutes=30`（1–1440） |
| `send_config` | `send_modes=["record_local","record_link","file_local","file_link","text"]`（按顺序尝试，可选 `card` 但默认不启用）；`enable_comments=true`；`enable_lyrics=false`；`temp_ttl_hours=72`（0–8760；0 关闭；启动时和之后每小时清理 `temp/` 里过期的普通文件） |
| 13 个音源 section | 每个平台一个 section：网易云音乐、网易云音乐API版、酷我音乐、QQ 音乐、酷狗音乐、酷狗音乐API版、汽水音乐（仅试听）、TXQQ、盒盖API、Neko云音乐、巡回寺Q音、Apple Music（仅试听）、Subsonic / OpenSubsonic；各有 `enable`、`priority` 和各自的凭据、网络、音质或服务地址字段 |

12 个音源默认启用，Subsonic 默认关闭；`priority` 默认从 1 到 90 递增，数字越小越先尝试，重复值会在运行时递增；`enable` 关闭后不参与搜索。
QQ 音乐和酷狗的扫码登录在 WebUI；其他音源在配置页对应 section 填 Cookie、账号、API 地址或代理。
`select_modes` 可多选，默认 `text`。`text` 始终把文字候选返回给 AI；`image` 允许在你要求查看候选时发图，AI 自己查歌时默认不发；`single` 只取 1 首，不自动播放。例如选 `text` 和 `image`。无效选项会被忽略，没有有效选项时用 `text`。
`send_modes` 是默认发送顺序，默认不包含 `card`；`play_music` 的 `send_mode` 只覆盖这一次调用，不写回配置。

## 注意事项

- **只按需执行。** 聊天入口只有 LLM 工具，插件不监听消息，也没有命令、触发词、按钮、数字等待或选歌超时提示。AI 不调用工具就不会搜索、点歌或查歌词；插件不替主模型写聊天回复，受理后的接话和失败说明由主模型按当前人设生成。AI 不应编造工具没有返回的候选或歌词。
- **发送结果与通知。** 点歌提交后台任务后立即返回，并带上已选歌曲的歌名、歌手和音源；成功或取消不会另发结果通知，只有最终失败才通过完成通知让主模型解释。开启热评或歌词时，成功后仍会额外发送评论或歌词图，这不属于失败通知。
- **发送方式与文件。** 默认按 `send_config.send_modes` 的顺序依次尝试，适配器 `supported_elements` 不支持的语音或文件元素会跳过并试下一种，全部失败时作为失败通知。`play_music` 传 `send_mode=file` 时只尝试本地文件和文件链接，不会用语音顶替；`voice` 同理只尝试语音，`link` 只发文本链接；`card` 只尝试 QQ 音乐卡片。实际能否发送语音或文件取决于 KiraAI 适配器和协议端。
- **QQ 文件与语音。** 真实 QQ 群聊/私聊里的文件上传尚未做端到端实测；插件只负责生成 `File` 元素并交给 KiraAI 适配器，实际能否上传取决于适配器、协议端实现和文件大小限制。语音同理，以实际平台为准。
- **QQ 音乐卡片。** `card` 仅对 QQ 平台生效，插件会通过 QQ 适配器的 `send_msg` 发送 `music` 段；当前支持 QQ 音乐/巡回寺（用 songmid）、网易云/网易云 API、酷狗/酷狗 API、酷我（用各自歌曲 ID），汽水、Apple Music、Neko、盒盖 API 和 TXQQ 暂不纳入。非 QQ 平台、音源不支持或发送失败时会自动尝试下一种发送方式；如果只配置了 `card`，最终会按失败通知说明。真实 QQ 群聊/私聊里的卡片发送尚未做端到端实测，能否显示取决于 NapCat/协议端和平台。
- **工具超时。** 所有工具的超时由 KiraAI 宿主 `bot_config.agent.tool_call_timeout` 控制（默认 60 秒）；插件不单独声明工具超时，以兼容官方 KiraAI 3.5.2。点歌提交后台发送后立即返回，后台发送不受单次工具超时约束；搜索和查歌词是同步调用，音源响应慢时可能被宿主超时取消。
- **登录与凭据。** QQ 音乐和酷狗只在插件 WebUI 的“登录”里扫码，聊天里不提供扫码登录；登录成功后 Cookie（QQ 音乐还包括 UIN）写入 `data/plugin_data/kira_plugin_music/login_credentials.json`，不写回 KiraAI 配置。其他音源的 Cookie、账号或服务地址在配置页填写。
- **音源与候选缓存。** 音源接口、Cookie 和可用音质由第三方平台决定，接口变动或登录失效时搜索或播放会失败并写入日志；不指定音源时会继续尝试下一个音源，只提供试听的音源会自动跳过。候选只保存在插件内存，按会话隔离，默认 30 分钟、最多 64 个会话；同一组候选会复用原批次和 `selection_id`，候选图只发一次；新搜索覆盖旧候选，旧 `selection_id` 会被拒绝；重启或卸载清空，不跨进程共享。
- **数据与文件。** 运行数据写在 `data/plugin_data/kira_plugin_music/`：`music.db`（收藏、历史和歌单）、`login_credentials.json`、`temp/`（下载的音频）；不会写进插件源码目录。`temp/` 里的普通文件默认保留 72 小时，插件启动时清理一次，之后每小时清理一次；用 `send_config.temp_ttl_hours` 调整（填 0 关闭，填错按 72，超出范围自动限制到 0–8760）。清理不跟随符号链接，不会动 `music.db`、配置和登录凭据。删除或迁移前请自行备份这个目录。

### 与 AstrBot 版的差异

- 聊天入口只注册四个 LLM 工具；不再注册“点歌”“点歌登录”“查歌词”等命令和触发词，也不用 `session_waiter` 等待数字回复；没有按钮回调、选歌消息撤回和超时提示。
- KiraAI 核心没有原生音乐卡片、聊天按钮和通用消息撤回接口，因此删除原生卡片、签名卡片、按钮选歌和相关配置（如 `native_card`、`ark_card`、`button_platforms`、`ark_key`）；旧 `card` 值现在作为可选的 `card` 发送模式保留，仅 QQ 平台和部分音源可用，失败会自动降级。
- 删除 `trigger_words`、`recall_select`、`onebot_direct_audio`、`return_play_song_result`、`record_unsupported`、`file_unsupported` 等 AstrBot 专属配置；发送方式保留本地语音、语音链接、本地文件、文件链接、文本链接和 QQ 音乐卡片（仅 QQ 平台），按适配器能力降级。
- `select_modes` 的 `single` 现在只取 1 首候选，不再自动发送；是否发送改由 AI 调用 `play_music` 决定。新增 `candidate_ttl_minutes` 控制候选缓存，并新增 `play_music(send_mode=...)` 按用户要求选择文件、语音、链接或 QQ 音乐卡片。
- 扫码登录从聊天命令改到插件 WebUI；候选选择从“等待下一条消息”改为 AI 根据下一轮自然语言调用 `play_music`。

## 常见问题

- **发了歌名或“点歌”没反应？** 聊天入口不监听消息，也没有“点歌”命令；请直接用自然语言提出需求，例如“来一首周杰伦的《晴天》”或“放第二首”。如果仍没调用工具，请确认至少启用了一个音源。
- **为什么我要文件却发了语音？** 想把这一次限定为文件，需要 AI 传 `send_mode=file`；不传时按配置顺序尝试，默认顺序中语音排在文件前面。可以让 AI 用同一候选编号和 `send_mode=file` 再发一次，不必重新搜索；如果适配器不支持文件，插件不会用语音顶替，而会按失败通知。
- **发完歌曲后没有回话？** 发送成功或任务取消不会另发结果通知，只有最终失败才通知主模型；开启热评或歌词时仍会额外发送这些内容。AI 在提交工具时按人设自然接话并带出已选歌曲的歌名，不会在后台发送结束时再固定回复一次，受理后也不承诺具体结果。
- **二维码登录入口在哪里？** 在插件 WebUI 的“登录”里，支持 QQ 音乐和酷狗；聊天里不提供扫码登录，其他音源在配置页填 Cookie、账号或服务地址。
- **为什么点歌只发了 30 秒试听？** 这个音源当前只返回试听片段，例如网易云 API 返回试听、QQ 音乐预览、Apple Music 或汽水音乐本身只有试听。未指定音源时插件会自动跳过这类音源继续找完整版；所有可用音源都只有试听时，会回退到第一组试听并在候选和发送前标注。想让某个音源优先，可在调用时传 `platform`；明确指定后不会自动换源。
- **为什么音乐卡片没发出来？** `card` 只在 QQ 平台和已支持音源下生效；非 QQ 平台、汽水/Apple Music/Neko/盒盖 API/TXQQ 或 NapCat 发送失败时，会自动尝试配置中的下一种发送方式。如果只配置了 `card`，最终会按失败通知说明；真实 QQ 端到端发卡片尚未实测。
- **勾选了 `image`，为什么点歌时没发候选图？** `image` 只是允许发图。点歌时 AI 自己查歌默认不发图；你可以说“列出这首歌的版本让我选”。先静默搜索不会占用展示机会，同一批候选成功发图后不会重复发。
- **候选编号或 `selection_id` 失效了？** 候选只在内存保留，默认 30 分钟、最多 64 个会话；新搜索会覆盖旧候选，重启或卸载会清空。让 AI 重新搜索即可。
- **更新后卡片还显示旧版本，或报 `timeout` 错误？** 如果装过带 `RegisterDeco.tool() got an unexpected keyword argument 'timeout'` 报错的旧 0.1.0 副本，请先卸载旧插件，再安装 1.0.2；只点“重载”不会重新下载文件。安装后卡片版本应为 1.0.2。
- **QQ 里发不了文件或语音？** 真实 QQ 群聊/私聊里的文件上传尚未做端到端实测；请检查 KiraAI 的 QQ 适配器、协议端和文件大小限制，并查看宿主/协议端日志。插件只生成 `File`/`Record` 元素并交给适配器。

## 开发与测试

需要 Python 3.10+。测试会读取 KiraAI 宿主代码：先把 `KIRA_AI_ROOT` 指向 KiraAI 源码/安装目录，或让插件目录与 `KiraAI` 目录并列；并安装 KiraAI 依赖与插件 `requirements.txt`。然后在插件目录运行：

```bash
python -m pytest tests -q
```

代码格式与静态检查：`ruff format --check .`、`ruff check .`。测试全部离线：音源、登录状态、Web API 和发送逻辑使用本地替身，不联网，也不需要真实 Cookie。
真实音源的联网搜索、扫码登录、消息发送需要在真实 KiraAI 环境验证；真实 QQ 群聊/私聊里的文件上传尚未做端到端实测。

## 来源与许可

本项目按 **AGPL-3.0** 发布，许可证见 [LICENSE](LICENSE)。

- 上游：[astrbot_plugin_music](https://github.com/Zhalstar/astrbot_plugin_music) v3.6.8（饰乐，AGPL-3.0）。本插件由它迁移；音源适配、歌词与歌曲渲染和 WebUI 等代码沿用或改写自上游。
- 迁移版维护：BA7LCY；仓库：[BA7LCY/kira_plugin_music](https://github.com/BA7LCY/kira_plugin_music)。KiraAI 接入层、配置适配、Web API 和前端桥为本迁移版新增。

原作者：饰乐（Zhalstar）。
分发本插件或其修改版时，请遵守 AGPL-3.0 的源码提供要求。
