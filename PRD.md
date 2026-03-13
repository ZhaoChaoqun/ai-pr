# AI-PR: 自动化 PR Review 响应与修复工具

## 产品需求文档 (PRD)

---

## 1. 背景与问题

### 1.1 痛点描述

在跨时区协作的开发团队中，PR review 流程存在严重的时间浪费：

- **时差阻塞**：代码作者（亚洲时区）提交 PR 后，Reviewer（美国时区）在作者睡眠时间留下 comments
- **多轮延迟**：每一轮 review-修复 周期至少消耗 1 个工作日，多轮 review 可能导致一个 PR 拖延数天甚至一周
- **简单修复的等待成本**：大量 review comments 是格式调整、命名规范、缺少测试、简单逻辑修改等，完全可以自动化处理
- **Reviewer 无响应**：PR 提交后，指定的 reviewer 可能长时间未开始 review，作者需要手动在 Slack 上逐一私信催促，重复且低效

### 1.2 目标用户

- 参与跨时区协作的开发者
- 需要频繁提交 PR 并等待 review 的工程师

---

## 2. 产品目标

### 2.1 核心目标

**在 PR 创建后，自动监控 review comments，使用 Claude Code 自动修复问题、推送更新、回复 reviewer，最终获取 approval 并 merge，将多天的 review 周期压缩到数小时。**

### 2.2 关键指标

| 指标 | 目标 |
|------|------|
| PR 平均合入时间 | 从数天降至 24 小时内 |
| 自动修复成功率 | ≥ 80% 的常规 comments 无需人工干预 |
| 人工介入率 | ≤ 20% 的 comments 需要 escalate 给作者 |

---

## 3. 用户流程

### 3.1 整体流程

```
开发者创建 PR
       │
       ├──────────────────────────┐
       ▼                          ▼
 AI-PR 开始监控该 PR       等待 N 小时后检查
       │                    是否有 reviewer 响应
       ▼                          │
 ┌─────────────────────┐          ▼
 │  轮询检测新 comments  │◄──┐  无人 review?
 └─────────┬───────────┘   │    │
           │ 发现新 comments│    ▼ 是
           ▼               │  Slack 私信催促
 ┌─────────────────────┐   │  pending reviewers
 │  分析 comment 内容    │   │
 └─────────┬───────────┘   │
           │               │
     ┌─────┴─────┐         │
     ▼           ▼         │
  可自动修复   需人工介入   │
     │           │         │
     ▼           ▼         │
  执行修复    通知开发者    │
     │                     │
     ▼                     │
  提交代码 & 回复 comment  │
     │                     │
     ▼                     │
  等待下一轮 review ───────┘
     │
     ▼ (获得 approval)
     │
     ▼
  自动 merge (可配置)
```

### 3.2 开发者操作

1. **首次设置**：配置仓库、认证信息、行为偏好
2. **日常使用**：正常创建 PR，之后无需任何操作
3. **异常介入**：收到通知时处理 AI 无法自动修复的问题

---

## 4. 功能需求

### 4.1 PR 监控模块

| 功能 | 描述 | 优先级 |
|------|------|--------|
| PR 注册 | 用户创建 PR 后，自动或手动将 PR 加入监控列表 | P0 |
| Comment 轮询 | 定期检查被监控 PR 的新 comments（支持配置轮询间隔） | P0 |
| Comment 来源识别 | 区分 comment 来自人类 reviewer 还是 bot reviewer | P0 |
| Webhook 模式 | 通过 GitHub Webhook 实时接收 comment 事件 | P1 |
| PR 状态追踪 | 跟踪 PR 状态（open/approved/merged/closed） | P0 |

### 4.2 Bot Reviewer 处理模块

#### 4.2.1 场景描述

现代 GitHub 仓库普遍配置了 bot reviewer，例如：

| Bot | 来源 | 典型 Comment 类型 |
|-----|------|-------------------|
| `claude-code-mai[bot]` | 企业内部 (如 Picasso repo) | 代码质量、逻辑建议、安全问题 |
| `gemini-code-assist[bot]` | Google (社区项目) | 代码建议、最佳实践 |
| `github-actions[bot]` | GitHub CI | 构建失败、lint 错误 |
| `codecov[bot]` | Codecov | 测试覆盖率不足 |
| `sonarcloud[bot]` | SonarCloud | 代码异味、安全漏洞 |
| `dependabot[bot]` | GitHub | 依赖更新建议 |

Bot reviewer 的特殊性：

- **每次 push 都会重新触发**：你修了人类 reviewer 的 comments 后 push 新代码，bot 会重新扫描，可能产生新的 comments，形成额外阻塞
- **格式标准化**：bot comments 结构固定，比人类 review 更容易解析和处理
- **确定性强**：通常是 lint、安全、覆盖率等客观问题，不涉及主观设计讨论
- **可能阻塞 merge**：部分仓库配置了 bot review 必须通过才能合入

#### 4.2.2 处理流程

```
新 comment 进入
       │
       ▼
 识别 comment 来源
 (user.type == "Bot" 或 login 以 [bot] 结尾)
       │
       ├─────────────────┐
       ▼                 ▼
    Bot Comment      Human Comment
       │                 │
       ▼                 ▼
 判断 bot 类型        走原有分析流程
 & comment 类型
       │
  ┌────┴──────────┐
  ▼               ▼
可自动修复      仅信息性/误报
  │               │
  ▼               ▼
Claude Code     AI 判断是否合理
修复代码        ┌────┴────┐
  │             ▼         ▼
  ▼           合理建议   误报/不适用
提交代码      走修复流程  回复解释原因
  │                      并 resolve
  ▼
回复 & resolve comment
```

#### 4.2.3 功能需求

| 功能 | 描述 | 优先级 |
|------|------|--------|
| Bot 识别 | 自动识别 comment 作者是否为 bot（通过 `user.type` 字段或 `[bot]` 后缀） | P0 |
| Bot 类型注册 | 维护已知 bot 列表及其 comment 特征，便于精准解析 | P0 |
| Bot comment 解析 | 针对不同 bot 的输出格式做结构化解析（提取具体建议 vs 信息性内容） | P0 |
| 合理性判断 | 使用 Claude 判断 bot 建议是否合理（排除误报和不适用的建议） | P0 |
| 自动修复 | 对合理的 bot comments 执行代码修复 | P0 |
| 自动 resolve | 修复完成后自动 resolve 对应的 review thread | P0 |
| 误报处理 | 对误报或不适用的建议，回复解释原因并 resolve | P1 |
| 循环检测 | 检测"修复 → push → bot 再次报错 → 再修复"的循环，超过阈值后停止 | P0 |

#### 4.2.4 Bot Comment 合理性判断

不是所有 bot comment 都应该被 resolve。AI 需要判断：

| 判断结果 | 处理 | 示例 |
|----------|------|------|
| **合理且可修复** | 修改代码 → 提交 → resolve | "Variable `x` should be renamed to `user_count`" |
| **合理但需人工** | 通知开发者 | "This function has cyclomatic complexity of 25, consider refactoring" |
| **误报** | 回复解释原因 → resolve | Bot 建议删除一个实际被用到的 import |
| **不适用** | 回复说明 → resolve | Bot 建议的 pattern 与项目约定冲突 |
| **信息性** | 忽略（不需要 resolve） | "Coverage: 85% (+2%)" 纯信息展示 |

#### 4.2.5 循环防护

Bot 在每次 push 后会重新触发，可能出现：

```
修复 comment A → push → bot 重新扫描 → 产生 comment B（新引入的）
→ 修复 B → push → bot 重新扫描 → 产生 comment C ...
```

防护策略：
- 同一 bot 对同一 PR 的处理轮次上限（默认 3 轮）
- 如果修复后 bot 报出的 comment 数量不减反增，停止并通知开发者
- 记录每轮 bot comment 数量变化趋势，呈发散趋势时 escalate

### 4.3 Comment 分析与分类模块

Comment 进入分析前先区分来源：

| 来源 | 识别方式 | 处理路径 |
|------|----------|----------|
| **Bot Reviewer** | `user.type == "Bot"` 或 login 含 `[bot]` | → 4.2 Bot Reviewer 处理模块 |
| **Human Reviewer** | 其他 | → 下方分类处理 |

Human reviewer comments 分类：

| 类别 | 描述 | 处理方式 |
|------|------|----------|
| 代码修改请求 | 修改变量名、调整逻辑、修复 bug | 自动修复 |
| 格式/规范问题 | lint 警告、代码风格、import 顺序 | 自动修复 |
| 补充测试 | 要求添加或修改单元测试 | 自动修复 |
| 文档补充 | 添加注释、更新文档 | 自动修复 |
| 架构/设计讨论 | 涉及设计决策、方案选择 | 通知开发者 |
| 需求确认 | 需要产品/业务侧确认的问题 | 通知开发者 |
| 模糊/开放性问题 | reviewer 的疑问或讨论 | 通知开发者或 AI 回复解释 |

### 4.3 自动修复模块

| 功能 | 描述 | 优先级 |
|------|------|--------|
| 代码修改 | 基于 Claude Code 理解 comment 上下文并修改代码 | P0 |
| 测试执行 | 修改后自动运行测试确保不破坏现有功能 | P0 |
| 代码提交 | 自动 commit 并 push 到 PR 分支 | P0 |
| Comment 回复 | 在 GitHub 上回复 reviewer，说明修改内容 | P0 |
| 多 comment 批处理 | 一次性处理同一轮 review 的所有 comments | P1 |
| 冲突解决 | 处理因修改产生的 merge conflict | P1 |

### 4.4 通知与升级模块

| 功能 | 描述 | 优先级 |
|------|------|--------|
| 不可修复通知 | 当 AI 无法自动处理时，通知开发者（Slack 即时消息） | P0 |
| 修复摘要通知 | 每轮自动修复完成后，发送摘要给开发者（Slack 即时消息） | P0 |
| 通知渠道 | 支持 Slack / 飞书 / 邮件 | P1 |

#### 4.4.1 每日状态摘要（Daily Digest）

##### 场景描述

开发者早上到公司打开电脑，需要快速了解：昨晚 AI 都做了什么、哪些 PR 需要我关注、哪些还在等人 review。邮件是最适合这个场景的载体 — 不会被 IM 消息淹没，天然归档，一目了然。

##### 通知策略分层

| 通知类型 | 渠道 | 时机 | 用途 |
|----------|------|------|------|
| **即时事件** | Slack/飞书 | 实时 | AI 修复完成、遇到无法处理的 comment、催促 reviewer 的记录 |
| **每日摘要** | 邮件 | 每天定时（如 09:00） | 所有 PR 状态总览，需要人工关注的事项 |
| **按需查看** | CLI (`ai-pr dashboard`) | 手动 | 详细信息、历史日志 |

##### 邮件内容结构

邮件标题：`[AI-PR Daily Digest] 3 月 13 日 — 2 个 PR 需关注, 1 个可 merge`

邮件正文：

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
✅ 可以 Merge（已 Approved + CI 通过）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  #44438 - Add user authentication middleware
  Approved by: @lee-miller
  CI: ✅ All checks passed
  → 点击 merge: https://github.com/org/repo/pull/44438
  （如开启 auto_merge 则显示：已自动 merge ✅）

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔧 AI 已自动修复（等待 Reviewer 再次 Review）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  #44501 - Fix database connection pooling
  昨晚处理了 3 条 comments:
    - ✅ "rename variable to be more descriptive" → 已修复并提交
    - ✅ "add error handling for timeout" → 已修复并提交
    - ✅ "missing unit test" → 已补充测试
  等待 @john-doe 再次 review

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⚠️ 需要你人工处理
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  #44520 - Refactor payment service
  有 1 条 comment AI 无法自动处理:
    - @lee-miller: "Should we consider using the Strategy
      pattern here instead? This affects the overall
      architecture."
    → 需要你回复设计决策

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⏳ 等待 Review（无人响应）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  #44535 - Update logging format
  等待 reviewer: @lee-miller, @jane-smith
  已等待: 18 小时
  AI 已 Slack 催促: @lee-miller (昨晚 22:30)
                     @jane-smith (昨晚 23:15)
  → 如仍无响应，可能需要你手动跟进或换 reviewer

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📊 汇总
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  监控中 PR: 4 个
  可 merge:  1 个
  AI 已修复: 1 个 (等待 re-review)
  需人工:    1 个
  等待 review: 1 个 (已催促)
```

##### PR 状态分类逻辑

| 状态 | 判定条件 | 邮件分区 |
|------|----------|----------|
| **可 Merge** | 有足够 approval + CI 全部通过 | ✅ 可以 Merge |
| **AI 已修复** | AI 处理了 comments 并 push 了新代码，等待 reviewer re-review | 🔧 AI 已自动修复 |
| **需人工处理** | 有 AI 无法自动处理的 comment（架构讨论、需求确认等） | ⚠️ 需要你人工处理 |
| **等待 Review** | 无任何 reviewer 提交过 review，已触发催促 | ⏳ 等待 Review |
| **正常进行中** | 有 reviewer 在活跃 review，无需关注 | 不在邮件中展示（减少噪音） |

### 4.5 Review 催促模块（Nudge）

#### 4.5.1 场景描述

PR 创建后，GitHub 会根据仓库配置（CODEOWNERS 等）自动分配 reviewer。但 reviewer 可能因为忙碌、遗漏通知等原因长时间未开始 review。此时需要通过 Slack 私信催促，加速 review 启动。

#### 4.5.2 功能需求

| 功能 | 描述 | 优先级 |
|------|------|--------|
| Reviewer 检测 | 通过 GitHub API 获取 PR 的 requested reviewers 列表 | P0 |
| Review 状态判断 | 判断每个 reviewer 是否已提交 review（approved / changes_requested / commented） | P0 |
| Slack 用户映射 | 维护 GitHub username → Slack user ID 的映射关系 | P0 |
| 自动私信催促 | 对未 review 的 reviewer 通过 Slack DM 发送催促消息 | P0 |
| 催促时机控制 | 可配置等待时长（如 PR 创建 N 小时后仍无 review 才催促） | P0 |
| 催促频率限制 | 避免重复骚扰，同一 PR 对同一 reviewer 的催促有最小间隔 | P0 |
| 工作时间感知 | 仅在 reviewer 的工作时间段内发送催促（避免半夜打扰） | P1 |
| 催促消息模板 | 支持自定义催促消息内容 | P1 |

#### 4.5.3 催促流程

```
PR 创建 / 代码更新推送
       │
       ▼
 等待配置的时间阈值（如 4 小时）
       │
       ▼
 通过 GitHub API 获取 requested reviewers
       │
       ▼
 过滤出尚未提交 review 的 reviewer
       │
       ▼
 检查该 reviewer 是否在工作时间
       │
  ┌────┴────┐
  ▼         ▼
 在工作时间  不在工作时间
  │         │
  ▼         ▼
发送 Slack  延迟到其工作
私信催促    时间再发送
  │
  ▼
记录催促时间，进入冷却期
```

#### 4.5.4 消息模板

默认消息模板：

```
Hello @{reviewer_name} 👋
I have a pull request pending your review and approval.
Could you kindly help review and approve this PR when you have a moment?
{pr_url}
```

支持变量：
- `{reviewer_name}` — Reviewer 的显示名
- `{pr_url}` — PR 链接
- `{pr_title}` — PR 标题
- `{author_name}` — PR 作者名
- `{wait_hours}` — 已等待时长

#### 4.5.5 技术实现

```python
# 核心流程伪代码

# 1. 获取 PR 的 requested reviewers
reviewers = github.get_pr_requested_reviewers(owner, repo, pr_number)
# 返回: [{"login": "lee-miller", "id": 12345}, ...]

# 2. 获取已提交 review 的人
submitted_reviews = github.get_pr_reviews(owner, repo, pr_number)
reviewed_users = {r["user"]["login"] for r in submitted_reviews}

# 3. 找出未 review 的人
pending_reviewers = [r for r in reviewers if r["login"] not in reviewed_users]

# 4. 通过映射表找到 Slack user ID，发送 DM
for reviewer in pending_reviewers:
    slack_user_id = user_mapping[reviewer["login"]]
    slack.send_dm(
        user=slack_user_id,
        text=render_template(nudge_template, reviewer=reviewer, pr=pr)
    )
```

### 4.6 自动 Merge 模块

| 功能 | 描述 | 优先级 |
|------|------|--------|
| Approval 检测 | 检测 PR 是否已获得足够的 approval | P0 |
| CI 状态检查 | 确认所有 CI checks 通过 | P0 |
| 自动 Merge | 满足条件后自动 merge PR | P1 |
| Merge 策略 | 支持配置 squash/merge/rebase | P1 |

---

## 5. 技术方案

### 5.1 系统架构

```
┌──────────────────────────────────────────────────────┐
│                    AI-PR Service                      │
│                                                        │
│  ┌────────────┐  ┌────────────┐  ┌─────────────┐     │
│  │  Scheduler  │  │  Webhook   │  │  CLI        │     │
│  │  (轮询)     │  │  Listener  │  │  Interface  │     │
│  └─────┬──────┘  └─────┬──────┘  └──────┬──────┘     │
│        │               │                │             │
│        └───────┬───────┘                │             │
│                ▼                        │             │
│  ┌─────────────────────────┐            │             │
│  │    PR Monitor Engine     │◄──────────┘             │
│  └────────────┬────────────┘                          │
│          ┌────┴──────────┐                            │
│          ▼               ▼                            │
│  ┌──────────────┐ ┌─────────────────┐                │
│  │ Comment       │ │ Reviewer Nudge  │                │
│  │ Source Router  │ │ Engine          │                │
│  └──┬───────┬───┘ │(催促未响应 reviewer)│               │
│     │       │     └────────┬────────┘                │
│     ▼       ▼              │                          │
│ ┌────────┐ ┌──────────┐   │                          │
│ │ Bot    │ │ Human    │   │                          │
│ │ Comment│ │ Comment  │   │                          │
│ │Handler │ │ Analyzer │   │                          │
│ │        │ │(Claude)  │   │                          │
│ └──┬─────┘ └──┬──────┘   │                          │
│    └─────┬────┘           │                          │
│          ▼                ▼                          │
│ ┌────────┐ ┌──────────┐ ┌──────────────┐            │
│ │ Auto   │ │ Notifi-  │ │ Slack DM     │            │
│ │ Fixer  │ │ cation   │ │ Service      │            │
│ │(Claude)│ │ Service  │ │ (催促私信)    │            │
│ └──┬─────┘ └──────────┘ └──────────────┘            │
│    ▼                                                  │
│ ┌─────────────────────────┐                          │
│ │  Git Operations          │                          │
│ │  (commit/push/reply)     │                          │
│ └─────────────────────────┘                          │
│                                                        │
└──────────────────────────────────────────────────────┘
         │                    │
         ▼                    ▼
   ┌──────────┐        ┌──────────┐
   │  GitHub   │        │  Slack   │
   │  API      │        │  API     │
   └──────────┘        └──────────┘
```

### 5.2 技术选型

| 组件 | 方案 | 说明 |
|------|------|------|
| 运行时 | Python (uv 管理) | 脚本开发效率高，生态丰富 |
| GitHub 交互 | PyGithub + gh CLI | API 操作 + CLI 辅助 |
| AI 引擎 | Claude Code (CLI) | 代码理解和修复能力强 |
| 任务调度 | APScheduler / cron | 轮询调度 |
| 状态存储 | SQLite / JSON file | 轻量级本地存储 |
| 通知 | Slack SDK / Webhook | 即时通知 |
| 部署 | 本地常驻进程 / Docker | 可后台运行 |

### 5.3 Claude Code 集成方式

```bash
# AI-PR 调用 Claude Code 的核心流程：

# 1. 克隆/更新仓库到本地工作目录
git clone <repo> && git checkout <pr-branch>

# 2. 调用 Claude Code 处理 comments
claude -p "以下是 PR review comments，请按照 reviewer 的要求修改代码：
---
文件: src/auth.py, 行 42
Comment: 'This should handle the case where token is expired'
---
请修改相关代码并确保测试通过。"

# 3. 提交并推送
git add -A && git commit -m "fix: address review comments" && git push

# 4. 通过 GitHub API 回复 comments
gh api repos/{owner}/{repo}/pulls/{pr}/comments -f body="已修复，请查看最新提交。"
```

---

## 6. 配置设计

### 6.1 配置文件 (`ai-pr.toml`)

```toml
[github]
# 不需要手动配置 token，直接使用 gh CLI 的账户系统
# 通过 `gh auth login` 管理账户，AI-PR 按 repo 切换 active account

# ===========================================================
# 多仓库配置：每个 repo 独立配置本地路径、gh 账户和测试命令
# ===========================================================

[[repos]]
name = "infinity-microsoft/picasso"          # GitHub owner/repo
local_path = "/Users/zhaochaoqun/Github/picasso"  # 本机仓库目录
gh_account = "chaoqunzhao_microsoft"         # 对应的 gh auth 账户名
test_command = "dotnet test"                  # 该 repo 的测试命令

[[repos]]
name = "k2-fsa/sherpa-onnx"
local_path = "/Users/zhaochaoqun/Github/sherpa-onnx"
gh_account = "ZhaoChaoqun"                   # 社区项目用个人账户
test_command = "cmake --build build && ctest --test-dir build"

[[repos]]
name = "anthropics/claude-code"
local_path = "/Users/zhaochaoqun/Github/claude-code"
gh_account = "ZhaoChaoqun"
test_command = "npm test"

[monitor]
mode = "polling"                     # polling | webhook
poll_interval = 300                  # 轮询间隔（秒）
active_hours = "22:00-09:00"         # 活跃时间段（本地时间），即你的睡眠时间

[auto_fix]
enabled = true
run_tests = true                     # 修复后是否运行测试
# test_command 已移入各 repo 的 [[repos]] 配置
max_retries = 3                      # 单个 comment 最大修复尝试次数
commit_prefix = "fix(review):"       # commit message 前缀

[bot_reviewers]
enabled = true
max_rounds_per_bot = 3               # 同一 bot 对同一 PR 最大处理轮次
auto_resolve = true                  # 修复后自动 resolve bot 的 review thread
handle_false_positives = true        # 对误报自动回复解释并 resolve

# 已知 bot 配置（可选，不配也能自动识别 [bot] 后缀用户）
[bot_reviewers.known_bots]
"claude-code-mai[bot]"     = { type = "code_review",  priority = "high" }
"gemini-code-assist[bot]"  = { type = "code_review",  priority = "high" }
"github-actions[bot]"      = { type = "ci",           priority = "high" }
"codecov[bot]"             = { type = "coverage",     priority = "medium" }
"sonarcloud[bot]"          = { type = "code_quality",  priority = "medium" }
"dependabot[bot]"          = { type = "dependency",   priority = "low" }

[auto_merge]
enabled = false                      # 默认关闭，需要显式开启
required_approvals = 1               # 需要的 approval 数量
wait_for_ci = true                   # 等待 CI 通过
merge_method = "squash"              # squash | merge | rebase

[notification]
channels = ["slack"]
slack_webhook = "https://hooks.slack.com/xxx"
slack_bot_token = "xoxb-xxx"         # 用于发送 DM 催促消息

[digest]
enabled = true
send_time = "09:00"                  # 每日摘要发送时间（本地时间）
timezone = "Asia/Shanghai"           # 你的时区
channel = "email"                    # email | slack | both
email_to = "your-name@company.com"
email_from = "ai-pr-bot@company.com"
smtp_host = "smtp.company.com"       # 或从环境变量读取
smtp_port = 587
# 也支持 SendGrid / AWS SES 等
# sendgrid_api_key = "SG.xxx"

[nudge]
enabled = true
wait_before_nudge = 14400            # PR 创建多少秒后开始催促（默认 4 小时）
nudge_interval = 28800               # 对同一 reviewer 的催促最小间隔（默认 8 小时）
max_nudges_per_reviewer = 3          # 对同一 reviewer 最多催促几次
respect_working_hours = true         # 是否尊重 reviewer 的工作时间
default_working_hours = "09:00-18:00"  # 默认工作时间（reviewer 所在时区）
message_template = """
Hello @{reviewer_name}
I have a pull request pending your review and approval.
Could you kindly help review and approve this PR when you have a moment?
{pr_url}
"""

# GitHub username → Slack user ID 映射
[nudge.user_mapping]
"lee-miller" = { slack_id = "U01ABCDEF", timezone = "America/Los_Angeles" }
"john-doe"   = { slack_id = "U02GHIJKL", timezone = "America/New_York" }

[safety]
# 安全限制
max_files_changed = 10               # 单次修复最大改动文件数
max_lines_changed = 200              # 单次修复最大改动行数
require_test_pass = true             # 必须测试通过才提交
blocked_paths = ["*.env", "secrets/*"]  # 禁止修改的路径
```

---

## 7. 安全与风控

### 7.1 安全原则

1. **最小权限**：GitHub token 仅授予必要权限（repo, pr 读写）
2. **变更限制**：单次修复的改动量有上限，防止 AI 大范围重写
3. **路径保护**：敏感文件路径禁止自动修改
4. **测试护栏**：所有自动修改必须通过测试才提交
5. **人工兜底**：AI 不确信时 escalate 给开发者，不强行修复
6. **审计日志**：所有自动操作记录完整日志，可追溯

### 7.2 风险场景与应对

| 风险 | 应对策略 |
|------|----------|
| AI 修复引入新 bug | 强制运行测试 + 限制改动范围 |
| AI 误解 comment 意图 | 在 PR 回复中说明修改思路，reviewer 可再次指出 |
| 死循环 (AI 修复 → reviewer 不满意 → 再修复) | 设置最大修复轮次，超过后通知开发者 |
| Bot 修复循环（修复 → push → bot 重新报错） | 每 bot 每 PR 最大处理轮次 + 趋势检测（comment 数不减反增则停止） |
| 修改敏感文件 | 路径 blocklist，敏感文件变更需人工确认 |
| GitHub API rate limit | 合理设置轮询间隔，使用条件请求 (ETag) |

---

## 8. 里程碑与版本规划

### Phase 1: MVP — 核心循环

- [x] 项目初始化
- [ ] GitHub PR comment 轮询检测
- [ ] **Bot / Human comment 来源识别与分流**
- [ ] 调用 Claude Code 分析和修复 comments（含 bot comments）
- [ ] 自动 commit + push
- [ ] 自动回复 PR comments + resolve review threads
- [ ] 基本的 CLI 界面（注册 PR、查看状态）

### Phase 2: 增强能力

- [ ] Comment 智能分类（可修复 vs 需人工）
- [ ] **Bot comment 合理性判断（修复 / 误报 / 忽略）**
- [ ] **Bot 处理循环检测与防护**
- [ ] Slack/飞书 通知集成
- [ ] **Reviewer 催促功能（Slack DM）**
- [ ] **GitHub username → Slack user 映射管理**
- [ ] **每日邮件摘要（Daily Digest）**
- [ ] **CLI Dashboard 命令**
- [ ] 修复后自动运行测试
- [ ] 多 comment 批处理优化
- [ ] 修复摘要报告

### Phase 3: 自动化闭环

- [ ] Webhook 模式支持
- [ ] 自动 merge（approval + CI 通过）
- [ ] 多仓库支持
- [ ] Web Dashboard（可选）
- [ ] 修复质量统计与分析

---

## 9. CLI 使用设计

```bash
# 初始化配置
ai-pr init

# 将当前 PR 加入监控
ai-pr watch <pr-url>
# 例：ai-pr watch https://github.com/owner/repo/pull/123

# 列出所有监控中的 PR
ai-pr list

# 查看某个 PR 的处理历史
ai-pr status <pr-url>

# 手动触发催促 reviewer
ai-pr nudge <pr-url>

# 管理 GitHub → Slack 用户映射
ai-pr mapping add <github-username> <slack-user-id> [--timezone "America/Los_Angeles"]
ai-pr mapping list
ai-pr mapping remove <github-username>

# 管理监控仓库配置
ai-pr repo add <owner/repo> <local-path> [--test-command "pytest"]
# 例：ai-pr repo add infinity-microsoft/picasso ~/Github/picasso --test-command "dotnet test"
# 例：ai-pr repo add k2-fsa/sherpa-onnx ~/Github/sherpa-onnx --test-command "cmake --build build && ctest"
ai-pr repo list
ai-pr repo remove <owner/repo>

# 启动守护进程（持续监控模式）
ai-pr daemon start

# 停止守护进程
ai-pr daemon stop

# 手动触发一次检查
ai-pr check <pr-url>

# 查看日志
ai-pr logs [--pr <pr-url>] [--tail 50]

# 查看所有 PR 状态仪表盘（终端版 daily digest）
ai-pr dashboard
```

---

## 10. 成功标准

1. **功能验证**：能自动检测 comment → 修复代码 → 提交 → 回复，完成完整闭环
2. **可靠性**：在真实 PR 上运行一周，无严重误操作
3. **效率提升**：PR 合入时间从平均 3-5 天减少到 1 天以内
4. **开发者信任**：开发者愿意在睡觉时让工具自主运行

---

## 附录：竞品参考

| 工具 | 特点 | 差异点 |
|------|------|--------|
| GitHub Copilot Workspace | 代码生成与修改 | 不专注于 review 响应自动化 |
| CodeRabbit | AI code review | 侧重于做 reviewer，而非响应 review |
| Sweep AI | AI PR 创建 | 从 issue 创建 PR，不是修复 review comments |
| **AI-PR (本项目)** | **自动响应 review comments** | **专注于 review 修复闭环，跨时区加速** |
