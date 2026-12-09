# 日本电视精选订阅

一份自动维护的日本电视 M3U 播放列表，根据视频播放检查结果持续更新线路，重点收录常用地上波频道，并提供备用线路。可在 APTV 等支持远程 M3U 订阅的播放器中使用。

## 添加订阅

在播放器中添加远程 M3U 订阅，填入以下地址：

```text
https://dl.medopl.com/iptv/jp.m3u
```

以 APTV 为例，添加远程 M3U 配置并保存后，即可查看频道列表。以后刷新这份配置就能获取最新列表，订阅地址始终保持不变。播放列表与实时探测状态（`https://dl.medopl.com/iptv/status.json`、`https://dl.medopl.com/iptv/channels.json`）由 `opl-hub-hk` 边缘节点静态分发，视频流由各上游服务器直接传给播放器。

订阅每天北京时间 **07:15** 自动检查并更新，无需人工审核。选源、换源和失败处理规则见下方的[全自动更新与发布](#全自动更新与发布)。

## 当前频道

<!-- CHANNELS:START -->
| 频道 | 画质 | 列表来源 |
| --- | --- | --- |
| NHK総合 東京 | 1080p | skinred78/jp-iptv-epg |

当前共收录 1 个频道、1 条线路，其中 0 条位于“备用”分组。频道和线路以实际订阅列表为准。
<!-- CHANNELS:END -->

## 维护方式

### 上游项目与地址

以下公开项目用于收集和对照日本频道地址。它们是候选来源，具体采用的线路记录在 [`channels.json`](channels.json) 的 `source` 字段中；订阅只包含精选条目。

| 项目 | 播放列表 | 维护用途 |
| --- | --- | --- |
| [Free-TV/IPTV](https://github.com/Free-TV/IPTV) | [日本列表](https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_japan.m3u8) | 收集综合社区列表中的日本地上波及其他频道地址。 |
| [iptv-org/iptv](https://github.com/iptv-org/iptv) | [日本列表](https://iptv-org.github.io/iptv/countries/jp.m3u) | 对照新闻、免费流媒体电视（FAST）等频道，补充地上波以外的候选。 |
| [skinred78/jp-iptv-epg](https://github.com/skinred78/jp-iptv-epg) | [日本列表](https://skinred78.github.io/jp-iptv-epg/jp-playlist.m3u) | 对照 NHK 等日本频道地址及节目表信息。 |
| [MrKagesan/JP-IPTV](https://github.com/MrKagesan/JP-IPTV) | [JP.m3u](https://raw.githubusercontent.com/MrKagesan/JP-IPTV/main/JP.m3u) | 收集地上波、BS、CS 频道候选，逐条核对实际内容和播放表现。 |
| [rloim024/IPTV-jp](https://github.com/rloim024/IPTV-jp) | [jp.m3u](https://raw.githubusercontent.com/rloim024/IPTV-jp/main/jp.m3u) | 对照频道覆盖；多条地址可能共用同一个中转服务。 |
| [Jsan-PC/IPTV_JP](https://github.com/Jsan-PC/IPTV_JP) | [jp.m3u](https://raw.githubusercontent.com/Jsan-PC/IPTV_JP/main/jp.m3u) | 对照 Utako 系列聚合地址，按实际 URL 去重。 |
| [koneMorris1625/iptvNippon](https://github.com/koneMorris1625/iptvNippon) | [playlist.m3u](https://raw.githubusercontent.com/koneMorris1625/iptvNippon/main/playlist.m3u) | 收集 Primehome 系列线路，与其他中转来源分别评估。 |
| [DimaSvitenko2009/IPTV-JP](https://github.com/DimaSvitenko2009/IPTV-JP) | [JPIPTV.m3u](https://raw.githubusercontent.com/DimaSvitenko2009/IPTV-JP/main/JPIPTV.m3u) | 补充 Primehome 地址对照，使用前核对更新情况。 |
| [ytpit20218/Japan-IPTV](https://github.com/ytpit20218/Japan-IPTV) | [jp.m3u](https://raw.githubusercontent.com/ytpit20218/Japan-IPTV/main/jp.m3u) | 对照较早的 IP 直连地址，作为补充候选。 |

[`sources.json`](sources.json) 统一保存项目名称、列表地址、类型、用途和是否启用。另登记了 [tocotoco0013/japan-iptv-m3u8](https://github.com/tocotoco0013/japan-iptv-m3u8) 和 [vovanlocpro/IPTV-JPN](https://github.com/vovanlocpro/IPTV-JPN)，目前未启用自动上游检查；重新采用前应先确认列表地址、频道覆盖和视频可用性。

列表来源不一定是视频服务的提供方。多个项目也可能引用相同中转地址，因此项目数量、频道标签数量都不能直接代表可用频道或独立备用线路的数量。

### 选源与检查

自动维护从已启用的公开上游和额外候选池收集地址，通过精确频道 ID 或别名匹配常用地上波频道，并按 URL 去重。新闻专台、海外频道和子频道不会通过模糊名称混入主频道。每个频道最多检查 24 条候选，各中转来源轮流取样，避免重复地址占满检测额度。

线路必须连续两次通过视频检查，最多尝试三次：HLS 读取最近最多三个分片，持续 MPEG-TS 读取一段视频样本，由 `ffprobe` 获取视频信息，再用 `ffmpeg` 实际解码画面。HTML 页面、空列表、无法解码的视频、已结束的 HLS 列表，以及下载速度慢于播放时长的线路都不会通过检查。

读取速度按整段样本计算，允许 15% 加 0.5 秒的短时抖动余量；单个分片稍慢不会直接判为失效。持续 TS 的连接、解码耗时单独计量，避免把正常实时推送误判为慢速。

通过检查的现有线路优先保留，新线路优先选择较高分辨率。每个频道最多保留一条主线路和一条来自不同中转服务的备用线路。原线路失效而有可用替代时立即换源；没有替代时，连续两轮更新失败才移除，避免短暂故障造成频繁上下架。

自动检查确认的是视频可读取、可解码和读取速度，频道标签来自上游列表。它不鉴别节目画面、占位视频或中转广告，也不保证全天无中断；实际观看体验以播放器为准。

### 全自动更新与零提交污染边缘发布

`opl-hub-hk`（`opl-japan-iptv.timer`）每天北京时间 **07:15** 通过 `opl-netfleet` 日本出口（`loc=JP` 强校验）自动收集、解码检测并原子更新边缘订阅，不再向 Git 仓库产生每日自动提交。

每轮依次完成：同步主分支策略 → 校验日本出口（非 `JP` 出口直接中止并保留现有列表）→ 收集已启用上游 → 匹配频道并去重 → `ffprobe` + `ffmpeg` 连续两轮实际解码画面 → 选择主备线路 → 原子发布静态文件至 `https://dl.medopl.com/iptv/jp.m3u`、`https://dl.medopl.com/iptv/channels.json` 与 `https://dl.medopl.com/iptv/status.json`（`Cache-Control: public, max-age=300`）。

可变失败计数与每轮检测报告保存在宿主机 `/var/lib/opl-iptv/`，与 Git 工作区彻底解耦；仓库仅维护检测代码、上游清单（`sources.json`）、选源策略（`automation.json`）与种子基线（`channels.json` / `playlist.m3u`）。如果全部候选都检查失败，脚本保留上一版线上订阅且不发布空列表。

## 参与维护

日常选源和发布由自动更新脚本完成。开发者主要维护上游地址、频道匹配规则和检测策略，也可以添加额外候选地址，由后续自动更新检查。

| 文件 | 用途 |
| --- | --- |
| [`channels.json`](channels.json) | `channels` 为自动选出的发布线路，`candidates` 为额外候选池，`missing` 记录当前缺少的频道 |
| [`sources.json`](sources.json) | 上游列表及收集范围；`enabled` 控制是否参与收集和上游检查 |
| [`automation.json`](automation.json) | 目标频道、精确别名、确认次数、失败移除阈值、并发和候选额度 |
| [`automation-state.json`](automation-state.json) | 原线路连续失败计数，由自动更新维护 |
| [`playlist.m3u`](playlist.m3u) | 播放器订阅入口 |
| [`scripts/maintain.py`](scripts/maintain.py) | 上游收集、线路检查和清单生成 |
| [`scripts/update.py`](scripts/update.py) | 全自动收集、检测、选源和生成订阅 |

运行维护命令需要 Python 3.10+、curl，以及 FFmpeg 提供的 `ffprobe` 和 `ffmpeg`。

```sh
# 检查已启用的上游列表，收集登记来源中的候选地址
python3 scripts/maintain.py audit
python3 scripts/maintain.py discover

# 检查精选线路能否读取视频
python3 scripts/maintain.py check

# 完整自动选源，只生成报告
python3 scripts/update.py --dry-run

# 边缘零 Git 污染发布模式（将可变状态与静态产物写入外部目录）
python3 scripts/update.py --site opl-hub-hk-jp --state-dir /var/lib/opl-iptv --output-dir /var/www/dl-static/iptv

# 完整自动选源，更新本地种子基线和频道表
python3 scripts/update.py

# 单独生成订阅文件，并检查一致性
python3 scripts/maintain.py build
python3 scripts/maintain.py build --verify

# 检查维护脚本
python3 -m unittest discover -s scripts -p 'test_*.py'
```

| 报告 | 查看内容 |
| --- | --- |
| `reports/baseline-audit.json` | 上游是否可读取、频道标签覆盖、主要视频域名分布 |
| `reports/candidates.json` | 各来源的候选名称、URL 和 M3U 元数据 |
| `reports/health.json` | 精选线路的视频信息、读取耗时和错误 |
| `reports/update.json` | 自动更新的上游收集结果、逐条检测、选中线路和缺少的频道 |

这些报告保存在本地，不进入订阅。`audit` 和 `discover` 只读取已启用来源，不修改精选线路；`check` 只检测当前发布线路。`update.py` 才执行自动选源，`--dry-run` 会完成同样的网络检查和选择，但不修改发布文件或失败计数。

新增上游时同步更新 `sources.json` 和上面的来源表。新增目标频道时，在 `automation.json` 中填写频道 ID、名称和精确别名；额外地址可加入 `channels.json` 的 `candidates`，填写对应频道 ID、名称、URL 和来源。协议可通过 `transport` 指定为 `hls` 或 `mpegts`，未指定时由自动更新识别。频道表位于 README 的 `CHANNELS:START` / `CHANNELS:END` 标记之间，由脚本生成。

本地线路检查默认直接连接上游；如需代理，可通过环境变量 `IPTV_HTTP_PROXY` 指定 HTTP 代理，`--site` 用于标记检测环境。上游 `audit` 使用 curl，其代理设置遵循 curl 的环境变量。报告对应运行检查时的网络环境，选源时应结合实际播放器的表现。

在 [Manual dry-run stream diagnostic](https://github.com/gaofeng21cn/japan-iptv/actions/workflows/update.yml) 页面选择 **Run workflow** 可随时执行只读干跑诊断（不修改仓库分支），诊断结果位于运行页面的 `playlist-diagnostic-report` 附件中。

[Validate curated playlist](https://github.com/gaofeng21cn/japan-iptv/actions/workflows/check.yml) 在普通推送和 PR 时检查生成文件、维护脚本和已启用上游。自动更新也会在发布前运行脚本测试和生成一致性检查。

如果发现频道打不开、播放卡顿或内容不符，欢迎在 [Issues](https://github.com/gaofeng21cn/japan-iptv/issues) 中提供频道名称、播放器及大致发生时间，方便维护。
