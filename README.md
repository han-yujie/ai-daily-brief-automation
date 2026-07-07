# AI Daily Brief 自动邮件项目

每天早上 6:00（Asia/Tokyo）自动抓取 AI 相关最新内容，筛选 8-12 条高质量信息，生成中文 HTML 日报，并通过 Gmail SMTP 发送到你的邮箱。

## 功能说明

- 支持 RSS / Atom、GitHub Releases、arXiv、普通网页信息源。
- 每次抓取过去 24-36 小时内发布或更新的内容。
- 单个信息源失败只记录 warning，不影响整体任务。
- 按相关性、来源质量、新鲜度、实际价值计算分数。
- 优先关注 AI 模型发布、产品更新、Agent、Codex、自动化工作流、AI 生图、AI 视频、设计工具、电商 AI、开源模型和 GitHub 项目。
- 使用 `LLM_API_KEY` 生成中文摘要；没有配置时自动使用 fallback 摘要模式。
- 只使用 Gmail SMTP，不使用 Gmail API，不使用 Resend。
- 支持 dry-run，本地测试时可以只生成日报不发邮件。

## 文件结构

```text
.
├── main.py
├── sources.yml
├── requirements.txt
├── .env.example
├── README.md
└── .github/
    └── workflows/
        └── daily-ai-brief.yml
```

## 本地运行步骤

1. 创建虚拟环境：

```bash
python -m venv .venv
```

2. 激活虚拟环境：

```bash
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

3. 安装依赖：

```bash
pip install -r requirements.txt
```

4. 创建本地环境变量文件：

```bash
copy .env.example .env
```

5. 编辑 `.env`，填入你的 Gmail 地址、Gmail App Password、接收邮箱和 LLM Key。

6. 本地 dry-run 测试，不真正发邮件：

```bash
python main.py --dry-run --print-text
```

7. 本地预览 HTML 邮件：

```bash
python main.py --dry-run --print-html > brief.html
```

8. 本地真实发送测试邮件：

```bash
python main.py
```

## Gmail App Password 配置方法

Gmail SMTP 不能使用普通 Gmail 登录密码。你必须先开启两步验证，然后创建 App Password。

1. 打开 Google 账号安全设置。
2. 开启“两步验证”。
3. 进入“应用专用密码 / App Passwords”。
4. 创建一个用于邮件发送的 App Password。
5. 把生成的 16 位 App Password 填入 `.env` 或 GitHub Secrets 的 `SMTP_PASSWORD`。

推荐配置：

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-gmail@gmail.com
SMTP_PASSWORD=your-gmail-app-password
MAIL_FROM=your-gmail@gmail.com
MAIL_TO=receiver@example.com
LLM_API_KEY=your-llm-api-key
TIMEZONE=Asia/Tokyo
MAX_ITEMS=12
```

## GitHub Secrets 配置方法

在 GitHub 仓库中进入：

`Settings` → `Secrets and variables` → `Actions` → `New repository secret`

添加以下 Secrets：

- `SMTP_HOST`：固定填 `smtp.gmail.com`
- `SMTP_PORT`：固定填 `587`
- `SMTP_USER`：你的 Gmail 邮箱地址
- `SMTP_PASSWORD`：Gmail App Password，不是 Gmail 登录密码
- `MAIL_FROM`：你的 Gmail 邮箱地址
- `MAIL_TO`：接收日报的邮箱
- `LLM_API_KEY`：你的 LLM API Key，可为空；为空时使用 fallback 摘要
- `TIMEZONE`：建议填 `Asia/Tokyo`
- `MAX_ITEMS`：建议填 `12`

## GitHub Actions 自动运行说明

Workflow 文件位于：

`.github/workflows/daily-ai-brief.yml`

它会每天 UTC 时间 21:00 自动运行，对应 Asia/Tokyo 第二天早上 6:00。

cron 配置是：

```yaml
0 21 * * *
```

GitHub Actions 使用 UTC 时间，所以不要把 cron 写成东京时间的 6:00。

## 手动触发测试方法

1. 打开 GitHub 仓库。
2. 进入 `Actions`。
3. 选择 `AI Daily Brief` workflow。
4. 点击 `Run workflow`。
5. 等待任务执行完成。
6. 如果失败，打开失败步骤查看日志；代码会输出抓取失败来源、邮件发送失败原因等信息，但不会打印完整密码或 API Key。

## 如何添加或关闭信息源

所有信息源都在 `sources.yml` 中管理。每个源都有独立的 `enabled` 字段。

关闭某个源：

```yaml
- name: Example Source
  enabled: false
```

新增 RSS 源：

```yaml
- name: My AI Source
  type: rss
  url: https://example.com/feed.xml
  category: media
  enabled: true
  priority: 6
  language: en
  tags: [ai, design, workflow]
```

新增 GitHub Releases 源：

```yaml
- name: Example Releases
  type: github
  url: https://github.com/owner/repo/releases
  category: open_source
  enabled: true
  priority: 8
  language: en
  tags: [github, release, tool]
```

`priority` 越高，来源质量评分越高。建议官方来源、与你工作强相关的设计 / 电商 / 视频 / 自动化来源设置为 8-10。

## Dry-run 和打印日报

只生成日报，不发送邮件：

```bash
python main.py --dry-run
```

打印纯文本日报：

```bash
python main.py --dry-run --print-text
```

打印 HTML 日报：

```bash
python main.py --dry-run --print-html
```

临时调整抓取窗口和入选数量：

```bash
python main.py --dry-run --lookback-hours 24 --max-items 8
```

## 常见问题排查

### Gmail SMTP 登录失败怎么办

先确认 `SMTP_USER` 是完整 Gmail 地址，`SMTP_PASSWORD` 是 Gmail App Password。再确认 Gmail 账号已开启两步验证，并且 App Password 没有复制错。

### 为什么不能使用 Gmail 登录密码

Google 不允许大多数第三方 SMTP 程序直接使用普通登录密码。长期自动化任务应该使用 App Password，权限更清晰，也更适合在 GitHub Secrets 中保存。

### App Password 在哪里创建

在 Google 账号安全设置中开启两步验证后，进入 App Passwords 创建。创建后 Google 只显示一次，请及时保存到 `.env` 和 GitHub Secrets。

### 邮件没有收到怎么办

检查 GitHub Actions 日志是否显示 `Email sent successfully`。如果显示成功但收不到，查看收件邮箱的垃圾邮件、促销邮件、过滤规则；也确认 `MAIL_TO` 是否填错。

### GitHub Actions 没有按北京时间/东京时间运行怎么办

GitHub Actions cron 使用 UTC。当前配置 `0 21 * * *` 对应 Asia/Tokyo 早上 6:00，也对应北京时间早上 5:00。如果要北京时间早上 6:00，需要改成 UTC 前一天 22:00，即 `0 22 * * *`。

### 某些信息源抓取失败怎么办

这是正常情况，网页结构、RSS 地址、反爬规则都可能变化。程序会记录 warning 并继续抓取其他来源。你可以在 `sources.yml` 中把失败源的 `enabled` 改为 `false`，或替换成新的 RSS / 网页地址。

### LLM_API_KEY 没有配置怎么办

程序不会崩溃，会在日志中提示未配置 `LLM_API_KEY`，并使用标题、描述和来源生成 fallback 摘要。日报仍会发送，只是摘要质量不如 LLM 模式。

### 如何本地测试邮件发送

先确认 `.env` 已填写 Gmail App Password，然后运行：

```bash
python main.py
```

如果只想确认抓取和排版，不想真的发邮件，使用：

```bash
python main.py --dry-run --print-text
```
