# 更新日志

## v1.0.2

- 修复点歌失败后，AI 纠正歌名或查找版本时把候选图发到聊天里的问题。`search_music` 新增可选参数 `show_candidates`，默认只把文字候选返回给 AI，不发图。
- 用户明确要看候选时，AI 可传 `show_candidates=true`。只有选择模式启用了 `image` 才会发图；先静默搜索再展示仍可发图，同一批候选成功展示后不重复发图。

## v1.0.1

- 修复点歌后主模型不知道已选歌曲、下一轮回答“这是什么歌”时还要查历史的问题：`play_music` 的受理结果现在附带已选歌曲的歌名、歌手和音源（歌名或歌手为空时给出可读回退），受理引导语要求主模型在当轮回复里自然带出歌名和歌手，同时仍不汇报任务编号或发送过程、不声称已经发送成功、不承诺结果。
- 不新增配置项和工具参数；后台发送、成功静默、最终失败通知、候选缓存、发送方式选择、歌词查询和 WebUI 行为保持不变。
- 版本号升级到 1.0.1。

## v1.0.0（正式版）

- 新增临时音频自动清理：`send_config.temp_ttl_hours` 默认 72 小时，可填 0-8760，0 表示关闭；插件启动时清理一次，之后每小时清理 `temp/` 里超过保留时间的普通文件，不跟随符号链接，不动 `music.db`、配置和登录凭据。
- 修复重复发送候选图：同一会话连续搜索到同一音源、同一组候选时，复用原候选批次和 `selection_id`，候选图只发一次；候选内容或音源变化时仍会新建批次并重发。
- 未指定音源时，遇到只返回试听片段的音源会自动跳过并继续后续音源；所有音源都只有试听时，回退到第一组试听候选。候选清单会标出“试听”，实际发送试听音频前会先发一条试听说明。
- Apple Music 和汽水音乐默认只在明确指定音源时使用，自动搜索会跳过；明确指定后仍可搜索，候选和发送消息都会标注试听。
- 新增 QQ 音乐卡片发送：`send_config.send_modes` 和 `play_music(send_mode=...)` 支持 `card`（默认不启用）。仅 QQ 平台生效，通过 QQ 适配器 `send_msg` 发送 `music` 段；QQ 音乐/巡回寺用 songmid，网易云/酷狗/酷我用歌曲 ID；非 QQ 平台、未支持音源或发送失败时自动降级到下一种发送方式。真实 QQ 端到端发卡片尚未实测。
- 不新增配置项，也不新增工具参数；`send_config.send_modes` 和 `play_music(send_mode=...)` 新增 `card` 可选值。
- 版本号升级到 1.0.0。

## v0.1.3

- 补充按需发送文件/语音、WebUI 登录、候选缓存、工具超时和真实 QQ 文件上传未做端到端实测等说明。
- 版本号递增到 0.1.3。

## v0.1.2

- `play_music` 新增 `send_mode` 参数：用户要文件时传 `file`，依次尝试本地文件、文件链接；传 `voice` 依次尝试本地语音、语音链接；传 `link` 只发文本链接；也可传 `file_local`、`file_link`、`record_local`、`record_link`、`text` 只发对应方式。不传时保持默认五种顺序。同一首歌已发过、用户改口要文件时，可带 `candidate_index` 和 `send_mode` 再次调用，不必重新搜索。
- WebUI 侧栏的登录管理按钮改为文字“登录”，点击仍打开扫码登录管理。
- `listening_room_url` 默认值改为空，配置提示、文档和本日志不再出现旧默认链接；旧版默认链接在运行时按未配置处理，设置页可能需要手动清空旧值。
- 发送方式默认顺序保持不变：本地语音、语音链接、本地文件、文件链接、文本链接。
- 版本号递增到 0.1.2。

## v0.1.1

- 版本号递增到 0.1.1，便于区分旧的 0.1.0 安装副本；工具注册不再使用官方 KiraAI v3.5.2 不支持的 `timeout` 参数。
- 如果之前装过旧 0.1.0 且加载时报 `RegisterDeco.tool() got an unexpected keyword argument 'timeout'`，请先卸载旧插件再重新安装；只点“重载”不会重新下载插件文件。

## v0.1.0（KiraAI 迁移版）

- 从 AstrBot 插件 `astrbot_plugin_music` v3.6.8 迁移到 KiraAI 3.5.2 及以上，保留 13 个音源、SQLite 音乐库和完整 WebUI。
- 聊天入口改为 4 个 LLM 工具：`search_music`、`play_music`、`get_lyrics`、`get_listening_room`；移除命令、触发词、按钮回调、数字等待和消息撤回。
- 发送方式按适配器 `supported_elements` 自动降级为本地语音、语音链接、本地文件、文件链接或文本链接；成功和取消静默，最终失败通过后台完成通知交给主模型。
- WebUI 迁移到 `/page/plugin/kira_plugin_music/music/`，接口迁移到 `/api/plugin/kira_plugin_music/`；使用 KiraAI 同源 Cookie 鉴权和 `PluginPageContext` 桥。
- 配置改为 `schema.json` 的 13 个平台 section 加 `search_config`、`send_config`；运行数据写入 `data/plugin_data/kira_plugin_music/`，登录凭据写入 `login_credentials.json`。
- 修复：去掉官方 KiraAI v3.5.2 不支持的 `@register.tool(timeout=...)` 参数，工具超时改由宿主全局配置控制。
- 保留 AGPL-3.0 许可证和原项目来源说明。