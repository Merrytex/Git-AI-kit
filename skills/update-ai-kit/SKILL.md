---
name: update-ai-kit
description: Syncs the team ai-kit Cursor local plugin (~/.cursor/plugins/local/ai-kit/) from a fixed Git cache with force-push recovery, Remote-SSH host guard, legacy marketplace cache conflict detection, change reporting, and optional background auto-update scheduling (macOS launchd / Windows Task Scheduler). Use when the user invokes /update-ai-kit or asks to update, sync, upgrade, check status, or enable/disable auto-update for ai-kit (e.g. "更新一下 ai-kit", "更新 ai-kit", "同步 ai-kit", "开启 ai-kit 自动更新", "关闭 ai-kit 自动更新").
---

# ai-kit 一键自更新与后台自动同步

面向研发部同事，将 `ai-kit` 统一维护在本机 `~/.cursor/plugins/local/ai-kit/`，无需手动卸载重装，也无需关心代码仓库 clone 在哪里。所有操作由 Agent 直接执行脚本并用简体中文汇报结果。

## 支持模式

- **立即更新（默认）**：`/update-ai-kit` 或「更新一下 ai-kit」/「同步 ai-kit」
  - 拉取最新仓库到固定缓存 `~/.cache/ai-kit/repo`（`git fetch --prune` + `reset --hard`，自动兼容强推及根目录 / `plugins/ai-kit/` 两种结构），直接覆盖同步 `~/.cursor/plugins/local/ai-kit/`，汇报版本/提交变化、技能与规则增改以及旧版冲突检测结果。
- **开启后台自动更新**：`/update-ai-kit 开启自动更新`（可附加间隔，如「每 60 分钟」，默认 30 分钟）
  - 先完成一次立即同步验证通路，再为本机配置静默定时任务（macOS `launchd` / Windows 计划任务 / Linux 本地桌面 `systemd --user`），开机/登录及每 30 分钟后台自动同步。
- **关闭后台自动更新**：`/update-ai-kit 关闭自动更新`
  - 卸载并删除本机定时任务，保留已安装的 `ai-kit` 插件本体。
- **查看状态（只读）**：`/update-ai-kit 状态` / `/update-ai-kit 检查状态`
  - 查看当前版本、提交、上次同步时间、已安装技能与规则、旧版缓存冲突及自动更新开关与最近日志。

## 脚本定位与跨平台调用

定位本 `SKILL.md` 所在目录为 `SKILL_DIR`（通常为 `~/.cursor/plugins/local/ai-kit/skills/update-ai-kit`），使用脚本：

- **macOS / Linux 本地桌面**：执行 [update_ai_kit.py](scripts/update_ai_kit.py)
- **Windows**：优先执行原生无 Python 依赖的 [update_ai_kit.ps1](scripts/update_ai_kit.ps1)（如已安装 Python 3 也可运行 `update_ai_kit.py`）

### 常用命令

**macOS / Linux 本地桌面：**

```bash
# 立即更新（如需指定仓库或分支，追加 --repo <URL> --branch <分支>）
python3 -B "$SKILL_DIR/scripts/update_ai_kit.py" sync

# 开启后台自动更新（默认每 30 分钟 + 开机/登录）
python3 -B "$SKILL_DIR/scripts/update_ai_kit.py" enable-auto
# 自定义间隔：--interval-minutes 60

# 关闭后台自动更新
python3 -B "$SKILL_DIR/scripts/update_ai_kit.py" disable-auto

# 只读查看状态
python3 -B "$SKILL_DIR/scripts/update_ai_kit.py" status
```

**Windows (PowerShell)：**

```powershell
# 立即更新（如需指定仓库或分支，追加 -Repo <URL> -Branch <分支>）
powershell -NoProfile -ExecutionPolicy Bypass -File "$SKILL_DIR/scripts/update_ai_kit.ps1" sync

# 开启后台自动更新（默认每 30 分钟 + 登录时静默无弹窗运行）
powershell -NoProfile -ExecutionPolicy Bypass -File "$SKILL_DIR/scripts/update_ai_kit.ps1" enable-auto

# 关闭后台自动更新
powershell -NoProfile -ExecutionPolicy Bypass -File "$SKILL_DIR/scripts/update_ai_kit.ps1" disable-auto

# 只读查看状态
powershell -NoProfile -ExecutionPolicy Bypass -File "$SKILL_DIR/scripts/update_ai_kit.ps1" status
```

## 安全红线

1. **严禁绕过 Remote-SSH 防误操作检查**：禁止传入 `--allow-remote` 或 `-AllowRemote`。若脚本返回退出码 `2`（检测到当前在 Remote-SSH 远程 Linux 服务器上），立即中止执行，切勿尝试在服务器上安装插件或反向 SSH，直接提醒同事切回本机桌面 Cursor 窗口再发 `/update-ai-kit`。
2. **严禁静默删除旧版 Marketplace 缓存**：若脚本报告 `~/.cursor/plugins/cache/ai-kit` 或 `~/.cursor/plugins/cache/*/ai-kit` 存在冲突，不要擅自 `rm -rf`，而是明确提醒同事在 Cursor 的 **Plugins → Installed** 中手动卸载旧的 Marketplace 版 `ai-kit`（只需清理一次）。
3. **不修改业务项目仓库**：更新只读写 `~/.cache/ai-kit/` 与 `~/.cursor/plugins/local/ai-kit/`，不影响同事当前打开的任意业务代码目录。
4. **遇鉴权失败给出明确指引**：若默认 SSH 地址拉取失败（如未配置 Gitea SSH 密钥），引导用户配置密钥或改用 HTTPS 地址重试（例如 `/update-ai-kit --repo https://git.texcloud.co/TexCloud/ai-kit.git`），切勿在回复中输出任何令牌或私钥内容。

## 汇报规范

执行完成后，用简体中文简洁清晰地向用户汇报：

1. **版本与提交**：从哪个版本/commit 更新到了哪个版本/commit（若已是最新则直接说明；若检测到上游强推已自动对齐也如实说明）。
2. **变更明细**：新增、更新或移除了哪些技能（`skills/`）与规则（`rules/`）；首次托管同步时说明当前已安装的技能与规则清单。
3. **冲突提醒（如有）**：若检测到旧版 Marketplace 缓存或 `~/.cursor/skills/` 同名个人技能，醒目提示路径与一次性的清理建议。
4. **后台自动更新与生效提示**：说明当前后台自动更新开关状态；如有新增技能或规则，提醒同事若 `/` 补全列表尚未立即刷新，可执行 `Developer: Reload Window` 或新开对话生效。
