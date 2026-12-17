# 业务后端工作区

使用 Cursor 的 `/init-project` 管理项目。`main` 保留公共 `apps/_template/`，业务分支 `project/<name>` 对应 `apps/<name>/`。先确认项目并快进拉取，再改代码；不得把其他系统一起发布。

在业务仓库根目录执行（将 `asset` 替换为项目名）：

```bash
# 只在新分支首次创建时执行，已有项目跳过
python3 scripts/project.py new asset
python3 scripts/project.py check asset
# 检查差异、提交并推送对应 Gitea 分支后，在目标机执行
python3 scripts/project.py deploy asset
python3 scripts/project.py health asset
python3 scripts/project.py logs asset
```

宿主机 Python 3.6+，运行需要 Docker 和 Compose v2.20+。`new` 可增加 `--origin https://example.com`、`--port 18001`。`project.json` 登记非敏感信息；首次部署生成 `/opt/apps/<name>/config.env`，单独安全备份，勿提交或打印。项目拥有独立数据库、schema、Redis 与持久卷。更新前备份在 `/opt/apps/_backups/<name>/`，确认数据库兼容后才能执行 `python3 scripts/project.py rollback asset --backup <备份号>`，此操作不恢复数据库。

接口 `/<name>/api/v1/health` 需由 Nginx 引入部署目录 `current/nginx.location.conf` 后访问。项目默认仅在服务器回环地址提供 `/api/v1/health`，无前端。
