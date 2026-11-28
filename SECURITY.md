# 安全策略

## 报告漏洞

请不要开公开 issue 描述漏洞细节。用 GitHub 的**私密漏洞报告**：

> 仓库页 → **Security** → **Report a vulnerability**

只有维护者能看到内容，修好并发布后再一起公开。也可以在 issue 里只写一句"有安全问题，请开私密通道"，不写复现细节。

## 我们会处理什么

| 类型 | 说明 |
| --- | --- |
| 隐私越界 | 白名单外的会话拿到了状态注入、`/statustest` 泄露了本不该给的身份信息 |
| 越权写配置 | 页面后端接口被非授权请求改写 `skip_titles` 等配置 |
| 注入污染 | 状态文本被注入 `system_prompt` 之外的不可控位置，或能被外部内容操纵 |
| 采集端暴露 | `StatusSender` 的 HTTP 接口被设计为只监听内网；发现可被公网直接利用的路径 |
| 凭据泄露 | 仓库或 Release 产物里出现真实 token、密钥、个人标识 |

## 不在范围内

- 采集端本身不做鉴权（它假定只在内网、由你自己控制端口与防火墙）——这是设计取舍，见 `docs/DESIGN.md`。
- 需要物理接触机器、或需要你自己把采集端端口映射到公网才能触发的场景。
- AstrBot 框架自身的问题，请报给 AstrBot 上游。

## 响应节奏

单人维护，通常 **7 天内**给出首次回复；确认后按严重程度安排修复，修好会在 `CHANGELOG.md` 与 Release 里说明（不写可利用细节）。

## 版本说明

只对**最新 Release** 提供修复。旧版本请先升级：https://github.com/Mechanical-Lang/astrbot_plugin_status_monitor/releases
