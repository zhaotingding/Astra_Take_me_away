# Astra Take Me Away

**Windows x64** · Codex Desktop · v1.2.8

---

<p align="center"><strong>Language / 语言</strong></p>
<p align="center">
  <a href="#english">English</a> &nbsp; | &nbsp; <a href="#简体中文">简体中文</a>
</p>

---

## 简体中文

在 Codex 对话旁查看生成速度、上下文占用、剩余额度和模型指纹。

本项目由 [zhaotingding](https://github.com/zhaotingding) 基于 [yydmw7 的 Codex TokenY1 统计浮窗](https://github.com/yydmw7/codex-tokeny1-meter) 二次开发。 [转载与署名](#转载与署名)

[使用说明](使用说明.md) · [版本记录](https://github.com/zhaotingding/Astra_Take_me_away/releases) · [反馈问题](https://github.com/zhaotingding/Astra_Take_me_away/issues)

### 快速开始

> [!IMPORTANT]
> **用梯子时，请开启 TUN 模式（虚拟网卡）。** 在代理软件里选好节点，打开 TUN 开关并保持连接。只开「系统代理」可能导致抽检超时。能直连可跳过。

1. **[下载已发布的 Windows 安装包 · EXE](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)**，在 **Assets** 里选择名称以 `-windows-x64.exe` 结尾的文件。
2. **安装**　在浏览器按 `Ctrl + J` 找到 `.exe`，双击运行，按默认选项点「安装」→「完成」。
3. **看浮窗**　打开并登录 Codex 桌面版，进入对话。生成回复时就能看到速度和用量。

切换界面语言请点齿轮 → **Language / 语言**，默认跟随 Windows。

**[自动抽检](使用说明.md#自动抽检)默认开启**，每次触发消耗额度或产生 API 费用，含补测和复核最多 12 次请求。只看统计请点 **模型指纹 → 指纹配置 → 全部关闭**。

<details>
<summary>下载不了？看图找安装包</summary>

打开 [最新发布页](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest)，往下找到 **Assets**，点小三角展开。只下载以 **`-windows-x64.exe`** 结尾的文件。无需注册 GitHub、下载源码或安装 Python。下图以旧版为例。

![GitHub 附件列表，蓝框标出 Windows 安装包](docs/images/github-assets-v1.2.4.png)

</details>

<details>
<summary>找不到 TUN 开关，或者看不到浮窗？</summary>

- **找 TUN**　到代理软件的首页或设置里找「TUN 模式」或「虚拟网卡」。[Clash Verge Rev 图解](https://www.clashverge.dev/guide/quickstart.html)
- **检查连接**　先确认 Codex 桌面版能正常回复。若浏览器能上网但抽检超时，检查 TUN 是否已开启、节点是否可用。
- **只看到设置窗口？**　升级至 v1.2.6 后无需修改 PowerShell 策略。双击桌面快捷方式，按「设置与更新」中的连接提示操作，遇到采集故障可点「重试采集」。已收起时点 Codex 输入栏的速率条展开。

</details>

## 界面预览

右键浮窗 → **视图模式**，选择适合你的大小。以下均为演示数据。 [查看高清原图](docs/images/astra-views-v1.2.4.png)

[额度守护](#额度守护) · [面板自定义](#面板自定义) · [模型指纹](#模型指纹演示)

[![完整面板、精简速率卡、独立悬浮胶囊和输入栏统计条](docs/images/astra-views-v1.2.4.webp)](docs/images/astra-views-v1.2.4.png)

### 额度守护

点 **闪电盾牌**，为 5 小时和 7 天分别设置重置后的动作，再点 **保存设置**。默认关闭，发送 HELLO 和独立抽检都会消耗额度。[了解规则](使用说明.md#额度与重置)

![额度守护演示，选择周期、重置动作和轮询间隔并保存](docs/images/astra-quota-guard-v1.2.4.gif)

### 面板自定义

点 **齿轮 → 面板设置 → 自定义显示与额度提示词**，勾选模块、换曲线颜色、改五档提示词。设置自动保存，升级后保留。

![面板自定义演示，右侧浮窗随左侧设置实时变化](docs/images/astra-customize-v1.2.4.gif)

### 模型指纹演示

点 **数字指纹** 回看 Dubias 样本，或用 [ModelBank](使用说明.md#modelbank-交叉复测) 手动对照双库评分（需 Edge 或 Chrome）。默认跟随对话模型，可在「指纹配置」固定型号。Dubias 存疑或不一致时默认用 ModelBank 原题复核，失败组重试一次，额外请求 3 至 6 次，可关闭。指纹排名仅供参考，无法证明后台模型身份。

<p align="center">
  <a href="docs/images/astra-fingerprint-v1.2.4.gif"><img src="docs/images/astra-fingerprint-v1.2.4.gif" width="560" alt="回看 Dubias 样本、对照 ModelBank 结果和配置自动抽检"></a>
</p>

---

## English

Monitor speed, context usage, quota and model fingerprints beside Codex Desktop on Windows x64.

[zhaotingding](https://github.com/zhaotingding) built Astra Take Me Away on [Codex TokenY1 by yydmw7](https://github.com/yydmw7/codex-tokeny1-meter). [Attribution](#转载与署名)

### Quick start

If you use a proxy, enable **TUN (virtual network adapter)** in your proxy app and leave it on. A system proxy alone may miss probe requests. Skip this if you have direct access.

1. [Download the Windows installer](https://github.com/zhaotingding/Astra_Take_me_away/releases/latest) from **Assets**. Choose the file ending in `-windows-x64.exe`.
2. Double-click the file. Keep the defaults, then choose **安装** (Install) and **完成** (Finish).
3. Sign in to Codex Desktop and open a chat. If only Settings opens, check the capture status and click **重试采集** (Retry capture) if needed.

To change the interface language, open **Settings → Language / 语言**. Astra follows Windows by default.

**Automatic probes are on by default** and use quota or API credits for up to 12 requests per trigger, including retries and a recheck. For monitoring only, select **模型指纹 → 指纹配置 → 全部关闭** (Fingerprints → Probe settings → Turn all off). Quota Guard is separate and off by default.

### Features

- **Quota Guard** can send HELLO or run a probe after a 5-hour or weekly reset. Both actions use quota.
- **Panel settings** let you hide modules, change the chart color and customize quota hints.
- **Fingerprints** compare three samples using Dubias or, for manual checks, ModelBank and Dubias together. Probes follow the chat model unless pinned. An uncertain or mismatched Dubias result can trigger 3 extra ModelBank calls, up to 6 if failed prompts retry once. Disable rechecks in Probe settings. Rankings cannot prove which model served your chat.

[简体中文](#简体中文) · [Four views](docs/images/astra-views-v1.2.4.webp) · [Quota Guard](docs/images/astra-quota-guard-v1.2.4.gif) · [Customize the HUD](docs/images/astra-customize-v1.2.4.gif) · [Fingerprint checks](docs/images/astra-fingerprint-v1.2.4.gif)

---

[AntTrail · 蚁径](https://github.com/zhaotingding/anttrail) · [协作规范](AGENTS.md) · [开发与发布](installer/RELEASE.md) · [第三方组件](installer/THIRD-PARTY.md)

## 转载与署名

转载或分发本项目源码及其衍生版本时，请完整保留 [MIT 版权与许可声明](hud/LICENSE)。也请在项目主页或发布说明中同时注明两位作者及项目链接，可直接使用以下署名。

When redistributing the source or a derivative, retain the [MIT copyright and permission notices](hud/LICENSE). Please also credit both projects and authors in your README or release notes.

> 原作 · Original — [Codex TokenY1 统计浮窗](https://github.com/yydmw7/codex-tokeny1-meter) by **yydmw7**（[v0.20.0](https://github.com/yydmw7/codex-tokeny1-meter/tree/v0.20.0/plugins/codex-usage-meter)）<br>
> 二次开发 · Derived project — [Astra Take Me Away](https://github.com/zhaotingding/Astra_Take_me_away) by **zhaotingding**

数字指纹库采用 [Dubias / lmfpd](https://github.com/Ikaleio/dubias)，分发时请保留其[许可声明](dubias/LICENSE.lmfpd)。感谢 [@tjut-zjb](https://github.com/zhaotingding/Astra_Take_me_away/pull/1) 修复微软商店版 CLI 定位问题。
