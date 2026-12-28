<p align="center">
  <strong>Language / 语言：</strong>
  <a href="#简体中文">简体中文</a> &nbsp;|&nbsp; <a href="#english">English</a>
</p>

# Astra Take Me Away

**Windows x64** · Codex Desktop · v1.3.0

---

## 简体中文

在 Codex 桌面版对话旁实时查看生成速度、上下文占用、剩余额度和模型指纹。

**目录导航：** [快速开始](#快速开始) · [界面预览](#界面预览)（[精选主题](#精选主题) · [额度守护](#额度守护) · [面板自定义](#面板自定义) · [模型指纹](#模型指纹)）· [注意事项](#注意事项) · [转载与署名](#转载与署名) · [使用说明](使用说明.md) · [版本记录](https://github.com/zhaotingding/Astra_Take_me_away/releases) · [反馈问题](https://github.com/zhaotingding/Astra_Take_me_away/issues)

### 快速开始

> [!IMPORTANT]
> **用梯子时，请开启 TUN 模式（虚拟网卡）。** 在代理软件里选好节点，打开 TUN 开关并保持连接。只开「系统代理」可能导致抽检超时；能直连可跳过。

1. **[下载已发布的 Windows 安装包 · EXE](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)**：在 **Assets** 里选不带 `delta` 的 Windows x64 安装包。
2. **安装**：在浏览器按 `Ctrl + J` 找到 `.exe`，双击运行，按默认选项点「安装」→「完成」。
3. **看浮窗**：打开并登录 Codex 桌面版，进入对话。生成回复时即可看到实时速度、额度与模型状态。

<details>
<summary>下载不了？看图找安装包</summary>

打开 [最新发布页](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)，往下找到 **Assets**，点小三角展开。选 **`Astra_Take_me_away-版本号-windows-x64.exe`**（不带 `delta`），无需注册 GitHub、下载源码或安装 Python（下图以旧版文件名示意）。

![GitHub 附件列表，蓝框标出 Windows 安装包](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/github-assets-v1.2.4.png)

</details>

<details>
<summary>找不到 TUN 开关，或者看不到浮窗？</summary>

- **找 TUN**：到代理软件的首页或设置里打开「TUN 模式」或「虚拟网卡」。[Clash Verge Rev 图解](https://www.clashverge.dev/guide/quickstart.html)
- **检查连接**：先确认 Codex 桌面版能正常回复；若浏览器能上网但抽检超时，请检查 TUN 是否已开启且节点可用。
- **只看到设置窗口？**：双击桌面快捷方式，按「设置与更新」中的连接提示操作，遇到采集故障可点「重试采集」。浮窗收起时，单击 Codex 输入栏统计条即可展开。

</details>

### 界面预览

#### 精选主题

以下是新版主题预览，使用演示数据和宣传背景插画。可用主题以[已发布版本](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)为准。

**海洋世界**　气泡从浮窗两侧升起。读数为 **57.8 tok/s** 时，5 是小丑鱼，7 是鲨鱼，8 是章鱼。冲浪手标记最新速率，生成加速时鲨鱼现身。水族箱显示上下文构成，小海龟沿潮汐环倒计时。

![海洋世界动图，海洋动物组成速率数字，鲨鱼出现在冲浪手身后](docs/images/astra-feature-ocean-zh.webp)

**星空典藏**　星星连成速率数字，流星划过面板，彗尾沿速率曲线渐隐。仙后座和北斗七星分别显示 5 小时和 7 天的剩余额度，亮起的连线越长，剩余额度越多。

![星空典藏动图，星点连成速率数字，下方放大仙后座和北斗七星的额度连线](docs/images/astra-feature-cosmos-zh.webp)

**森林像素**　速率以像素数字显示。生成越快，树叶和花瓣飘落得越快。小狐狸站在最新一轮的速率阶梯上。蘑菇显示指纹判定，瓢虫沿年轮倒计时，松鼠随额度使用节奏变化。

![森林像素动图，树叶和花瓣从像素数字旁飘落，狐狸站在速率阶梯最右端](docs/images/astra-feature-forest-zh.webp)

**蒸汽时代**　等待首个 Token 时，黑铁滚轮持续转动，收到读数后停在当前速率。棉纸记录仪画出最近十轮的曲线。气泡液柱显示上下文构成和剩余额度，红色指针指示重置时间。

![蒸汽时代动图，黑铁滚轮转动后显示速率，记录笔沿棉纸曲线移动](docs/images/astra-feature-industrial-zh.webp)

#### 四种视图

右键浮窗 → **视图模式**，可随时切换四种尺寸与六套外观主题。以下均为演示数据。

![完整面板、精简速率卡、独立悬浮胶囊和输入栏统计条](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-views-zh.png)

#### 额度守护

点击浮窗额度区的 **额度守护**，可为 5 小时和 7 天周期分别设置重置后的自动动作，再点 **保存设置** 生效。[了解额度与重置规则](使用说明.md#额度与重置)

![额度守护演示：从浮窗打开守护窗口、设置周期动作与轮询间隔并保存](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-quota-guard-zh.gif)

#### 面板自定义

点浮窗右上角 **齿轮 → 面板设置 → 自定义显示与额度提示词…**，勾选显示模块、切换速率曲线主题色或修改五档额度提示词。设置自动保存，升级后保留。

![面板自定义演示：右侧浮窗与胶囊随左侧面板设置实时变化](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-customize-zh.gif)

#### 模型指纹

在完整面板顶部卡片右下角点击 **数字指纹 ›**（点击卡片左侧灯泡可直接进入配置，收起为小窗时可单击展开或右键选择 **数字指纹与配置…**），即可弹出模型指纹页：在 **Dubias** 回看抽检记录与三组数字样本，切换到 **[ModelBank](使用说明.md#modelbank-交叉复测)** 对照同一批回复的双库评分，或切到 **指纹配置** 调整与关闭自动抽检。

![模型指纹演示：从主浮窗点击「数字指纹 ›」打开指纹页、对照 ModelBank 双库评分与配置自动抽检](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-fingerprint-zh.gif)

### 注意事项

- **自动抽检默认开启且消耗额度**：[自动抽检](使用说明.md#自动抽检)默认覆盖每日首轮、新对话首轮及 20% 随机轮次。每次触发会消耗订阅额度或产生 API 费用（含被拒换语言补测与存疑/不一致时的 ModelBank 原题复核，单次触发最多 12 次请求，绝不发送聊天正文）。若只需免费查看速度与额度统计，请点浮窗顶部 **数字指纹 › → 指纹配置 → 全部关闭**。
- **额度守护默认关闭**：开启任一周期后，额度重置时自动发送 `HELLO` 或执行独立抽检同样会消耗额度；停用时将两个周期设回「关闭」并保存即可。
- **ModelBank 检测环境**：一键取题与双库对照需本机已安装 Microsoft Edge 或 Google Chrome。抽检默认跟随当前对话模型，也可在「指纹配置」固定目标型号；自动复核可在「指纹配置」单独关闭。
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

**Contents:** [Quick Start](#quick-start) · [UI Preview](#ui-preview) ([Featured themes](#featured-themes) · [Quota Guard](#quota-guard) · [Panel Customization](#panel-customization) · [Model Fingerprints](#model-fingerprints)) · [Notes](#notes) · [Attribution & License](#attribution--license) · [User Guide (ZH)](使用说明.md) · [Releases](https://github.com/zhaotingding/Astra_Take_me_away/releases) · [Issues](https://github.com/zhaotingding/Astra_Take_me_away/issues)

### Quick Start

> [!IMPORTANT]
> **Using a proxy? Enable TUN mode (virtual network adapter).** Select a working node, turn on the TUN switch in your proxy client, and keep it connected. System proxy mode alone may cause probe requests to time out. Skip this if you connect directly.

1. **[Download the published Windows installer · EXE](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)**: Under **Assets**, choose the Windows x64 installer without `delta` in its name.
2. **Install**: Press `Ctrl + J` in your browser to locate the `.exe`, double-click it, and keep the default options (**安装 / Install** → **完成 / Finish**).
3. **View the HUD**: Open and sign in to Codex Desktop, then enter a chat. Live token speed, quota, and fingerprint status appear automatically as replies stream.

<details>
<summary>Having trouble downloading? Find the installer in Assets</summary>

Open the [latest release page](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest), scroll down to **Assets**, and expand the triangle if needed. Choose **`Astra_Take_me_away-VERSION-windows-x64.exe`** without `delta`. No GitHub account, source clone or Python installation is required. The screenshot shows an older release.

![GitHub release Assets list highlighting the Windows x64 EXE installer](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/github-assets-v1.2.4.png)

</details>

<details>
<summary>Can't find the TUN switch, or the HUD isn't showing?</summary>

- **Enable TUN**: Look for **TUN Mode** or **Virtual Network Adapter** on the home screen or settings page of your proxy app. [Clash Verge Rev Quickstart](https://www.clashverge.dev/guide/quickstart.html)
- **Check connectivity**: Make sure Codex Desktop itself can reply normally. If your browser works fine but probes time out, verify that TUN is turned on and your node is reachable.
- **Only the Settings window opened?**: Double-click the desktop shortcut and check the capture status message under Settings & Updates; click **Retry capture** (`重试采集`) if needed. When the HUD is collapsed, click the compact strip on the Codex input bar to expand it.

</details>

### UI Preview

#### Featured themes

These upcoming themes use demo data and illustrated backdrops. See the [latest release](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest) for currently available themes.

**Ocean** — Bubbles rise along the edges of the HUD. At **57.8 tok/s**, a clownfish forms the 5, a shark the 7, and an octopus the 8. A shark joins the surfer on the chart as generation speeds up. The aquarium shows what fills your context window, and a turtle circles each reset timer.

![Ocean animation showing sea creatures forming the speed digits and a shark following the surfer on the chart](docs/images/astra-feature-ocean-en.webp)

**Deep Cosmos** — Stars connect to form each digit. Shooting stars cross the HUD as a comet traces your speed history. Cassiopeia shows your five-hour quota and the Big Dipper shows your weekly quota. Longer illuminated lines mean more quota left.

![Deep Cosmos animation with stars forming the speed digits and close-ups of the two quota constellations](docs/images/astra-feature-cosmos-en.webp)

**Forest Pixel** — Leaves and petals fall faster around the pixel-art digits as generation speeds up. A fox marks the latest turn on a staircase of grass. A mushroom shows the fingerprint verdict, ladybugs circle the reset timers, and squirrels reflect how quickly you use your quota.

![Forest Pixel animation with falling leaves, pixel-art digits and a fox on the last step of the speed chart](docs/images/astra-feature-forest-en.webp)

**Steam Age** — Cast-iron drums spin while you wait for the first token, then settle on the current speed. A pen traces the last ten turns on paper. Bubbles rise in glass tubes that show context usage and remaining quota. Red pointers track time to reset.

![Steam Age animation with spinning speed drums and a recording pen tracing the last ten turns](docs/images/astra-feature-industrial-en.webp)

#### Four views

Right-click the HUD → **View mode** to switch between four sizes and six built-in themes anytime. All screenshots below display demo data.

![Full panel, Compact card, Floating pill, and Input strip in English UI](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-views-en.png)

#### Quota Guard

Click **Guard** in the HUD quota section, set an automatic post-reset action independently for the 5-hour and 7-day windows, and click **Save**.

![Quota Guard walkthrough in English UI: opening Guard from the HUD, choosing reset actions and polling interval, and saving](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-quota-guard-en.gif)

#### Panel Customization

Click the top-right **Gear → Panel settings → Customize panels and quota hints…** to show or hide modules, change the speed chart accent color, or edit the five quota pace messages. Settings save automatically and persist across updates.

![Panel customization walkthrough in English UI: live HUD and floating pill updating alongside Panel settings](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-customize-en.gif)

#### Model Fingerprints

Click **Probes ›** at the bottom-right of the top card on the full HUD (clicking the bulb on the left jumps straight to settings; when collapsed, click to expand or right-click and select **Fingerprints and settings…**) to open the **Fingerprints** window: inspect **Dubias** probe history and the three number samples, switch to **ModelBank** to compare dual-library scores on the same batch, or open **Probe settings** to configure or turn off automatic probes.

![Model Fingerprints walkthrough in English UI: clicking Probes on the main HUD, comparing Dubias and ModelBank, and configuring Probe settings](https://cdn.jsdelivr.net/gh/zhaotingding/Astra_Take_me_away@a0bf6b6/docs/images/astra-fingerprint-en.gif)

### Notes

- **Automatic probes are on by default and consume quota**: Automatic probes trigger on the first message of each local day, the first turn of new chats, and a 20% random chance per turn. Each trigger uses subscription quota or API credits for up to 12 requests (including language retries for rejected prompts and an automatic ModelBank recheck when Dubias results are uncertain or mismatched; your chat text is never sent). For free speed and quota monitoring only, click **Probes › → Probe settings → Turn all off**.
- **Quota Guard is off by default**: Once enabled for a reset window, sending `HELLO` or running a standalone probe after a reset also consumes quota. To stop it, set both windows back to **Off** and click **Save**.
- **ModelBank browser requirement**: One-click ModelBank prompt fetching and dual-library scoring require Microsoft Edge or Google Chrome on Windows. Probes follow the active chat model by default unless pinned in **Probe settings**; automatic ModelBank rechecks can also be toggled off there.
- **Scope of fingerprint rankings**: Fingerprint rankings only measure relative similarity against candidate profiles on standalone samples. They are for reference only and cannot prove which backend model or compute tier served your chat.

### Attribution & License

Astra Take Me Away is developed by [zhaotingding](https://github.com/zhaotingding) based on [Codex TokenY1 by yydmw7](https://github.com/yydmw7/codex-tokeny1-meter). When redistributing the source code or any derivative work, retain the full [MIT copyright and permission notices](LICENSE) and credit both authors and repositories in your README or release notes:

> Original — [Codex TokenY1 Usage Meter](https://github.com/yydmw7/codex-tokeny1-meter) by **yydmw7** ([v0.20.0](https://github.com/yydmw7/codex-tokeny1-meter/tree/v0.20.0/plugins/codex-usage-meter))<br>
> Derived project — [Astra Take Me Away](https://github.com/zhaotingding/Astra_Take_me_away) by **zhaotingding**

Model fingerprint detection uses [Dubias / lmfpd](https://github.com/Ikaleio/dubias); retain its [license notice](dubias/LICENSE.lmfpd) when redistributing. Thanks to [@tjut-zjb](https://github.com/zhaotingding/Astra_Take_me_away/pull/1) for fixing Microsoft Store CLI path resolution.

Related links: [AntTrail](https://github.com/zhaotingding/anttrail) · [Collaboration Rules](AGENTS.md) · [Development & Release Guide](installer/RELEASE.md) · [Third-Party Notices](installer/THIRD-PARTY.md)
