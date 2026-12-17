# ai-kit

研发部共用的 Cursor 规则、Skill 和提示词。规则和 Skill 随 Cursor 插件下发。`prompts/` 只给人复制，Cursor 不会自动加载。

## 目录

```text
ai-kit/
  skills/          # 多步流程。聊天里用 /技能名 调用
  rules/           # 短约束。按 frontmatter 决定何时生效
  prompts/         # 给人复制的短模板
```

## 规则何时生效

| frontmatter | 行为 |
| --- | --- |
| `alwaysApply: true` | 每次 Agent 对话都带上 |
| `alwaysApply: false` 且写了 `globs` | 上下文里有匹配文件才挂上 |
| `alwaysApply: false` 且只有 `description` | Agent 判断相关才加载 |
| `alwaysApply: false` 且两者都没有 | 只有聊天里 `@规则名` 才进入 |

匹配上的规则会一起生效。

## Skill 怎么用

`skills/<名字>/SKILL.md` 的 `name` 必须和文件夹名一致。

- 输入 `/new-page`，只挂在这一条消息上
- 输入 `@new-page`，作为上下文附上
- `description` 写清使用时机时，Agent 也可能自己加载

## 项目稳定性审查

安装或刷新 AI Kit 后，打开要审查的业务项目，在 Cursor 新对话中输入：

- `/stability-review`：立即只读审查整个业务项目，覆盖已有代码和工作区变更。按模块分批检查，在聊天中报告覆盖情况、发布风险和回归方案。
- `/stability-review 只检查当前工作区的改动，重点看异常处理和兼容性`：检查提交前的回归风险。
- `/stability-review 检查订单模块，重点看并发提交、超时重试和数据一致性`：沿指定业务链路检查。

[审查提示词全文](skills/stability-review/SKILL.md) 仅在手动调用时加载。它只报告问题，不改代码。每个已确认缺陷都应包含代码位置、触发条件、实际影响、最小修复方案和回归断言。

## 导入到 Cursor

需要 Teams 或 Enterprise。管理员打开 Dashboard → Plugins & MCPs → Team Marketplaces → Import from a repository，贴本仓库地址。插件安装方式选 Required，并打开 Auto Refresh。

同事在 Customize → Rules 和 Customize → Skills 里查看。改 `.tsx`、`.jsx`、`.vue`、`.css` 时，`site-style` 会挂上。新建页面时输入 `/new-page`。

仅连接 GitHub 不会安装技能。未使用团队插件时，也可以从仓库下载 `skills/stability-review/` 目录，放到个人的 `~/.cursor/skills/stability-review/` 下，确保其中直接包含 `SKILL.md`。已有同名技能时先核对，避免覆盖本地修改。

在cursor中可以直接使用

## 继续加内容

- 新规则：在 `rules/` 增加一个 `.mdc`
- 新流程：在 `skills/<名字>/SKILL.md` 增加一份，`name` 与文件夹名相同
- 给人复制的句子：放进 `prompts/`，不要放进 `rules/` 或 `skills/`
