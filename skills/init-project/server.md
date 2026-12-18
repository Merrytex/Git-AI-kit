# 阿里云轻量应用服务器：单机测试环境

## 只读预检

在 Remote SSH 的目标主机执行，记录发行版、CPU 架构、内存、磁盘、权限和已有服务。建议单项目从 2 核 2 GB、10 GB 可用盘起，实际按并发和数据量评估。内存紧张时不要同时构建多个项目。

```bash
id
cat /etc/os-release
uname -m
free -h
df -h / /opt
git --version
python3 --version
docker version
docker compose version
ss -lnt
```

确认时间正确、Gitea 可访问、Docker 能拉取指定镜像、构建能下载 Python 依赖。检查 `/opt/src`、`/opt/apps`、现有 Nginx 和 Docker Compose 项目。发现同名系统或端口冲突先核实，不能停掉别人的服务。只生成时宿主机需要 Git、SSH、Python 3.6+（标准库）；业务 Python 在镜像内。部署另需运行中的 Docker Engine、Compose v2.20+ 和目标目录写权限。

## 仅在授权后安装缺项

- 优先选已预装 Docker 的镜像；已有 Docker 不重装。只用系统可信源或团队批准的签名仓库，先确认有相应包和架构。以下为 root 或已授权 sudo 执行的示例，按缺项裁剪。不要升级整个系统、执行网络安装脚本、把账号直接加入 docker 组或关闭防火墙。
- Alibaba Cloud Linux 3 / Anolis / Rocky：`dnf install -y git openssh-clients python3 curl`。先 `dnf info docker-ce docker-compose-plugin` 检查来源；已配置适配该系统的 Docker CE 仓库时 `dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin`。只有发行版 `docker` 时用发行版配套包，不能混装不同渠道的运行时。
- Ubuntu / Debian：`apt-get update`，`apt-get install -y git openssh-client python3 curl ca-certificates`。先 `apt-cache policy docker.io docker-compose-v2 docker-compose-plugin`；发行版提供 v2 时装 `docker.io docker-compose-v2`，已接入官方 Docker CE 源时用同渠道的 `docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin`。无匹配包就报告缺少的源，不猜版本或替换仓库。
- 新装后 `systemctl enable --now docker`，复查 `docker info`、`docker compose version`。只在需外部入口时安装系统 `nginx`。如镜像不可达，使用团队批准的阿里云容器镜像服务地址或预载的同版本镜像；不要改全局镜像源、跳过 TLS 或硬编码个人加速地址。Python 构建默认使用阿里云公共 PyPI 镜像；如团队另有批准的 HTTPS 包源，在当前项目 `compose.yaml` 的 `backend.build` 中指定 `context: ./backend` 和 `args.PIP_INDEX_URL`，禁止把凭据放入构建参数。

## 部署与入口

在目标机的业务仓根使用本项目的部署命令。团队脚手架执行 `python3 scripts/project.py deploy "$NAME"`，从已推送的分支复制已跟踪文件，且首次在 `/opt/apps/<项目>/config.env` 生成运行密钥，后续保留。现有应用按它的运行说明构建，检查持久存储、服务自启动、实际端口和依赖；不要因部署换掉它的存储或解释器。

数据库和缓存使用项目专属存储，不发布宿主端口。应用只绑定 `127.0.0.1`；对外只走 Nginx 的 80/443，不对公网放通应用端口、5432 或 6379。应用运行后，用项目实际健康路由验证响应；前端项目同时测登录页或首页、静态资源和直达页面路径。若只做机内验证，到此即可。

默认部署模式按 [Nginx、HTTPS 与网址验收](gateway.md) 继续到签发证书、启用自动续期和公网验收。代理路径按应用实际消费的路径决定：模板后端内部路径为 `/api/v1/health`，对外才加项目名前缀；已有前端、API 或上传路径可能已包含项目前缀，不能统一剥离。

## 重跑、排障与回滚

- 先 `check` 和 `health`。健康且版本相同不重复部署。异常时执行 `python3 scripts/project.py logs "$NAME"`，不要粘贴密钥或完整日志。构建失败先检查镜像与依赖来源，迁移失败保留数据库现场，修改后按 Git 流程再发布。
- 更新会把上一个版本和 PostgreSQL 逻辑备份保存在 `/opt/apps/_backups/<项目>/<备份号>/`。确认备份可用、磁盘足够。首次初始化未成功时保留配置和卷，修复后重新执行 `deploy`，不得用删除数据来重试。
- 需要回退时先核对备份号和迁移兼容性，获同事确认后运行 `python3 scripts/project.py rollback "$NAME" --backup "$BACKUP"`，再验收。只恢复应用版本，**不自动降级、导入或覆盖数据库**。若旧代码与新表结构不兼容，停止并安排人工恢复。Redis 仅作缓存，不是业务数据的唯一来源。
- 新机替换已有服务器时，先由管理员恢复该项目的配置和数据、核实持久卷与分支。不能把连接到空库当成恢复成功。该模板为单机起步方案，不承诺高可用或零停机。
