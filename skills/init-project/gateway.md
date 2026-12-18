# Nginx、HTTPS 与网址验收

在 SSH 目标机实际执行本流程。先确认应用已在 `127.0.0.1:<应用端口>` 启动，健康接口及已有前端正常。只有内网部署要求时不执行公网签发。

## 1. 确认公网入口与路由

- 优先使用用户给出或本项目已登记的域名。用公网 DNS 查询核对实际 A/AAAA 记录、以及 CDN（如果有）能否把 ACME 验证请求送到本机；不能只检查服务器的 `/etc/hosts`。多个地址必须都能处理验证，不能猜测改 DNS。
- 没有域名时，从阿里云轻量控制台或受信的实例元数据核对这台服务器的 `public-ipv4` / `eipv4`。使用阿里云实例元数据时，先从 `100.100.100.200/latest/api/token` 获取短时 IMDSv2 令牌，再读取 `/latest/meta-data/public-ipv4` 或 `/latest/meta-data/eipv4`；不记录令牌，不用私网地址或共享出口地址代替。没有可验证的公网 IPv4 时，保留机内部署，说明需要绑定公网 IP 或准备指向入口的域名。
- 确认主机和阿里云轻量防火墙允许公网访问 TCP 80（HTTP-01 验证与 HTTP 跳转）及 443（HTTPS）。有权限时只添加本次发布所需的规则；无权限时请管理员放行指定端口。应用端口和数据库端口继续只在机内使用。
- 先从目标机逐个请求上游的真实路径，再确定项目前缀策略：
  - `template`：只代理 `/<项目>/api/v1/`，在转发时去掉 `/<项目>`。适用于团队后端脚手架，不会凭空产生前端。
  - `preserve-prefix`：代理 `/<项目>/`，保留原始路径和查询串。适用于自身已识别项目前缀的前端/API。
  - `strip-prefix`：代理 `/<项目>/`，转发时去掉 `/<项目>`。适用于上游从根路径服务的应用；还须验证前端构建基路径、静态资源、API 地址、SPA 直达页面和重定向均适配外部前缀。
- 已有应用的网页、API 分别在 `/<项目>/webapp/` 和 `/<项目>/api/v1/` 时，两者都能直接访问才选 `preserve-prefix`；如果路径规则或上游不同，分别配置和验证。验收时检查重定向是否丢了前缀、静态资源是否误返回 HTML、API 是否误返回前端页面。浏览器中使用查询串访问文件时，网关访问日志不记录查询串或可能带凭据的 Referer。

## 2. 配置 Nginx 的签发入口

未安装时通过 [服务器准备](server.md) 的可信系统包源安装 `nginx`。先检查 `nginx -T` 中与目标 `server_name`、80/443 和项目路径匹配的站点，以实际主配置的 `include` 为准，不在聊天中粘贴完整输出。

对新建且无冲突的域名/IP 虚拟主机，先在工作临时目录渲染 `challenge` 配置。设置 `HOST`（小写域名或 IPv4，不含协议和端口）、`NAME`、`PORT`（已验收的回环上游端口）、`ROUTE`（上面的路由策略）和 `WEBROOT`（例如 `/var/www/texcloud-acme`）。创建 Nginx 可读的 `$WEBROOT/.well-known/acme-challenge`，生成：

```bash
python3 "$SKILL_DIR/scripts/render_gateway.py" challenge \
  --project "$NAME" --host "$HOST" --port "$PORT" --webroot "$WEBROOT" > "$WORK/challenge.conf"
```

将其安装到本机实际加载的 `http` 级站点配置目录，例如 `/etc/nginx/conf.d/init-project-$NAME.conf`。该阶段只对这个主机名/IP 提供 ACME 路径，不在 HTTP 上发布登录页。已有匹配虚拟主机时，**不要创建第二个同名 `server`**；备份并在对应的 80 `server {}` 里添加或复用 `/.well-known/acme-challenge/`，确保它不被全站重定向或其他规则吞掉。已有匹配证书且续期可用时直接复用，不重签或覆盖。

每次修改先 `nginx -t`，再平滑重载；首次安装则启用并启动服务。失败时恢复这次修改，不动其他站点。在挑战目录放一个临时探测文件，从公网请求验证返回内容后移除。若没有外部测试条件，ACME 的 HTTP-01 结果也可用于判断 80 是否从 CA 可达。

## 3. 自动签发、装载与续期

首选可信渠道的 Certbot，使用 Webroot HTTP-01 自动验证，不停 Nginx。域名用 `-d "$HOST"`；公网 IPv4 证书需要 **Certbot 5.4 及以上**，用 `--ip-address "$HOST" --preferred-profile shortlived`。IP 证书约 6 天有效，签发成功后必须配置自动续期。发行版版本过旧时可用官方 `certbot/certbot` 镜像或其可信镜像渠道，验证客户端版本并固定所用版本或摘要，不执行来源不明的安装脚本。官方说明：[Certbot 的 IP 证书支持](https://letsencrypt.org/2026/03/11/shorter-certs-certbot)。

使用已配置的 ACME 账号；新账号用已提供的运维邮箱，或在客户端及 CA 支持时选择无需邮箱的非交互注册，不索取用户凭据。用同一个 Webroot 和证书名称重跑，避免重复签发。准备 Bash 数组 `ACME`（宿主 `ACME=(certbot)`，或挂载了 `/etc/letsencrypt`、`/var/lib/letsencrypt`、`/var/log/letsencrypt` 和同路径 `$WEBROOT` 的 `docker run --rm ...`）、`ACCOUNT_ARGS`（按需设定 `--agree-tos -m "$ACME_EMAIL"` 或 `--agree-tos --register-unsafely-without-email`）和 `IDENTIFIER`（域名或 IP 对应的参数）。执行：

```bash
# 宿主版用 ACME=(certbot)。如果用容器版，CERTBOT_IMAGE 为已核对的镜像引用：
(umask 077; mkdir -p /etc/letsencrypt /var/lib/letsencrypt /var/log/letsencrypt)
ACME=(docker run --rm
  -v /etc/letsencrypt:/etc/letsencrypt
  -v /var/lib/letsencrypt:/var/lib/letsencrypt
  -v /var/log/letsencrypt:/var/log/letsencrypt
  -v "$WEBROOT:$WEBROOT" "$CERTBOT_IMAGE")
# 域名用 IDENTIFIER=(-d "$HOST")；公网 IPv4 用：
IDENTIFIER=(--ip-address "$HOST" --preferred-profile shortlived)
"${ACME[@]}" certonly --non-interactive --keep-until-expiring \
  "${ACCOUNT_ARGS[@]}" --cert-name "$HOST" --webroot --webroot-path "$WEBROOT" "${IDENTIFIER[@]}"
```

验证证书 SAN 包含目标域名/IP、证书在有效期内，使用 CA 生成的 `fullchain.pem` 和 `privkey.pem`。证书与私钥只留部署机，不提交 Git。新站点渲染并替换同一受管理的 `challenge` 文件：

```bash
python3 "$SKILL_DIR/scripts/render_gateway.py" https \
  --project "$NAME" --host "$HOST" --port "$PORT" --route "$ROUTE" \
  --webroot "$WEBROOT" > "$WORK/https.conf"
```

这个配置保留 80 的挑战路径，其余 HTTP 重定向到 HTTPS；443 转发本项目路径。现有 HTTPS 虚拟主机则只在对应的 443 `server {}` 内加入 `location` 模式生成的片段，保留原有证书、其它项目和 TLS 策略。脚手架也可使用其 `nginx.location.conf`；若发布目录不适合被 Nginx 直接读取，安装生成的独立片段。不能把 `location` 片段直接放进 `http` 级 `conf.d/*.conf`。修改后再次 `nginx -t` 并平滑重载。

确认宿主已有可用的 Certbot timer/cron，或为容器版配置 systemd timer（例如每日两次），调用同一个固定版本、同样的持久目录和 `certbot renew --cert-name "$HOST"`。续期后由宿主执行 `nginx -t && systemctl reload nginx`；宿主版可在 `/etc/letsencrypt/renewal-hooks/deploy/` 安装可执行钩子，容器版可用 systemd 服务的 `ExecStartPost` 完成，不挂载 Docker socket。避免重复定时任务，实际运行一次任务并检查下一次调度；用 `renew --dry-run` 验证续期路径。面向公网登录的站点不能以自签名证书、关闭 TLS 验证或明文 HTTP 代替可信 HTTPS。

## 4. 验收后交付网址

1. 用匹配目标域名/IP 的 HTTPS 请求从目标机验证证书链和代理响应（DNS 未生效时可用 `curl --connect-to "$HOST:443:127.0.0.1:443"` 测本机链路）。请求普通 HTTP，验证跳转到相同路径的 HTTPS，不用 `curl -k`。
2. 从公网客户端验证 HTTPS：确认 443 可从外部连接，页面和静态资源返回正确内容；有前端时检查直达路由，并用已授权的测试方式验证主要 API。证书签发只能证明 ACME 验证所用的 80 路径可达，不证明 443 已放行；目标机请求自己的公网地址也不算独立公网验收。脚手架用 `https://$HOST/$NAME/api/v1/health`，检查 HTTP 200、`code=0`、项目名、PostgreSQL 和 Redis；现有应用以其真实依赖和响应为准。
3. 把最终可点击的 `https://...` 放在回复第一行：有网站就给已通过的首页，只有 API 就给 HTTPS 健康接口并说明没有前端。公网链路受阻时按范围报告：本机上游失败先修应用；上游正常、Nginx 返回 502 查反代连通性；HTTPS 页面或 API 错位查路径和资源基路径；仅公网超时查目标端口、DNS、云防火墙或入口限制。保留已健康的应用，不猜测网址或声称上线。
