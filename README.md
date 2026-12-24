# Astra Take Me Away

[简体中文](#简体中文) · [English](#english)　|　[新手安装](#快速开始) · [最新版本 · Releases](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest) · [使用说明](使用说明.md) · [Issues](https://github.com/zhaotingding/Astra_Take_me_away/issues)

**Windows x64** · Codex Desktop · v1.2.4

**[直接下载安装包 · Download for Windows (.exe)](https://github.com/zhaotingding/Astra_Take_me_away/releases/download/v1.2.4/Astra_Take_me_away-1.2.4-windows-x64.exe)**　[安装步骤](#快速开始) · [Installation guide](#quick-start)

## 简体中文

在 Codex 对话旁查看生成速度、上下文占用、账户额度和模型指纹。右键打开「视图模式」，可以从完整面板切到只占输入栏一行的统计条。

[额度守护](#额度守护) · [面板自定义](#面板自定义) · [模型指纹演示](#模型指纹演示)

![Astra Take Me Away v1.2.4 的完整面板、精简速率卡、独立悬浮胶囊和输入栏统计条](docs/images/astra-views-v1.2.4.png)

*图中使用演示数据。点击「查看构成」可展开上下文分类，点击闪电盾牌可配置额度守护。*

**v1.2.4** 切换对话时优先显示速度、指纹与用量，后台再补齐上下文分类。浮窗按需读取窗口控件，减少空闲重绘和重复读盘。速度曲线默认绿色，可在「面板设置」中自选颜色。

### 快速开始

**准备好一台 Windows x64 电脑，先安装并登录 Codex 桌面版。** 浮窗是独立的 Windows 程序。无需注册 GitHub、下载源码、安装 Python 或输入命令。

> **首次启动前请留意用量。** 新装默认开启自动抽检。安装或更新后，浮窗读到当前对话的推理档位时，可能立即发出一批请求，消耗订阅额度或产生自定义线路 API 费用。只想看用量时，打开浮窗的 **模型指纹 → 指纹配置 → 全部关闭**。已发出的请求仍可能计费。[额度守护](#额度守护)另有开关，默认关闭。

#### 第一步　下载 Windows 安装包

**[点这里直接下载 v1.2.4 安装包（约 95 MB）](https://github.com/zhaotingding/Astra_Take_me_away/releases/download/v1.2.4/Astra_Take_me_away-1.2.4-windows-x64.exe)**。下载开始后，直接看第二步。

想从 GitHub 找最新版？打开 [最新发布页](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)，往下滚动到 **Assets**（附件）。如果列表收起了，点左边的小三角展开。只点文件名以 **`-windows-x64.exe`** 结尾的那一行。下图蓝框标出了 v1.2.4 的安装包。

![GitHub 的 Assets 列表中，蓝框标出 Astra_Take_me_away-1.2.4-windows-x64.exe](docs/images/github-assets-v1.2.4.png)

`astra-windows-x64.json` 供更新器使用，`Source code` 和绿色 **Code → Download ZIP** 下载的是源码。安装时都用不到。

#### 第二步　双击安装

1. 在浏览器按 **Ctrl + J** 打开下载记录，找到 `Astra_Take_me_away-1.2.4-windows-x64.exe`。也可以在文件资源管理器的「下载」文件夹中找。
2. 双击安装包，保留默认安装位置，点击 **安装**。如果要换位置，请选一个新的空文件夹。
3. 安装结束时，保留勾选 **打开应用并进行基础设置**，点击 **完成**。看到「设置与更新」窗口就说明程序已启动。

#### 第三步　回到 Codex 看浮窗

切回 Codex 桌面版，打开一条已有对话。新装默认显示完整面板，主题跟随 Windows。下一次正常对话有用量记录后，即可看到速度和统计数据。

- **找不到浮窗？** 先将 Codex 切到前台。若之前点过「×」，点击输入栏里的速率条重新展开。若已退出，在桌面双击快捷方式，或从开始菜单搜索 `Astra_Take_me_away` 启动。
- **以后怎么升级？** 点击浮窗顶部的版本号检查更新，或点击蓝色下载箭头，再选「更新并重启」。升级保留个人设置。

<details>
<summary>自动抽检在什么时候发送请求？</summary>

默认在每天首次发送消息（含续聊）、每个新对话首轮触发，其余轮次按 20% 概率抽检。三个开关可单独关闭。同一轮只抽一批，每批并发 3 次，只有题目明确被拒时才为该组换语言补测一次，每批最多 6 次。升级保留开关和概率。

抽检按该轮记录的推理档位独立请求 Astra 6.3，不携带聊天正文。插件会核对服务商与本机配置。收到 `model_not_found` 时暂停该线路的自动抽检，手动抽测取得排名后恢复。[查看详细规则](使用说明.md#自动抽检)

</details>

### 额度守护

**重置后想自动发一条消息，还是做一次独立抽检？** 点击「账户额度」旁的闪电盾牌，分别设置 5 小时和 7 天两个周期。下图演示如何给 5 小时选 **HELLO**，给 7 天选 **独立抽检**，把检查间隔改成 1 分钟，最后点 **保存设置**。

[![额度守护操作演示，依次选择两个周期的动作、设置轮询间隔并保存](docs/images/astra-quota-guard-v1.2.4.gif)](docs/images/astra-quota-guard-v1.2.4.gif)

- **两个周期默认都关闭**，仅适用于本机 ChatGPT 订阅。可以只开其中一个。启用后默认每 30 秒只读查询一次，检测到提前重置也会执行。
- **HELLO** 单独发一条消息，**独立抽检** 并发取三组样本。两种动作都会消耗额度，不能提前重置额度。两个周期同时到点时只执行一次，优先抽检。
- 收起浮窗后守护仍生效。要停用，请将两个周期都改为「关闭」并保存。[查看额度守护说明](使用说明.md#额度与重置)

### 面板自定义

打开 **齿轮 → 面板设置 → 自定义显示与额度提示词**。左边改设置，右边看效果。动图里先隐藏用时和费用，再把曲线改成紫色，把「正常用」改为「按计划用」，最后只在小窗里隐藏额度提示。

[![面板自定义操作演示，显示项、曲线颜色和额度提示词随设置实时变化](docs/images/astra-customize-v1.2.4.gif)](docs/images/astra-customize-v1.2.4.gif)

- **按视图选模块**。完整面板、小 UI、精简速率卡分别设置。输入栏统计条与独立悬浮胶囊共用小 UI 设置。隐藏模块不会关闭后台抽检。
- **调整高度**。解锁位置后，拖动面板上边缘或下边缘，按模块收放。双击边缘可恢复全部已选模块。
- **自选颜色和措辞**。曲线可跟随主题，也能自选颜色。五档额度提示词每档最多 12 个字，清空可恢复该档默认值。设置自动保存，升级后沿用。

### 模型指纹演示

点击浮窗的「数字指纹」，可以在 **Dubias** 回看并复制三组样本，或选择 **[ModelBank](使用说明.md#modelbank-交叉复测)** 对照两套指纹库的评分。切到「指纹配置」可设置每日首轮、新对话和随机抽检。

<p align="center">
  <a href="docs/images/astra-fingerprint-v1.2.4.gif"><img src="docs/images/astra-fingerprint-v1.2.4.gif" width="560" alt="依次演示 Dubias 历史样本、ModelBank 同批双库评分和自动抽检配置。使用模拟数字与示例评分。"></a>
</p>

ModelBank 手动抽测需要 Edge 或 Chrome，三组数字由官网和 Dubias 分别评分。自动抽检与主浮窗指示灯仍使用 Dubias。**抽测会消耗额度，指纹排名无法证明后台模型身份。**

| 想了解什么 | 在浮窗里看哪里 |
| --- | --- |
| 为什么这一轮慢了？ | 「本轮实时」显示首 Token 延迟、模型与工具耗时估算，以及最近 10 轮速度趋势。 |
| 上下文快满了吗？ | 「上下文窗口」突出占用最多的三类内容，悬停查看 Token 数和比例。 |
| 额度用得快吗？ | 「账户额度」比较剩余额度和剩余时间，用深绿、浅绿、黄、淡红、大红五档提示使用节奏。Plus 的 5 小时窗口在上，7 天窗口在下。「费用估算」按公开单价估算美元费用。 |
| 本轮记录了什么模型和推理档位？ | 卡片第一行显示日志中的模型和推理强度。第二行显示本对话最近的独立抽检时间，有足够证据时，灯色对照 Dubias 第一候选和抽检目标。 |

**[AntTrail · 蚁径](https://github.com/zhaotingding/anttrail)**　第一次跑通测试，Agent 把步骤写成 Skill。换个对话或客户端，再说一句「跑测试」，下一位 Agent 就能按需自动加载这份经验。点击浮窗费用标题右侧的小蚂蚁图标查看介绍和项目链接。

<details>
<summary>以往版本更新 · v1.2.3 及更早版本</summary>

**v1.2.3** 拖动完整面板的上下边缘即可按模块收放，优先保留模型指纹、实时速度和账户额度。在「面板设置」中可分别选择三组视图的显示项并改写五档额度提示词。Windows 登录改用启动文件夹快捷方式，Codex 重开后浮窗会重新连接。修复商店版 Codex 内置 CLI 可能被旧缓存遮蔽的问题，感谢 [@tjut-zjb 的 PR #1](https://github.com/zhaotingding/Astra_Take_me_away/pull/1)。

**v1.2.2** 小窗会避开覆盖它的前台应用，切回 Codex 恢复上次手动展开或收起的状态。额度提示改用常规字重，四种视图都能显示后台收到的下载图标。切换到缺少本机日志的对话时保留账户额度，仅显示已确认归属的对话记录。费用区的小蚂蚁可打开 AntTrail。

切回原生登录后，符合条件的 `custom` 线路可交给 Codex 解析默认地址。Dubias 在预检阶段停止时，按钮旁显示原因，历史标明模型请求为 0 次。[抽检线路说明](使用说明.md#自动抽检)

**v1.2.1** 右上角 × 只收起浮窗。右键选择「彻底退出插件」才会停止后台程序，可从桌面或开始菜单重新启动。安装版约每 10 分钟检查一次稳定版，发现新版本时各视图都会显示一个可点击的蓝色下载箭头。

**v1.2.0** 输入栏直接显示模型判定、速度和额度提示。单击可在上次保存的位置展开，顶部方框一键收起，右键可固定。新增每日首轮抽检，续聊也适用。抽检会核对对话服务商与本机配置，模型不可用时暂停该线路。

**v1.1.6** 指纹灯旁直接显示「一致 · 较为可信」等完整判定。额度条分五档提示使用节奏。任一自动抽检开关开启时，每次安装或更新后读到对话档位会自动抽检一批，消耗 Codex 额度。

**v1.1.5** 新装默认常驻完整面板，跟随 Windows 应用主题。放大读数，修正蓝色倒计时圆环，抽检历史新增「较为可信」与「相当可信」两级。先开浮窗再首次登录也会应用抽检默认值。

**v1.1.4** 右键选择「关于本插件」可直达仓库主页。「刷新额度快照」会重读最近的本地日志，Plus 的 5 小时与 7 天额度分别更新。系统限制符号链接时，抽检自动沿用原登录目录，全局 `AGENTS.md` 可能随请求发送，详情中会标明。

**v1.1.3** 在「Dubias 数字指纹」查看最近一次抽检的三组数字，逐组复制或点击「本地计分」复算。两页历史都能点选批次，最近 30 批的数字只保存在本机。失败组保留原位置，旧版没有保存的样本不会自动补测。

</details>

[使用说明](使用说明.md) · [协作规范](AGENTS.md) · [开发与发布](installer/RELEASE.md) · [第三方组件](installer/THIRD-PARTY.md)

## English

Astra Take Me Away is a floating monitor for Codex Desktop on Windows. Track speed, context usage, quota and model fingerprints. Right-click the HUD to switch between the full panel, compact card, floating pill and input strip.

[Install on Windows](#quick-start) · [Four views](docs/images/astra-views-v1.2.4.png) · [Quota Guard demo](docs/images/astra-quota-guard-v1.2.4.gif) · [Customization demo](docs/images/astra-customize-v1.2.4.gif) · [Fingerprint demo](docs/images/astra-fingerprint-v1.2.4.gif)

*The screenshots and animation use sample data. In the full panel, select 查看构成 for a context breakdown or the shield icon to configure Quota Guard.*

**v1.2.4** When you switch chats, the HUD shows speed, fingerprint status and usage first, then fills in the context breakdown in the background. It scans window controls on demand, reduces idle redraws and reuses unchanged log data. The speed chart defaults to green. Choose a different color in Panel Settings.

In Digital Fingerprint, choose Dubias or [ModelBank](使用说明.md#modelbank-交叉复测). A manual ModelBank check requires Edge or Chrome and scores the same three responses on the ModelBank page and locally with Dubias. Automatic probes and the main indicator still use Dubias. Rankings alone cannot establish which model served a chat.

**[Customize the panel](docs/images/astra-customize-v1.2.4.gif)** from the gear menu under 面板设置 → 自定义显示与额度提示词. Pick modules separately for the full panel, mini views and compact card. Change the chart color and edit the five quota messages. Settings are saved automatically and survive upgrades.

**[Quota Guard](docs/images/astra-quota-guard-v1.2.4.gif) is off by default.** Click the lightning shield to choose HELLO or an independent probe separately for the 5-hour and 7-day windows. When enabled, the HUD checks subscription limits every 30 seconds by default and also responds to early resets. The check is read-only. Both actions consume quota. Select 保存设置 (Save) to apply your choices. Quota Guard requires a local ChatGPT subscription and has its own controls, separate from automatic chat probes.

| Question | Where to look in the Chinese interface |
| --- | --- |
| Why was this turn slow? | **本轮实时** shows time to first token, estimated model and tool time, and speed across the last ten turns. |
| What fills the context window? | **上下文窗口** highlights the three largest categories. Hover over a segment for token counts and percentages. |
| Am I using quota too quickly? | **账户额度** compares the share of quota left with the share of time left. The bar runs from dark green for the largest surplus through light green, yellow and light red to bright red for the largest shortfall. For Plus, the 5-hour window appears above the 7-day window. **费用估算** estimates costs in USD using public rates. |
| What model and reasoning effort were recorded? | The card shows the logged model and effort above the last independent probe time for this chat. The light compares the leading candidate with the probe target when evidence is sufficient. |

### Quick start

Install and sign in to Codex Desktop on **Windows x64** first. This is a standalone Windows app. No GitHub account, source code, Python installation or terminal is required.

> Automatic probes are enabled on a fresh install and may use quota as soon as the app detects a chat’s reasoning setting. Custom providers may charge API fees. For monitoring only, choose **模型指纹 → 指纹配置 → 全部关闭** in the HUD. Requests already sent can still count toward usage.

1. **[Download the v1.2.4 Windows installer directly (about 95 MB)](https://github.com/zhaotingding/Astra_Take_me_away/releases/download/v1.2.4/Astra_Take_me_away-1.2.4-windows-x64.exe)**. For newer versions, open the [latest release](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest), scroll to **Assets**, expand it and select the file ending in `-windows-x64.exe`. [See the highlighted file](docs/images/github-assets-v1.2.4.png). Skip the JSON file and source archives.
2. **Run the installer.** Press **Ctrl + J** in your browser to find the download, or open your Downloads folder. Double-click the EXE. Keep the default folder and click **安装** (Install).
3. **Launch the app.** Leave **打开应用并进行基础设置** checked and click **完成** (Finish). When the settings window opens, switch back to Codex Desktop and open an existing conversation.
4. **Find the HUD.** Click the speed strip to reopen a collapsed panel. If the app has exited, search for `Astra_Take_me_away` in Start or double-click its desktop shortcut. For updates, click the version number or blue arrow, then **更新并重启** (Update and restart).

**Automatic probes consume quota.** Probes check the chat provider against the active local configuration. Custom providers may incur API charges. A `model_not_found` error pauses automatic probes for that provider until a manual probe returns a ranking. By default, the first message each local day (including in an existing chat) and the first turn of each new chat trigger a probe. Other turns have a 20% chance. Each option can be disabled separately. With any switch enabled, the first known chat effort after installation or an update triggers one batch. Automatic probes for the same turn share this batch. Each batch starts three requests concurrently. Only a prompt rejection triggers one replacement in another language for that sample, up to six requests per batch. Existing switches and probabilities are preserved. For local monitoring only, choose 模型指纹 → 指纹配置 → 全部关闭 (disable all). Each probe requests Astra 6.3 at the logged reasoning effort without sending chat text. It cannot establish which model or compute budget served the original response.

**[AntTrail](https://github.com/zhaotingding/anttrail)** lets an agent save a working setup as a project skill. An agent in a new chat or another client can load the steps when needed, cite the source, and update them as the project changes. Click the ant icon beside the cost heading for details and a link to the project.

<details>
<summary>Previous releases · v1.2.3 and earlier</summary>

**v1.2.3** Drag the top or bottom edge to fit the panel to your workspace. Choose which modules to show in each view and customize all five quota messages. A Windows Startup shortcut launches the HUD at sign-in. It reconnects when Codex reopens. Thanks to [@tjut-zjb for PR #1](https://github.com/zhaotingding/Astra_Take_me_away/pull/1), the HUD can find the CLI bundled with the Microsoft Store app even when the cache is stale.

**v1.2.2** The input strip and floating capsule hide when another foreground window covers them. The HUD remembers manual expansion and collapse, uses regular weight for pace hints and shows the download icon in all four views. Account quotas stay visible when a chat has no local log. Chat history requires a confirmed match. The ant icon opens AntTrail.

Dubias now lets Codex resolve the default endpoint for a matching custom provider using native sign-in when no address or conflicting override is configured. Manual and automatic checks show routing errors beside the probe button and record zero model requests when preflight stops.

**v1.2.1** The × button collapses the panel. To quit, right-click and select 彻底退出插件. Restart it from the desktop or Start menu. The installed app checks for releases about every 10 minutes. A blue download arrow appears in all views when a new version is available.

**v1.2.0** The input strip shows the model verdict, speed and quota pace. Click to open the panel at its saved position, use the square to collapse it or right-click to pin it. The first message of each day can trigger a probe even in an existing chat. Probes now check the chat provider against the local configuration and pause that provider if the model is unavailable.

**v1.1.6** The fingerprint badge now shows both the match result and its confidence level. Quota bars use five colors to show spending pace. With automatic probes enabled, each install or update triggers one batch once the chat’s reasoning effort is available. This uses Codex quota.

**v1.1.5** The full panel now stays open by default and follows the Windows app theme on new installations. This release enlarges text, corrects the countdown ring and adds two confidence levels to probe history. Default probes also work when you sign in for the first time after opening the HUD.

**v1.1.4** Right-click the HUD and choose 关于本插件 to open the repository. Refreshing quota now rereads recent local logs and updates the Plus 5-hour and weekly windows independently. If symbolic links are restricted, probes automatically use the original login directory. History details indicate when global `AGENTS.md` instructions may be included.

**v1.1.3** View the latest three samples in Dubias 数字指纹. Copy each sequence or use 本地计分 to rescore it offline. Select a batch in either history table to inspect its samples. Up to 30 batches are kept locally. Failed samples keep their original positions and missing historical samples are never regenerated automatically.

</details>

[User guide (中文)](使用说明.md) · [Contribution guidelines (中文)](AGENTS.md) · [Development and release (中文)](installer/RELEASE.md) · [Third-party notices](installer/THIRD-PARTY.md)

---

Based on [Codex Usage Meter](hud/LICENSE) and [Dubias / lmfpd](dubias/LICENSE.lmfpd).
