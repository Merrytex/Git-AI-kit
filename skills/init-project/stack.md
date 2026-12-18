# 后端开发约定

以下是团队脚手架和全新模块的约定，不是现有应用接入的迁移要求。导入项目沿用实际框架、认证和存储，按 [导入现有应用](source-import.md) 适配部署和验收。

- 一仓多应用，`main` 管公共骨架 `apps/_template/`，业务分支 `project/<项目名>` 只改 `apps/<项目名>/`。模板不能放业务数据、示例账户或部门配置。项目名是目录、路由、资源隔离的唯一标识，发布后不要直接改名。
- 后端 Python 3.11+（模板用 3.12）、FastAPI、Pydantic v2、SQLAlchemy 2.x 异步 ORM + asyncpg、PostgreSQL、Redis、Alembic。后续扩展走 `backend/app/api/v1` → `services` → `repositories`；模型放 `models/`，输入输出放 `schemas/`，连接与配置放 `core/`。路由不直接拼 SQL。新增模块参考健康接口的调用链，不复制演示业务。
- 内部 `/api/v1/`，对外 `/<项目名>/api/v1/`。成功 `{"code":0,"message":"success","data":...}`，失败 `{"code":非零,"message":"可公开原因","data":null}`，同时返回正确的 HTTP 状态。健康检查执行数据库版本查询和 Redis PING，不能返回连接串、堆栈或机器信息。
- `INFRA_MODE=local` 指**目标机 Compose 内部网络**。每项目独立 PostgreSQL 实例、数据库与同名 schema（`app_` + 短横线转下划线），应用只用该 schema 的普通角色。表结构变更必须有 Alembic 迁移；将新模型导入 `app/models/__init__.py`，在隔离开发库生成并审核迁移，测试升级与兼容性后提交 `alembic/versions/`。不要用 `create_all` 代替迁移。禁止操作其他库、`public` 或其他 schema。
- Redis 每项目独立实例，默认用 0 号库；不同实例同库号不冲突。缓存键仍以 `<项目名>:` 开头。需要登录时增加 JWT，Redis 保存有过期时间的会话/撤销状态，签名密钥独立注入，不在初始化时创建默认管理员。
- 文件需求启用阿里云 OSS，统一走 `/api/v1/files`，对象键强制带 `<项目名>/` 前缀。优先使用实例角色或短期授权，限制到项目路径；未配置时不暴露上传接口。无需为运行健康检查申请 OSS。
- `project.json` 只登记公开元数据，`nginx.location.conf` 为对应入口。运行配置 `config.env` 仅留在部署目录，权限 600，不进版本库。接入托管 PostgreSQL/Redis、共享网关或已有 `config.env` 时先确认实例、库/schema、Redis 库号/前缀、备份和迁移权限，另行适配；不要同时启动本地替代库。
- 如后续增加前端，使用 React 18 + TypeScript + Vite、Ant Design 5、Axios，按需 Pro 组件和 ECharts 5；`pages → components → api → utils`，统一在 `frontend/src/project.ts` 定义 API base 和 `WEBAPP_BASENAME`。页面 `/<项目名>/webapp/`，与 Vite base、React basename、`PUBLIC_URL` 一致。本技能默认只生成后端，预留页面地址不代表页面已上线。
