# Gitea 与项目隔离

## 定位与授权

- 默认地址 `git@git.texcloud.co:<组织>/<业务仓库>.git`，组织可建议 `TexCloud`，仓库名由用户确认。`ai-kit` 是插件仓，不能当业务远端。使用已有代码目录或独立的 `/opt/src/<仓库名>`，与部署目录分离。不要把仓库克隆进其他 Git 仓库。
- 已有仓库检查 `git status -sb`、`git remote get-url origin`、`git branch -avv`。将确认的 SSH 地址设为 `REMOTE`，用 `git ls-remote --symref "$REMOTE"` 检查引用和默认分支。仅处理与确认地址一致的 SSH 远端；不把含令牌的 URL 发到聊天。首次连接先由管理员核对 Gitea SSH 主机指纹。不要关闭主机校验。
- 使用受信任的 SSH 身份。新机无授权时，按团队流程为该仓库生成独立 Ed25519 密钥，私钥只留在当前账号的 `~/.ssh`、权限 600；已有同名文件不覆盖。只交付 `.pub` 给管理员，在 Gitea 仓库设置 → 部署密钥中授权。只读部署与开发推送分开授权，默认只读，开发需要有写权限的个人身份或经批准的专用写密钥。指定身份用仓库级 `core.sshCommand` 或本次 `GIT_SSH_COMMAND`，不改全局配置。不要复用插件仓的部署密钥。
- `Permission denied` / 仓库不可见不代表空仓。先停在授权步骤。确认为新仓且获批后，通过已授权的 Gitea 集成或请组织管理员新建**私有空仓**，不初始化 README、许可证和 `.gitignore`。不要索要访问令牌。`git ls-remote` 成功且无引用才算空仓。
- 本地没有仓库时，在确认的空目录执行 `git clone "$REMOTE" "$REPO"`，之后命令全部在 `$REPO` 根执行。核对 Git 提交人身份，缺失时让同事确认，仅设仓库级身份。工作树有其他改动、分支分叉、受保护或存在不可判定的历史时停下，保留现场。禁止强推、硬重置或替用户丢弃改动。

## 首次建仓

仅限已确认的空仓；只生成、明确不连接远端时可在独立新目录 `git init -b main`，后续再绑定已确认的空仓。初始化前确认目录除 `.git` 外没有文件。下列命令逐步执行，失败即停。`SKILL_DIR` 指向本技能在目标机的实际目录。

```bash
if [ "$(git branch --show-current)" != main ]; then git switch --orphan main; fi
cp -R "$SKILL_DIR/starter/." .
git status --short --untracked-files=all
```

检查 `.gitignore` 已复制、`apps/_template` 仅含模板、无缓存或凭据。只生成模式未授权提交时，保持未提交，在空仓 `main` 直接运行 `new` 做预览；以后先单独提交公共骨架，再切分支提交应用，不重复运行 `new`。授权后：

```bash
git add -- .gitignore README.md scripts/project.py apps/_template
git diff --cached --check
git diff --cached --stat
git commit -m "chore: 初始化团队后端公共骨架"
git push -u origin main
```

确认 Gitea 默认分支为 `main`。仅初始化公共骨架时允许改 `main`；以后业务代码不直接提交到 `main`。

## 新建或接入

1. `git fetch origin`，列出本地 `apps/`、`origin/main` 的应用目录、`origin/project/*`、其他既有项目分支和 `/opt/apps/`。一个分支看不到其他未合并应用，**不能仅凭当前目录判断重名**。新名字必须以小写字母开头，只含小写英文字母、数字和中划线，最长 40 字符，不能以中划线结尾。已有同名分支、目录或部署时先确认接入，不能再生成。端口也要核对其他待部署项目的 `project.json`。
2. **新项目**从最新 `origin/main` 建独立分支：`git switch --no-track -c "project/$NAME" origin/main`，再执行 `new`。**已有项目**选择实际分支，已有本地分支用 `git switch "$BRANCH"`，否则 `git switch --track -c "$BRANCH" "origin/$BRANCH"`。核对目录对应后，改动前 `git pull --ff-only origin "$BRANCH"`。不要在运行目录里切分支。
3. **老仓兼容**：如果有 `scripts/list-projects.sh`、`use-project.sh`、`new-project.sh`、`git_pull.sh`、`git_sync.sh`、`deploy.sh`，先检查仓库约定和这些脚本的实际行为；仅在不丢改动、不跨应用、不暴露凭据时用它们完成选项目 → 拉最新 → 创建/接入 → 同步 → 发布 → 验收。不要假设它们随本技能提供。普通非空仓缺少兼容模板时，先给出差异和接入方案，未经确认不能拷贝覆盖或改造原有仓库。

## 同步与发布

再次确认工作树和分支，已有分支先检查远端有无更新；有更新时先安全合并并复验。只暂存 `apps/$NAME/` 的本次变更，检查暂存区无其他项目、密钥、真实配置和临时文件。无变更跳过提交，仍须校验远端。

```bash
git add -- "apps/$NAME/"
git diff --cached --check
git diff --cached --stat
git commit -m "feat($NAME): 初始化后端服务"
git push -u origin "project/$NAME"
git rev-parse HEAD
git ls-remote --exit-code origin "refs/heads/project/$NAME"
```

上面以新骨架为例。受保护分支走团队评审流程。部署机只有读权限时，开发者在独立工作副本完成推送，再在部署机快进拉取。仅在工作树干净、部署分支与对应 Gitea 分支提交一致时部署。远端拒绝、冲突或无法验证时，停止发布并保留本地工作。
