# ai-kit

研发部共用的 Cursor 规则、Skill 和提示词。规则和 Skill 随 Cursor 插件下发。`prompts/` 只给人复制，Cursor 不会自动加载。

## 快速安装与一键自更新

统一将本插件维护在本机 `~/.cursor/plugins/local/ai-kit/`。新同事首次复制一行命令安装，之后在聊天里直接发 `/update-ai-kit` 或说「更新一下 ai-kit」即可完成覆盖同步，无需手动卸载重装。

### 首次安装（复制一行命令）

**macOS（Terminal）：**

```bash
C="$HOME/.cache/ai-kit/repo"; ([ -d "$C/.git" ] && git -C "$C" fetch --prune origin && git -C "$C" checkout -B main origin/main && git -C "$C" reset --hard origin/main || (mkdir -p "$(dirname "$C")" && git clone --branch main git@git.texcloud.co:TexCloud/ai-kit.git "$C")) && S=$([ -f "$C/plugins/ai-kit/skills/update-ai-kit/scripts/update_ai_kit.py" ] && echo "$C/plugins/ai-kit" || echo "$C") && python3 -B "$S/skills/update-ai-kit/scripts/update_ai_kit.py" sync --skip-fetch
```

**Windows（PowerShell）：**

```powershell
$c="$env:USERPROFILE\.cache\ai-kit\repo"; if(Test-Path "$c\.git"){git -C $c fetch --prune origin; git -C $c checkout -B main origin/main; git -C $c reset --hard origin/main}else{New-Item -ItemType Directory -Force (Split-Path $c)|Out-Null; git clone --branch main git@git.texcloud.co:TexCloud/ai-kit.git $c}; $s=if(Test-Path "$c\plugins\ai-kit\skills\update-ai-kit\scripts\update_ai_kit.ps1"){"$c\plugins\ai-kit"}else{$c}; & powershell -NoProfile -ExecutionPolicy Bypass -File "$s\skills\update-ai-kit\scripts\update_ai_kit.ps1" sync -SkipFetch
```

> 如本机未配置 Gitea SSH 密钥，将上述命令中的 `git@git.texcloud.co:TexCloud/ai-kit.git` 替换为 `https://git.texcloud.co/TexCloud/ai-kit.git` 即可。

### 日常自更新与后台自动更新

装好之后，在本机桌面 Cursor 聊天里直接输入：

- `/update-ai-kit` 或「更新一下 ai-kit」：自动从固定本地缓存 `~/.cache/ai-kit/repo` 执行 `git fetch` + `reset --hard`（上游强推也能平滑对齐），兼容根目录与 `plugins/ai-kit/` 结构，直接覆盖同步 `~/.cursor/plugins/local/ai-kit/`，并汇报版本/提交变化、技能与规则增改明细。
- `/update-ai-kit 开启自动更新`：先同步一次，再自动配置本机定时任务（macOS `launchd` / Windows 计划任务），开机/登录及每 30 分钟后台静默同步；急着用新版时随时再发 `/update-ai-kit` 即可。
- `/update-ai-kit 关闭自动更新`：移除本机后台定时任务，保留已安装插件。
- `/update-ai-kit 状态`：只读查看当前版本、提交、已安装技能/规则、旧版缓存冲突与自动更新状态。

[update-ai-kit](skills/update-ai-kit/SKILL.md) 内置两项自动保护：

- **旧版冲突提醒**：若检测到残留旧的 Marketplace 缓存版 `ai-kit`（`~/.cursor/plugins/cache/*/ai-kit`）或 `~/.cursor/skills/` 下同名技能，会主动提醒去卸载旧版（只需清理一次）。
- **Remote-SSH 防误操作**：连着远程 Linux 服务器（例如刚用完 `/init-project`）时会自动识别并中止，避免把插件误更新到服务器上。

维护者在 `ai-kit` 根目录运行 `python3 -B -m unittest discover -s skills/update-ai-kit/tests -v` 检查自更新技能、同步、强推恢复、冲突检测、Remote-SSH 防护与定时任务配置逻辑。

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

## 在阿里云轻量服务器初始化并发布项目

安装或刷新 AI Kit，用 Cursor Remote SSH 连接目标测试机，在聊天里输入：

- `/init-project`：先检查环境，再确认项目名、Gitea 仓库和要执行的操作。
- `/init-project 资产管理，项目名 asset，仓库 TexCloud/ops，只生成脚手架，不推送部署`
- `/init-project 资产管理，项目名 asset，仓库 TexCloud/ops，部署到当前服务器，给我访问网址`
- `/init-project 项目名 asset，使用 @已有项目，部署到当前服务器，入口 asset.example.com`

[init-project](skills/init-project/SKILL.md) 仅手动调用。新项目可生成 FastAPI、PostgreSQL、Redis、Alembic 和 Docker Compose；[导入现有应用](skills/init-project/source-import.md) 时沿用技术栈，默认只导入代码，不恢复归档里的旧数据。默认部署时由 [Nginx 与 HTTPS 流程](skills/init-project/gateway.md) 签发、续期证书并验收公网网址；仍可明确要求仅内网。只部署后端时给健康接口，有登录页面时同时说明首次账号和取密方式。

手动安装或更新时同步整个 `skills/init-project/`（包括 `starter/.gitignore` 和 `scripts/`），不能只复制 `SKILL.md`。技能不携带共享密钥或业务账号。

维护者在 `ai-kit` 根目录运行 `python3 -B -m unittest discover -s skills/init-project/tests -v` 检查技能文件、脚手架、Git 同步和 Nginx 配置生成。`RUN_NGINX_TEST=1` 使用临时端口、目录和本地测试证书实测 HTTPS 代理；`RUN_DOCKER_TEST=1` 使用临时 Git 远端和独立容器实测部署、依赖故障、更新和回滚。

## 项目稳定性审查

安装或刷新 AI Kit 后，打开要审查的业务项目，在 Cursor 新对话中输入：

- `/stability-review`：立即只读审查整个业务项目，覆盖已有代码和工作区变更。按模块分批检查，在聊天中报告覆盖情况、发布风险和回归方案。
- `/stability-review 只检查当前工作区的改动，重点看异常处理和兼容性`：检查提交前的回归风险。
- `/stability-review 检查订单模块，重点看并发提交、超时重试和数据一致性`：沿指定业务链路检查。

[审查提示词全文](skills/stability-review/SKILL.md) 仅在手动调用时加载。它只报告问题，不改代码。每个已确认缺陷都应包含代码位置、触发条件、实际影响、最小修复方案和回归断言。

## 在 Linux 服务器部署 Mihomo 仅 Google 代理

安装或刷新 AI Kit，用 Cursor / Antigravity Remote-SSH 连接目标 Ubuntu / Debian（`x86_64`）服务器，在聊天里输入：

- `/mihomo-google-proxy`：先执行只读预检，再确认节点来源与操作模式。
- `/mihomo-google-proxy 使用 /tmp/clash.yml 部署`：导入已有 Clash 配置中的节点，完成内核 SHA256 校验安装、回环监听加固、SSH 代理环境注入与 4 项分流验收。
- `/mihomo-google-proxy 放行 github.com openai.com`：在 `MATCH,DIRECT` 前安全追加放行域名并重启生效。
- `/mihomo-google-proxy 验收`：检查 `127.0.0.1` 监听、Google/Antigravity 接口代理响应与非 Google 直连 IP。
- `/mihomo-google-proxy 卸载`：停止服务并完整清理配置、快捷命令与 `/etc/environment` 代理变量。

[mihomo-google-proxy](skills/mihomo-google-proxy/SKILL.md) 仅手动调用，不携带任何节点密码或 UUID。手动安装或更新时需同步整个 `skills/mihomo-google-proxy/`（包含 `reference.md` 和 `scripts/`），不能只复制 `SKILL.md`。

维护者在 `ai-kit` 根目录运行 `python3 -B -m unittest discover -s skills/mihomo-google-proxy/tests -v` 检查技能规范、配置渲染/安全审计与脚本逻辑。

## 生成企业级技术架构与业务图表

安装或刷新 AI Kit 后，在聊天里直接输入 `/tech-diagram` 或描述需求，按统一 SaaS 矢量风格（纯白画布 + 居中卡片 + 语义胶囊 + 正交折线）生成 6 类高频图表，默认输出离线单文件 HTML（支持浏览器一键导出纯 SVG / 2× 高清 PNG）：

- `/tech-diagram 画一张 WMS 双轨系统架构图`：分层架构图（`architecture.html`），支持双轨隔离与层间总线胶囊。
- `/tech-diagram 画一张采购到入库上架的跨系统泳道流程图`：跨职能泳道图（`swimlane.html`），虚线网格区分阶段与系统。
- `/tech-diagram 画一张支付回调幂等时序图`：时序交互图（`sequence.html`），含分阶段色带、编号步骤与同步/异步消息。
- `/tech-diagram 画一张订单全生命周期状态机图`：状态机图（`state-machine.html`），区分流转态、正常终态与异常隔离域。
- `/tech-diagram 画一张双轨库存数据模型 ER 图`：数据模型 ER 图（`er-diagram.html`），分域展示表结构、`PK/FK/UK` 与 `1:N` 基数。
- `/tech-diagram 画一张平台能力全景矩阵图`：功能全景能力矩阵图（`capability-matrix.html`），适配方案评审与汇报 PPT。

详细 Design Tokens、连线配置协议与 6 套离线模板见 [tech-diagram](skills/tech-diagram/SKILL.md)、[reference.md](skills/tech-diagram/reference.md) 与 [效果图展示](skills/tech-diagram/showcase.md)。手动安装或更新时需同步整个 `skills/tech-diagram/`（包含 `templates/` 与 `assets/`）。

维护者在 `ai-kit` 根目录运行 `python3 -B -m unittest discover -s skills/tech-diagram/tests -v` 检查技能规范、离线模板与连线引用完整性。

## 导入到 Cursor

需要 Teams 或 Enterprise。管理员打开 Dashboard → Plugins & MCPs → Team Marketplaces → Import from a repository，贴本仓库地址。插件安装方式选 Required，并打开 Auto Refresh。

同事在 Customize → Rules 和 Customize → Skills 里查看。改 `.tsx`、`.jsx`、`.vue`、`.css` 时，`site-style` 会挂上。新建页面时输入 `/new-page`。

仅连接 GitHub 不会安装技能。未使用团队插件时，也可以从仓库下载 `skills/stability-review/` 目录，放到个人的 `~/.cursor/skills/stability-review/` 下，确保其中直接包含 `SKILL.md`。已有同名技能时先核对，避免覆盖本地修改。

测试连通性

## 继续加内容

- 新规则：在 `rules/` 增加一个 `.mdc`
- 新流程：在 `skills/<名字>/SKILL.md` 增加一份，`name` 与文件夹名相同
- 给人复制的句子：放进 `prompts/`，不要放进 `rules/` 或 `skills/`
