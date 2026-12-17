---
name: init-project
description: 在新建的阿里云轻量应用服务器上初始化 TexCloud 后端项目。手动调用 /init-project 时，检查 Linux 环境，接入 Gitea，按一仓多应用规范生成、部署并验收 FastAPI、PostgreSQL、Redis 和 Alembic。
disable-model-invocation: true
---

# 初始化后端项目

面向通过 Cursor Remote SSH 在目标服务器上工作的同事。用中文说明结果，由 Agent 执行操作。这里的 `starter/` 是可复制的业务仓库骨架，**不是当前要部署的项目**。不需要下载任何特定部门的源码或配置。

## 调用与选择

- `/init-project`：先做只读预检，再补问缺少的信息。
- `/init-project 资产管理，项目名 asset，仓库 TexCloud/ops，部署到当前测试机`：使用指定项目，检查仓库是否已存在，不擅自新建第二份。
- `/init-project asset，只生成脚手架，暂不推送部署`：只在目标仓库生成并做离线检查。不要为检查安装 Docker。
- `/init-project 恢复已有项目 asset，仓库 TexCloud/ops`：检出已有分支，核对配置，不重新生成、不重置数据。

开始时定位本 `SKILL.md` 所在目录为 `SKILL_DIR`，确认执行端能读取 [starter/scripts/project.py](starter/scripts/project.py) 和 [starter/apps/_template/compose.yaml](starter/apps/_template/compose.yaml)。如果插件只在桌面端，先通过 Cursor 把本技能的 `starter/` 完整传到远端临时目录（含 `.gitignore`），不要把 Windows 路径直接交给 Linux。缺文件时停下说明，不能假设业务仓库已有脚本。

1. 读 [服务器准备与入口](server.md)，只读识别目标主机、目录、系统版本、资源、软件及现有服务。确认当前是要初始化的机器。不能把插件仓库、当前无关仓库、`/home` 根目录或生产系统当成空项目。
2. 读 [Gitea 工作流](gitea.md)，确认仓库和项目。能从已有仓库、当前分支、`apps/`、`/opt/apps/` 推断的不用重复问；多个候选必须让同事选。缺少时一次问清：**项目名、Gitea 组织/仓库、新建还是接入、只生成还是部署到当前测试机**。中文名先提议一个英文/拼音短名并让同事确认。没有域名可先做机内验收。
3. 用一句话复述目标、将要安装的软件、创建或推送的分支以及是否提供外部入口。用户未授权的安装、创建远端仓库、提交推送、部署、改已有网关或开放公网，先取得确认再做。只授权一部分就只做那部分。不要索取私钥、口令或令牌。

## 执行顺序

1. 根据 `server.md` 补齐已授权的依赖。根据 `gitea.md` 准备独立业务仓库：空仓初始化 `main` 公共模板，已有仓先确认项目并快进拉取；每套系统有自己的分支和 `apps/<项目名>/`。每次只处理一个项目。
2. 新项目在项目分支、仓库根目录执行下列命令。用已确认的值设置 `NAME`，入口 `ORIGIN` 只含协议、域名或 IP 及可选端口；没有入口就省略 `--origin`。默认自动选择空闲回环端口，明确指定时才给 `--port`。已有项目跳过 `new`，不要覆盖已有目录或端口登记。

   ```bash
   python3 scripts/project.py new "$NAME" --origin "$ORIGIN"
   python3 scripts/project.py check "$NAME"
   ```

   `check` 不启动服务；没有 Compose 时明确报告跳过项。现有仓库如果有不同的项目管理脚本，按 `gitea.md` 的兼容路径操作，不能混用两套部署机制。
3. 读 [后端约定与扩展](stack.md)。初次只交付可运行的后端、迁移基线和健康接口。除非明确要求，不创建业务表、演示菜单、登录账户、OSS 资源或前端。只生成模式到这里结束，报告生成目录、检查结果和未执行项。
4. 请求部署时，先按 `gitea.md` 审查变更、同步当前分支并验证远端提交。**同步不成功不发布**。在已确认的目标机、对应业务仓库根目录执行：

   ```bash
   python3 scripts/project.py deploy "$NAME"
   python3 scripts/project.py health "$NAME"
   ```

   只允许脚本管理 `/opt/apps/<项目名>/`、`/opt/apps/_backups/<项目名>/` 及该项目的 Compose 资源。已有部署先备份；已有目录归属不明、数据库不匹配、凭据丢失时停止。不要直接改运行目录、用共享私钥、清空卷、清理整台机器或强推分支。
5. 需要对外访问时按 `server.md` 配置和验证网关。仅机内成功不等于公网可用。部署异常先运行 `python3 scripts/project.py logs "$NAME"`，只读当前项目的脱敏日志，区分镜像、端口、迁移、依赖和网关故障。修复代码后重新检查、同步、部署；回滚必须单独确认，见 `server.md`。

## 交付标准

- 逐项报告：项目、仓库/分支与短提交号、源码及运行目录、数据库迁移、PostgreSQL/Redis 实测、网关验收。明确哪些通过、跳过或受阻，不用“容器在运行”代替接口验收。
- 只给同事已验证的可点击链接和一句验收方法。后端用 `/<项目名>/api/v1/health`，必须 HTTP 200、`code=0` 且两个依赖均正常；只有已部署并验证页面才给 `PUBLIC_URL`。没有外部入口时说明“已在服务器内验证，尚未对外开放”。
- 缺权限时只说明下一步需要谁做什么（例如给业务仓库授权公钥）。不要贴配置内容、带凭据的 URL、完整日志或虚构成功结果。
