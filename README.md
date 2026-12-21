# Astra Take Me Away

[简体中文](#简体中文) · [English](#english)　|　[Releases](https://github.com/zhaotingding/Astra_Take_me_away/releases) · [Issues](https://github.com/zhaotingding/Astra_Take_me_away/issues)

**Windows x64** · Codex Desktop · v1.1.2

## 简体中文

在 Codex 对话旁查看生成速度、上下文占用和剩余额度。展开浮窗，可以追踪一轮对话的时间花在哪里、哪些内容占用了上下文，以及用量日志里的模型是否与当时的设置一致。

**v1.1.2** 自动和手动抽检均并发采集 3 组数字，独立请求隔离个人和项目的 `AGENTS.md` 指令。历史记录显示有效组数、第一候选的库内置信度和判定。样本不全、缺少校准概率或候选接近时亮黄灯，避免把不确定的排名当成模型切换。

| 想了解什么 | 在浮窗里看哪里 |
| --- | --- |
| 为什么这一轮慢了？ | 「本轮实时」显示首 Token 延迟、模型与工具耗时估算，以及最近 10 轮速度趋势。 |
| 上下文快满了吗？ | 「上下文窗口」突出占用最多的三类内容，悬停查看 Token 数和比例。 |
| 额度用得快吗？ | 「账户额度」比较剩余额度和剩余时间，用绿、黄、红提示使用节奏。Plus 的 5 小时窗口在上，7 天窗口在下。「费用估算」按公开单价估算美元费用。 |
| 本轮记录了什么模型和推理档位？ | 卡片第一行显示日志中的模型和推理强度。第二行显示本对话最近的独立抽检时间，有足够证据时，灯色对照 Dubias 第一候选和抽检目标。 |

### 快速开始

1. 打开 [Releases](https://github.com/zhaotingding/Astra_Take_me_away/releases)，在正式版附件里下载 `Astra_Take_me_away-<版本>-windows-x64.exe`。如果没有附件，说明安装包尚未发布。
2. 运行安装包，选择安装位置和主题。安装版已包含所需的 Python 和 Node.js 运行环境。
3. 进入 Codex 桌面版的对话，展开浮窗查看详情。点击顶部版本号可以检查更新。

**自动抽检会消耗额度。** 首次启动时，已登录且没有保存过设置的用户默认抽检每个新对话的首轮，后续每轮独立抽检概率为 20%。每次命中并发请求 3 次。只有题目明确被拒时，才为该组换语言补测 1 次，每批最多 6 次请求。升级保留开关和概率。只需本地监测时，在「模型指纹 → 自动抽检」点「全部关闭」。抽检按该轮记录的推理档位独立请求 Astra 6.3，不携带聊天正文，结果无法证明原回答使用的模型或算力。

**[AntTrail · 蚁径](https://github.com/zhaotingding/anttrail)**　第一次跑通测试，Agent 把步骤写成 Skill。换个对话或客户端，再说一句「跑测试」，下一位 Agent 就能按需自动加载这份经验。点击浮窗费用标题右侧的 AntTrail 查看介绍和项目链接。

[使用说明](使用说明.md) · [协作规范](AGENTS.md) · [开发与发布](installer/RELEASE.md) · [第三方组件](installer/THIRD-PARTY.md)

## English

Astra Take Me Away is a floating monitor for Codex Desktop on Windows. Expand it beside a conversation to see where time went, what fills the context window, and whether local usage records match the model settings for each turn.

**v1.1.2** Automatic and manual probes collect three samples concurrently. Independent requests exclude global and project `AGENTS.md` instructions. History shows the valid sample count, confidence within the reference bank and the verdict. A yellow light flags incomplete samples, missing calibration or inconclusive rankings.

| Question | Where to look in the Chinese interface |
| --- | --- |
| Why was this turn slow? | **本轮实时** shows time to first token, estimated model and tool time, and speed across the last ten turns. |
| What fills the context window? | **上下文窗口** highlights the three largest categories. Hover over a segment for token counts and percentages. |
| Am I using quota too quickly? | **账户额度** compares the share of quota left with the share of time left. Green means extra capacity, yellow means on pace, and red means slow down. For Plus, the 5-hour window appears above the 7-day window. **费用估算** estimates costs in USD using public rates. |
| What model and reasoning effort were recorded? | The card shows the logged model and effort above the last independent probe time for this chat. The light compares the leading candidate with the probe target when evidence is sufficient. |

### Quick start

1. Open [Releases](https://github.com/zhaotingding/Astra_Take_me_away/releases) and download `Astra_Take_me_away-<version>-windows-x64.exe` from a stable release. If no installer is listed, the binary is still pending publication.
2. Run the installer, choose a folder, and select a theme. Python and Node.js are bundled.
3. Open a conversation in Codex Desktop and expand the overlay. Click the version number to check for updates.

**Automatic probes consume quota.** On first launch, signed-in users with no saved settings get one probe on the first turn of each new chat and a 20% chance on each later turn. Each batch starts three requests concurrently. Only a prompt rejection triggers one replacement in another language for that sample, up to six requests per batch. Existing switches and probabilities are preserved. For local monitoring only, choose 模型指纹 → 自动抽检 → 全部关闭 (disable all). Each probe requests Astra 6.3 at the logged reasoning effort without sending chat text. It cannot establish which model or compute budget served the original response.

**[AntTrail](https://github.com/zhaotingding/anttrail)** lets an agent save a working setup as a project skill. An agent in a new chat or another client can load the steps when needed, cite the source, and update them as the project changes. Click AntTrail beside the cost heading for details and a link to the project.

[User guide (中文)](使用说明.md) · [Contribution guidelines (中文)](AGENTS.md) · [Development and release (中文)](installer/RELEASE.md) · [Third-party notices](installer/THIRD-PARTY.md)

---

Based on [Codex Usage Meter](hud/LICENSE) and [Dubias / lmfpd](dubias/LICENSE.lmfpd).
