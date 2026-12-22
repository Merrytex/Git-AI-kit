---
name: mihomo-google-proxy
description: 手动调用 /mihomo-google-proxy 时，在 Ubuntu/Debian (x86_64) Linux 服务器部署或维护仅代理 Google / Antigravity / Gemini 的本地 Mihomo (Clash Meta) 服务，完成回环监听加固、SSH 代理环境注入、分流验收、域名放行或完整卸载回滚。
disable-model-invocation: true
---

# Linux 服务器 Mihomo 仅 Google 代理部署与维护

面向通过 Cursor / Antigravity Remote-SSH 连接 Ubuntu / Debian（`x86_64`）服务器的同事。所有操作由 Agent 按步执行并用简体中文汇报结果；核心原则为**仅 Google / Antigravity / Gemini 相关流量走代理，其余一律 `MATCH,DIRECT` 直连，且仅监听 `127.0.0.1`**。

## 调用模式

- `/mihomo-google-proxy`：先执行只读预检，报告系统、端口与现有服务状态，再向用户确认操作模式与节点来源。
- `/mihomo-google-proxy 使用 /tmp/clash.yml 部署`：从服务器已有 Clash/Mihomo 配置导入节点（可附加“只选节点 X、Y”或“额外放行 github.com”），完成部署与 4 项验收。
- `/mihomo-google-proxy 仅生成配置模板`：生成含占位符的 `/etc/mihomo/config.yaml` 模板并做离线格式审计，不启动服务。
- `/mihomo-google-proxy 放行 github.com openai.com`：安全追加域名到 `MATCH,DIRECT` 之前，校验并重启 `mihomo`。
- `/mihomo-google-proxy 验收` / `检查代理状态`：只读执行安全审计与 4 项网络分流验证。
- `/mihomo-google-proxy 卸载` / `回滚`：获用户确认后彻底卸载服务、配置、快捷命令与 `/etc/environment` 代理变量。

## 脚本定位

开始前定位本 `SKILL.md` 所在目录为 `SKILL_DIR`，确认可执行端能读取 [配置渲染与审计脚本](scripts/render_config.py) 和 [运维与验证脚本](scripts/mihomo_ops.sh)。如插件仅在桌面端而目标在远端 Linux，先将整个 `skills/mihomo-google-proxy/` 同步到远端临时目录再执行，不要把本机路径直接传给远端 shell。详细原理、手工模板与排障见 [参考手册与排障指南](reference.md)。

## 安全红线

- **绝不泄露凭据**：禁止在聊天回复、命令摘要、错误说明或 Git 仓库中输出代理节点密码、UUID、`public-key`、`short-id` 或完整 `config.yaml`。
- **绝不开放公网监听**：必须保持 `allow-lan: false`、`bind-address: "127.0.0.1"`、`dns.listen: 127.0.0.1:<port>`，且不配置 `external-controller`。
- **绝不写入 `ALL_PROXY`**：`/etc/environment` 只注入 `http_proxy` / `https_proxy` / `HTTP_PROXY` / `HTTPS_PROXY` / `no_proxy` / `NO_PROXY`，避免 `pip`/Python 在无 `pysocks` 时报错。
- **妥善清理临时文件**：使用完用户临时上传的明文 `clash.yml` 或临时 JSON 文件后，清理临时文件并确保 `/etc/mihomo/config.yaml` 权限严格为 `0600`。

## 执行顺序

### 1. 只读预检（所有模式第一步）

在目标 Linux 服务器运行：

```bash
bash "$SKILL_DIR/scripts/mihomo_ops.sh" preflight
```

确认目标为 Ubuntu / Debian（`x86_64`）且具备 `root`（或 `sudo`）权限，记录 `avx2` 支持、端口 `7890`/`1053` 占用情况、是否已有 `mihomo` 服务以及是否存在运行中的 Antigravity 常驻进程。不要把本机桌面环境或归属不明的生产服务误当目标机。

只问仍阻塞执行的决策：操作模式、节点来源（已有 `clash.yml` 路径 / 节点参数 / 仅生成模板）、是否筛选特定节点、是否需要额外放行域名。

### 2. 全量部署流程

1. **安装 Mihomo 内核（强制 SHA256 校验）与 Geo 数据**：

   ```bash
   bash "$SKILL_DIR/scripts/mihomo_ops.sh" install-binary
   bash "$SKILL_DIR/scripts/mihomo_ops.sh" install-geodata
   ```

   若 GitHub API 限流导致无法获取官方 SHA256，`install-binary` 会默认中止以防镜像被投毒；此时向用户说明原因，仅在用户明确允许时才传 `--allow-unverified` 或改用直连官方源重试。

2. **生成并审计 `/etc/mihomo/config.yaml`**：
   - 从服务器已有 Clash YAML 导入（推荐）：

     ```bash
     python3 -B "$SKILL_DIR/scripts/render_config.py" render \
       --from-clash /tmp/clash.yml \
       --output /etc/mihomo/config.yaml
     ```

     如需只挑选部分节点，可重复传 `--select-proxy "<节点名>"`；如需同时放行其他域名，可重复传 `--extra-domain "<域名>"`。
   - 若用户提供结构化节点参数，先写入权限 `0600` 的临时 JSON 文件（见 `reference.md`），用 `--nodes-json <tmp.json>` 渲染后**立即 `rm -f` 删除临时 JSON**。
   - 仅生成模板模式使用 `--template`，生成后到此结束并提示用户自行填入节点凭据。
   - **必须先审计并做内核校验**：

     ```bash
     python3 -B "$SKILL_DIR/scripts/render_config.py" audit \
       --config /etc/mihomo/config.yaml --check-perms
     /usr/local/bin/mihomo -t -d /etc/mihomo
     ```

3. **配置 `systemd` 服务并注入 SSH 代理环境**：

   ```bash
   bash "$SKILL_DIR/scripts/mihomo_ops.sh" install-service
   bash "$SKILL_DIR/scripts/mihomo_ops.sh" setup-env
   ```

4. **按需重启旧 Antigravity 常驻进程**：
   若预检发现已有 `language_server` 或 `agy-keeper` 在运行，且当前操作不会导致任务无法汇报（注意：如果当前正是通过该服务器上的 Antigravity 会话执行，先告知用户重启后需重新连接 Remote-SSH 并 Sign in，再按需执行或提供可复制命令）：

   ```bash
   bash "$SKILL_DIR/scripts/mihomo_ops.sh" restart-antigravity
   ```

5. **执行 4 项验收清单**：

   ```bash
   bash "$SKILL_DIR/scripts/mihomo_ops.sh" verify
   ```

   全部通过后再提醒（或经用户确认后执行）删除临时上传的明文 `clash.yml`。

### 3. 放行额外域名

仅在用户要求放行特定域名（如 `github.com`、`openai.com`）时执行：

```bash
python3 -B "$SKILL_DIR/scripts/render_config.py" add-domain \
  --config /etc/mihomo/config.yaml github.com githubusercontent.com
python3 -B "$SKILL_DIR/scripts/render_config.py" audit \
  --config /etc/mihomo/config.yaml --check-perms
/usr/local/bin/mihomo -t -d /etc/mihomo && systemctl restart mihomo
```

重启后验证新增域名走代理且 `myip.ipip.net` 仍保持直连。

### 4. 验收与排查

运行 `render_config.py audit --config /etc/mihomo/config.yaml --check-perms` 与 `mihomo_ops.sh verify`。如 `mihomo` 异常退出导致终端 `Connection refused`，提示先执行 `proxy_off` 恢复直连，再用 `journalctl -u mihomo -n 50 --no-pager` 排查（不要在回复中贴敏感配置）。

### 5. 卸载与回滚

卸载会移除代理服务、配置与 `/etc/environment` 代理变量，必须先向用户确认，再执行：

```bash
bash "$SKILL_DIR/scripts/mihomo_ops.sh" uninstall
```

完成后复核 `ss -tulnp | grep mihomo` 无监听且 `/etc/environment` 已无残留代理行。

## 交付标准

每次执行结束后，用简体中文简明汇报：
1. **服务与监听**：Mihomo 版本、`systemd` 运行状态、`ss` 监听复核结论（确认仅 `127.0.0.1`）及配置文件审计与 `0600` 权限状态。
2. **分流验收**：4 个 Google / Antigravity 接口的 HTTP 状态码与耗时（预期 `www.google.com` 为 `200`，其余 `googleapis.com` 空 GET 为 `404`，耗时通常 `< 1s`），以及 `myip.ipip.net` 返回服务器本机公网 IP、`journalctl` 命中 `GeoSite(google)` 与 `Match -> DIRECT` 的确认结果。
3. **后续动作与安全提醒**：Antigravity 重连指引（如适用）、临时 `clash.yml` 清理状态、终端快捷命令（`proxy_on` / `proxy_off` / `proxy_status`）。严禁贴出节点凭据或完整配置文件。
