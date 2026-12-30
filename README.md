<p align="center">
  <strong>Language / 语言：</strong>
  <a href="#简体中文">简体中文</a> &nbsp;|&nbsp; <a href="#english">English</a>
</p>

# Astra Take Me Away

**Windows x64** · Codex Desktop · v1.4.2

---

## 简体中文

在 Codex 桌面版对话旁实时查看生成速度、上下文占用、剩余额度和模型指纹。

**Windows 正式版** · [让鱼群游过代码，或把整个 Codex 窗口变成星图。](#codex-全局主题)

本版优先使用随包的 Rust 采集器跟随窗口，异常时自动切回 C#。改进了同名对话识别和长首包等待时的测速估算。无需另装 Rust。

**目录导航：** [快速开始](#快速开始) · [界面预览](#界面预览)（[Codex 全局主题](#codex-全局主题) · [精选主题](#精选主题) · [三种视图](#三种视图) · [额度守护](#额度守护) · [面板自定义](#面板自定义) · [模型指纹](#模型指纹)）· [注意事项](#注意事项) · [转载与署名](#转载与署名) · [使用说明](使用说明.md) · [版本记录](https://github.com/zhaotingding/Astra_Take_me_away/releases) · [反馈问题](https://github.com/zhaotingding/Astra_Take_me_away/issues)

### 快速开始

> [!IMPORTANT]
> **需要代理时**，可在「设置与更新 → 抽检代理」选择 Windows 系统代理或自定义 HTTP 代理，无需开启 TUN。能直连可跳过。

1. **[下载已发布的 Windows 安装包 · EXE](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)**：在 **Assets** 里选不带 `delta` 的 Windows x64 安装包。
2. **安装**：在浏览器按 `Ctrl + J` 找到 `.exe`，双击运行，按默认选项点「安装」→「完成」。
3. **看浮窗**：打开并登录 Codex 桌面版，进入对话。生成回复时即可看到实时速度、额度与模型状态。

<details>
<summary>下载不了？看图找安装包</summary>

打开 [最新发布页](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)，往下找到 **Assets**，点小三角展开。选 **`Astra_Take_me_away-版本号-windows-x64.exe`**（不带 `delta`），无需注册 GitHub、下载源码或安装 Python（下图以旧版文件名示意）。

![GitHub 附件列表，蓝框标出 Windows 安装包](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/github-assets-v1.2.4.png)

</details>

<details>
<summary>抽检连接超时，或者看不到浮窗？</summary>

- **使用内网 VPN** 时可保留原有路由。先试「Windows 系统代理」。如果 CLI 不支持或仍然超时，选择「自定义 HTTP 代理」并填写代理客户端实际的 HTTP 或混合端口。[抽检代理说明](使用说明.md#抽检代理)
- **只看到设置窗口？**：双击桌面快捷方式，按「设置与更新」中的连接提示操作，遇到采集故障可点「重试采集」。浮窗收起时，单击 Codex 输入栏统计条即可展开。

</details>

### 界面预览

#### Codex 全局主题

**Windows 正式版** · [查看 v1.4.2 更新说明](https://github.com/zhaotingding/Astra_Take_me_away/releases/tag/v1.4.2)

右键浮窗，打开 **外观主题 → Codex 全局主题**。全局主题和浮窗皮肤分别保存，你可以让鱼群游过代码，也可以在星空下放一个海洋浮窗。两种场景都不阻挡点击。下图截自 Windows 版 Codex 的新聊天页，已遮挡个人信息。

**海洋世界** · 选用浅色底，阳光从窗口上沿穿过水面。小鱼从窗边游入，在对话区渐渐淡出。看看两个底角的珊瑚、海草和细沙。

![海洋世界实机截图，水面和阳光横跨窗口顶部，气泡和珊瑚分布在浅蓝色背景中](docs/images/astra-global-ocean.png)

**星空典藏** · 选用深色底，星图随时间和观测地变化。默认观测地为北京，可手动输入经纬度。**显示星座连线** 和 **显示星座名称** 可以分别切换。想只看星点和流星？关闭这两项，保留 **全局动效** 即可。

![星空典藏实机截图，深色的 Codex 新聊天页上可见星点和星座连线](docs/images/astra-global-cosmos.png)

**已知问题**　部分设备上星空的左侧栏和顶部仍比正文偏灰。边缘校色只能减轻色差，无法保证全窗一致。

<details>
<summary>如何切换或恢复配色？</summary>

1. 首次安装请下载[最新正式版](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)。已有安装可在 **设置与更新** 中检查更新。
2. 点击 **海洋世界** 或 **星空典藏** 后，Astra 会备份并应用配色。保存工作后点 **重启 Codex**，或点 **稍后** 保留选择。只在主动选择全局主题时询问。
   提示框中的 **浮窗背景透明** 默认勾选，适用于全部浮窗皮肤。若背后的文字影响阅读，取消勾选即可，切换主题后也会记住。
3. 选择 **关闭** 或正常退出 Astra 会自动恢复原配色。若窗口未立即变色，下次打开 Codex 时生效。

</details>

#### 精选主题

右键浮窗选择 **外观主题 → UI 界面主题**，或点击主题图标快速轮换。未设置时默认使用海洋世界，升级保留你的选择。下方动图使用演示数据，背景插画仅用于展示。

**海洋世界**　气泡从浮窗两侧升起。读数为 **57.8 tok/s** 时，5 是小丑鱼，7 是鲨鱼，8 是章鱼。冲浪手标记最新速率，生成加速时鲨鱼现身。水族箱显示上下文构成，小海龟沿潮汐环倒计时。

![海洋世界动图，海洋动物组成速率数字，鲨鱼出现在冲浪手身后](docs/images/astra-feature-ocean-zh.webp)

**星空典藏**　星星连成速率数字，流星划过面板，彗尾沿速率曲线渐隐。仙后座和北斗七星分别显示 5 小时和 7 天的剩余额度，亮起的连线越长，剩余额度越多。

![星空典藏动图，星点连成速率数字，下方放大仙后座和北斗七星的额度连线](docs/images/astra-feature-cosmos-zh.webp)

**森林像素**　速率以像素数字显示。生成越快，树叶和花瓣飘落得越快。小狐狸站在最新一轮的速率阶梯上。蘑菇显示指纹判定，瓢虫沿年轮倒计时，松鼠随额度使用节奏变化。

![森林像素动图，树叶和花瓣从像素数字旁飘落，狐狸站在速率阶梯最右端](docs/images/astra-feature-forest-zh.webp)

**蒸汽时代**　等待首个 Token 时，黑铁滚轮持续转动，收到读数后停在当前速率。棉纸记录仪画出最近十轮的曲线。气泡液柱显示上下文构成和剩余额度，红色指针指示重置时间。

![蒸汽时代动图，黑铁滚轮转动后显示速率，记录笔沿棉纸曲线移动](docs/images/astra-feature-industrial-zh.webp)

<details>
<summary>对比全部九款主题</summary>

标注「打磨中」的主题也可以使用。自适应反色单列。

![海洋世界、星空典藏、森林像素、蒸汽时代、曜石琉璃、霓虹战术、凝霜浅雾、奶油暖纸、波普贴纸](docs/images/astra-themes-zh.png)

</details>

#### 三种视图

以下四组动图依次展示 **海洋世界、星空典藏、森林像素、蒸汽时代**。顶部横线标出当前主题，金框标出操作位置。所有读数和抽检结果均为演示数据。

右键浮窗，选择 **视图**，即可切换 **输入栏统计条**、**独立悬浮胶囊** 和 **常驻完整面板**。下方动图录自旧版，其中的精简速率卡已并入完整面板。

![四个主题依次展示完整面板、精简速率卡、独立悬浮胶囊和输入栏统计条](docs/images/astra-views-zh.webp)

#### 额度守护

在 **显示设置 → 显示 → 完整面板** 勾选 **账户额度**，点击面板的 **额度守护**，分别设置 5 小时和 7 天额度重置后的动作。选择轮询间隔，再点 **保存设置**。默认关闭，启用后自动发送会消耗额度。[了解额度与重置规则](使用说明.md#额度与重置)

![四个主题中的额度守护设置，分别选择 HELLO、独立抽检和轮询间隔](docs/images/astra-quota-guard-zh.webp)

#### 面板自定义

新用户的完整面板默认只显示 **模型指纹** 和 **实时速度**。点浮窗右上角 **齿轮 → 显示设置…**。在 **显示** 中锁定位置或勾选模块，在 **外观** 中调整曲线颜色、数字样式和动效，在 **提醒** 中设置上下文压缩阈值与五档额度提示词。设置自动保存，升级后保留。

![四个主题的显示设置，隐藏费用估算、切换曲线颜色并查看提醒选项](docs/images/astra-customize-zh.webp)

#### 模型指纹

点击完整面板顶部的 **数字指纹**，可在 **Dubias** 回看抽检记录和三组数字样本，切换到 **[ModelBank](使用说明.md#modelbank-交叉复测)** 对照同一批回复的双库评分。打开 **抽检设置** 可调整自动抽检，展开 **逐轮核对** 可查看每轮请求记录。

![四个主题的模型指纹演示，查看模拟抽检记录、双库评分、抽检设置和逐轮核对](docs/images/astra-fingerprint-zh.webp)

### 注意事项

- **自动抽检默认开启且消耗额度**：[自动抽检](使用说明.md#自动抽检)默认覆盖每日首轮、新对话首轮及 20% 随机轮次。每次触发会消耗订阅额度或产生 API 费用（含被拒换语言补测与存疑/不一致时的 ModelBank 原题复核，单次触发最多 12 次请求，绝不发送聊天正文）。若只需免费查看速度与额度统计，请点浮窗顶部 **数字指纹 › → 抽检设置 → 全部关闭**。
- **额度守护默认关闭**：开启任一周期后，额度重置时自动发送 `HELLO` 或执行独立抽检同样会消耗额度；停用时将两个周期设回「关闭」并保存即可。
- **ModelBank 检测环境**：一键取题与双库对照需本机已安装 Microsoft Edge 或 Google Chrome。抽检默认跟随对话模型，推理强度默认为中档。在「抽检设置」可固定型号、调整抽检强度或关闭自动复核。
- **指纹判定边界**：数字指纹排名仅反映独立采样在候选库内的相对相似度，仅供参考，无法证明后台实际服务当前对话的模型身份或推理算力。

### 转载与署名

本项目由 [zhaotingding](https://github.com/zhaotingding) 基于 [yydmw7 的 Codex TokenY1 统计浮窗](https://github.com/yydmw7/codex-tokeny1-meter) 二次开发。转载或分发本项目源码及其衍生版本时，请完整保留 [MIT 版权与许可声明](LICENSE)，并在项目主页或发布说明中同时注明两位作者及项目链接：

> 原作 — [Codex TokenY1 统计浮窗](https://github.com/yydmw7/codex-tokeny1-meter) by **yydmw7**（[v0.20.0](https://github.com/yydmw7/codex-tokeny1-meter/tree/v0.20.0/plugins/codex-usage-meter)）<br>
> 二次开发 — [Astra Take Me Away](https://github.com/zhaotingding/Astra_Take_me_away) by **zhaotingding**

数字指纹库采用 [Dubias / lmfpd](https://github.com/Ikaleio/dubias)，分发时请保留其[许可声明](dubias/LICENSE.lmfpd)。感谢 [@tjut-zjb](https://github.com/zhaotingding/Astra_Take_me_away/pull/1) 修复微软商店版 CLI 定位问题。

相关链接：[AntTrail · 蚁径](https://github.com/zhaotingding/anttrail) · [协作规范](AGENTS.md) · [开发与发布](installer/RELEASE.md) · [第三方组件](installer/THIRD-PARTY.md)

---

## English

Monitor live generation speed, context window usage, remaining quota, and model fingerprints right beside Codex Desktop on Windows x64.

**Windows v1.4.2** · [Watch fish swim past your code or turn the whole Codex window into a star map.](#codex-global-themes)

**Contents:** [Quick Start](#quick-start) · [UI Preview](#ui-preview) ([Codex global themes](#codex-global-themes) · [Featured themes](#featured-themes) · [Three views](#three-views) · [Quota Guard](#quota-guard) · [Panel Customization](#panel-customization) · [Model Fingerprints](#model-fingerprints)) · [Notes](#notes) · [Attribution & License](#attribution--license) · [User Guide (ZH)](使用说明.md) · [Releases](https://github.com/zhaotingding/Astra_Take_me_away/releases) · [Issues](https://github.com/zhaotingding/Astra_Take_me_away/issues)

### Quick Start

> [!IMPORTANT]
> **Using a proxy?** Open **Settings & updates → Probe proxy** to use the Windows system proxy or a custom HTTP proxy without TUN. Skip this if you connect directly.

1. **[Download the published Windows installer · EXE](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)**: Under **Assets**, choose the Windows x64 installer without `delta` in its name.
2. **Install**: Press `Ctrl + J` in your browser to locate the `.exe`, double-click it, and keep the default options (**安装 / Install** → **完成 / Finish**).
3. **View the HUD**: Open and sign in to Codex Desktop, then enter a chat. Live token speed, quota, and fingerprint status appear automatically as replies stream.

<details>
<summary>Having trouble downloading? Find the installer in Assets</summary>

Open the [latest release page](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest), scroll down to **Assets**, and expand the triangle if needed. Choose **`Astra_Take_me_away-VERSION-windows-x64.exe`** without `delta`. No GitHub account, source clone or Python installation is required. The screenshot shows an older release.

![GitHub release Assets list highlighting the Windows x64 EXE installer](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/github-assets-v1.2.4.png)

</details>

<details>
<summary>Probes timing out or the HUD missing?</summary>

- **Using an intranet VPN?** Keep your current routing rules. Try **Windows system proxy**. If the CLI lacks support or probes still time out, choose **Custom HTTP proxy** and enter your proxy client's HTTP or mixed port.
- **Only the Settings window opened?**: Double-click the desktop shortcut and check the capture status message under Settings & Updates; click **Retry capture** (`重试采集`) if needed. When the HUD is collapsed, click the compact strip on the Codex input bar to expand it.

</details>

### UI Preview

#### Codex global themes

**Windows stable release** · [See what’s new in v1.4.2](https://github.com/zhaotingding/Astra_Take_me_away/releases/tag/v1.4.2)

This version follows windows with a bundled Rust collector and automatically falls back to C# on failure. It improves matching for chats with identical titles and speed estimates after long initial waits. No Rust installation is needed.

Right-click the HUD and open **Theme → Codex global theme**. Astra saves the window and HUD themes separately, so you can pair an Ocean panel with a starry sky. Click through either scene as you work. These screenshots show the new chat screen in Codex for Windows with the interface set to Chinese. Personal details are masked.

**Ocean** · Sunlight filters through the surface at the top of the light window. A school of fish swims in from the edge and fades as it reaches the conversation. Look for coral and seagrass in the lower corners.

![Ocean in Codex for Windows with sunlight streaming down from the surface, bubbles and coral](docs/images/astra-global-ocean.png)

**Deep Cosmos** · On a dark background, the star map follows the time and your observing location. It starts in Beijing, or you can enter your own coordinates. Toggle **Show constellation lines** and **Show constellation names** independently. For stars and meteors alone, turn both off and leave **Global effects** on.

![Deep Cosmos in Codex for Windows with stars and constellation lines across the dark window](docs/images/astra-global-cosmos.png)

**Known issue**　In Deep Cosmos, the sidebar and title bar can still look grayer than the chat on some devices. Edge correction may only partially reduce the difference.

<details>
<summary>How do I switch colors or restore my original palette?</summary>

1. For a new installation, start with the [latest stable release](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest). Existing users can check for updates in **Settings & updates**.
2. Selecting Ocean World or Deep Cosmos backs up your original colors and applies the palette. Save your work and choose **Restart Codex**, or select **Later**. Only a manual theme selection shows this prompt.
   **Transparent HUD background** is on by default for all HUD skins. Clear the checkbox if text underneath makes the HUD hard to read. Astra remembers your choice across themes.
3. Choose **Off** or quit Astra normally to restore your original colors. If the window stays unchanged, reopen Codex to load them.

</details>

#### Featured themes

Right-click the HUD and choose **Theme → HUD theme**, or click the theme icon to cycle through the options. Ocean is the default. Updates keep your choice. The animations below use demo data. The illustrated backdrops are for the preview only.

**Ocean** — Bubbles rise along the edges of the HUD. At **57.8 tok/s**, a clownfish forms the 5, a shark the 7, and an octopus the 8. A shark joins the surfer on the chart as generation speeds up. The aquarium shows what fills your context window, and a turtle circles each reset timer.

![Ocean animation showing sea creatures forming the speed digits and a shark following the surfer on the chart](docs/images/astra-feature-ocean-en.webp)

**Deep Cosmos** — Stars connect to form each digit. Shooting stars cross the HUD as a comet traces your speed history. Cassiopeia shows your five-hour quota and the Big Dipper shows your weekly quota. Longer illuminated lines mean more quota left.

![Deep Cosmos animation with stars forming the speed digits and close-ups of the two quota constellations](docs/images/astra-feature-cosmos-en.webp)

**Forest Pixel** — Leaves and petals fall faster around the pixel-art digits as generation speeds up. A fox marks the latest turn on a staircase of grass. A mushroom shows the fingerprint verdict, ladybugs circle the reset timers, and squirrels reflect how quickly you use your quota.

![Forest Pixel animation with falling leaves, pixel-art digits and a fox on the last step of the speed chart](docs/images/astra-feature-forest-en.webp)

**Steam Age** — Cast-iron drums spin while you wait for the first token, then settle on the current speed. A pen traces the last ten turns on paper. Bubbles rise in glass tubes that show context usage and remaining quota. Red pointers track time to reset.

![Steam Age animation with spinning speed drums and a recording pen tracing the last ten turns](docs/images/astra-feature-industrial-en.webp)

<details>
<summary>Compare all nine themes</summary>

Themes marked **WIP** are also available to try. Adaptive contrast is listed separately.

![Ocean, Deep Cosmos, Forest Pixel, Steam Age, Obsidian, Cyber HUD, Frost, Cream Paper, Pop Sticker](docs/images/astra-themes-en.png)

</details>

#### Three views

Each animation cycles through **Ocean, Deep Cosmos, Forest Pixel and Steam Age**. The underline marks the current theme. Gold outlines highlight controls. All readings and probe results use demo data.

Right-click the HUD and choose **View** to switch between the **Input strip**, **Floating pill** and **Full panel**. The animation below shows an earlier release. The compact card has since been retired, and existing users of that view switch to the full panel.

![Full panel, compact card, floating pill and input strip in all four themes](docs/images/astra-views-en.webp)

#### Quota Guard

Enable **Quota** under **Display settings → Display → Full panel**, then click **Guard** on the panel. Choose what happens when each quota resets (5 hours or 7 days), set the polling interval and click **Save**. Quota Guard is off by default. Automatic messages use quota.

![Quota Guard in all four themes with separate reset actions and a polling interval](docs/images/astra-quota-guard-en.webp)

#### Panel Customization

For new users, the full panel initially shows only **Fingerprints** and **Live speed**. Open **Gear → Display settings…**. Lock the position or choose modules under **Display**, adjust chart colors, digit styles and animations under **Appearance**, and set compaction thresholds and quota hints under **Alerts**. Settings save automatically and persist across updates.

![Display settings in all four themes with the cost estimate hidden, the chart color changed and alerts shown](docs/images/astra-customize-en.webp)

#### Model Fingerprints

Click **Probes** at the top of the full panel. Review records and three number samples in **Dubias**, then switch to **ModelBank** to compare both scores for the same replies. Use **Probe settings** to configure automatic checks and expand **Turn audit** to inspect individual requests.

![Simulated Dubias results, ModelBank comparison, probe settings and turn audit in all four themes](docs/images/astra-fingerprint-en.webp)

### Notes

- **Automatic probes are on by default and consume quota**: Automatic probes trigger on the first message of each local day, the first turn of new chats, and a 20% random chance per turn. Each trigger uses subscription quota or API credits for up to 12 requests (including language retries for rejected prompts and an automatic ModelBank recheck when Dubias results are uncertain or mismatched; your chat text is never sent). For free speed and quota monitoring only, click **Probes › → Probe settings → Turn all off**.
- **Quota Guard is off by default**: Once enabled for a reset window, sending `HELLO` or running a standalone probe after a reset also consumes quota. To stop it, set both windows back to **Off** and click **Save**.
- **ModelBank browser requirement**: One-click ModelBank prompt fetching and dual-library scoring require Microsoft Edge or Google Chrome on Windows. Probes default to the active chat model with Medium effort. In **Probe settings**, pin a model, adjust effort, or turn off automatic ModelBank rechecks.
- **Scope of fingerprint rankings**: Fingerprint rankings only measure relative similarity against candidate profiles on standalone samples. They are for reference only and cannot prove which backend model or compute tier served your chat.

### Attribution & License

Astra Take Me Away is developed by [zhaotingding](https://github.com/zhaotingding) based on [Codex TokenY1 by yydmw7](https://github.com/yydmw7/codex-tokeny1-meter). When redistributing the source code or any derivative work, retain the full [MIT copyright and permission notices](LICENSE) and credit both authors and repositories in your README or release notes:

> Original — [Codex TokenY1 Usage Meter](https://github.com/yydmw7/codex-tokeny1-meter) by **yydmw7** ([v0.20.0](https://github.com/yydmw7/codex-tokeny1-meter/tree/v0.20.0/plugins/codex-usage-meter))<br>
> Derived project — [Astra Take Me Away](https://github.com/zhaotingding/Astra_Take_me_away) by **zhaotingding**

Model fingerprint detection uses [Dubias / lmfpd](https://github.com/Ikaleio/dubias); retain its [license notice](dubias/LICENSE.lmfpd) when redistributing. Thanks to [@tjut-zjb](https://github.com/zhaotingding/Astra_Take_me_away/pull/1) for fixing Microsoft Store CLI path resolution.

Related links: [AntTrail](https://github.com/zhaotingding/anttrail) · [Collaboration Rules](AGENTS.md) · [Development & Release Guide](installer/RELEASE.md) · [Third-Party Notices](installer/THIRD-PARTY.md)
