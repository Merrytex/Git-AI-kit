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

## 导入到 Cursor

需要 Teams 或 Enterprise。管理员打开 Dashboard → Plugins & MCPs → Team Marketplaces → Import from a repository，贴本仓库地址。插件安装方式选 Required，并打开 Auto Refresh。

同事在 Customize → Rules 和 Customize → Skills 里查看。改 `.tsx`、`.jsx`、`.vue`、`.css` 时，`site-style` 会挂上。新建页面时输入 `/new-page`。

## 继续加内容

- 新规则：在 `rules/` 增加一个 `.mdc`
- 新流程：在 `skills/<名字>/SKILL.md` 增加一份，`name` 与文件夹名相同
- 给人复制的句子：放进 `prompts/`，不要放进 `rules/` 或 `skills/`
