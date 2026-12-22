# Mihomo 仅 Google 代理参考手册与排障指南

本文档为 [SKILL.md](SKILL.md) 的配套参考，包含标准配置模板、DNS 与环境注入设计原因、日常运维与故障排查。

## 一、标准配置模板

`scripts/render_config.py render --template` 生成的标准结构如下（占位符仅用于手工编辑，切勿提交真实节点到 Git）：

```yaml
# Mihomo 仅 Google 相关服务走代理白名单模式（其余全部直连）

mixed-port: 7890
allow-lan: false
bind-address: "127.0.0.1"
mode: rule
log-level: info
ipv6: false

dns:
  enable: true
  listen: 127.0.0.1:1053
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - "+.lan"
    - "+.local"
    - "+.aliyuncs.com"
  proxy-server-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  nameserver:
    - 223.5.5.5
    - 119.29.29.29
  nameserver-policy:
    "geosite:google":
      - https://1.1.1.1/dns-query#PROXY
    "+.googleapis.com":
      - https://1.1.1.1/dns-query#PROXY
    "+.google.com":
      - https://1.1.1.1/dns-query#PROXY
    "+.goog":
      - https://1.1.1.1/dns-query#PROXY

proxies:
  - name: "US-Hysteria2"
    type: hysteria2
    server: <节点服务器IP或域名>
    port: 8443
    password: <HY2密码>
    sni: <SNI域名，例如 hy2.local>
    skip-cert-verify: true
    up: "200 Mbps"
    down: "200 Mbps"

  - name: "US-VLESS-Reality"
    type: vless
    server: <节点服务器IP或域名>
    port: 443
    uuid: <VLESS_UUID>
    network: tcp
    tls: true
    udp: true
    flow: xtls-rprx-vision
    servername: www.microsoft.com
    client-fingerprint: chrome
    reality-opts:
      public-key: <REALITY_PUBLIC_KEY>
      short-id: <REALITY_SHORT_ID>

proxy-groups:
  - name: "Auto"
    type: url-test
    proxies:
      - US-Hysteria2
      - US-VLESS-Reality
    url: http://www.gstatic.com/generate_204
    interval: 180
    tolerance: 50

  - name: "PROXY"
    type: select
    proxies:
      - Auto
      - US-Hysteria2
      - US-VLESS-Reality
      - DIRECT

rules:
  # 仅 Google / Antigravity / Gemini 相关服务走代理
  - GEOSITE,google,PROXY
  - DOMAIN-SUFFIX,google.com,PROXY
  - DOMAIN-SUFFIX,googleapis.com,PROXY
  - DOMAIN-SUFFIX,gstatic.com,PROXY
  - DOMAIN-SUFFIX,googleusercontent.com,PROXY
  - DOMAIN-SUFFIX,gvt1.com,PROXY
  - DOMAIN-SUFFIX,gvt2.com,PROXY
  - DOMAIN-SUFFIX,withgoogle.com,PROXY
  - DOMAIN-SUFFIX,deepmind.com,PROXY
  - DOMAIN-SUFFIX,deepmind.google,PROXY
  - DOMAIN-SUFFIX,ai.google.dev,PROXY
  - DOMAIN-SUFFIX,antigravity.google,PROXY
  - DOMAIN-SUFFIX,pki.goog,PROXY
  - DOMAIN-SUFFIX,goog,PROXY
  # 其余所有流量全部直连（绝不经过代理节点）
  - MATCH,DIRECT
```

### 单节点与 `--nodes-json` 说明

- 当仅配置 1 个节点时，`render_config.py` 会自动省略 `Auto` 测速组，只在 `PROXY` 组中保留该节点与 `DIRECT`。
- 使用 `--nodes-json` 传参时，文件为 JSON 数组，每个元素为一个 Mihomo `proxies` 节点对象（须包含 `name` 与 `type`），例如：

  ```json
  [
    {
      "name": "US-Hysteria2",
      "type": "hysteria2",
      "server": "203.0.113.10",
      "port": 8443,
      "password": "replace-me",
      "sni": "hy2.local",
      "skip-cert-verify": true,
      "up": "200 Mbps",
      "down": "200 Mbps"
    }
  ]
  ```

  渲染完成后务必立即删除临时 JSON 文件。

## 二、关键设计原因

1. **避免国内直连国外 DoH 触发 5 秒超时**：`proxy-server-nameserver`、`default-nameserver`、`nameserver` 均使用国内 DNS（`223.5.5.5`、`119.29.29.29`），仅在 `nameserver-policy` 中让 Google 相关域名通过 `#PROXY` 走 `https://1.1.1.1/dns-query`。
2. **仅影响 SSH 会话，不影响业务服务与容器**：PAM 在 SSH 登录时读取 `/etc/environment`，让 Antigravity / Cursor Remote-SSH 的非交互式远端进程自动继承代理变量；而宿主机上的 `systemd` 业务服务与 Docker 容器不会读取 `/etc/environment`。
3. **不在 `/etc/environment` 写入 `ALL_PROXY=socks5://...`**：部分 Python / `pip` / 旧 CLI 在未安装 `pysocks` 时解析 `socks5://` 会报错；将 `HTTP_PROXY` 与 `HTTPS_PROXY` 指向 Mihomo 的 `mixed-port`（`http://127.0.0.1:7890`）兼容性最好。
4. **白名单原则降低云安全告警**：`MATCH,DIRECT` 兜底减少非必要外联流量，降低国内云服务器安全中心（如阿里云安骑士）的告警概率；生产环境应优先使用自建或公司可控节点。

## 三、日常运维命令

```bash
systemctl status mihomo      # 查看服务运行状态
systemctl restart mihomo     # 修改配置后重启生效
journalctl -u mihomo -f      # 实时查看分流与连接日志
proxy_off                    # 当前终端临时关闭代理（如 mihomo 停机排查时）
proxy_on                     # 当前终端重新开启代理
proxy_status                 # 查看服务及当前终端代理状态
```

## 四、常见故障排查

| 现象 | 常见原因 | 处理方式 |
| --- | --- | --- |
| SSH 终端访问网络提示 `Connection refused` | `mihomo` 服务停止，但 `/etc/environment` 仍指向 `127.0.0.1:7890` | 先执行 `proxy_off` 恢复当前终端直连，再用 `journalctl -u mihomo -n 50 --no-pager` 查失败原因 |
| 部署代理后 Antigravity 重连仍无法登录 | 远端 `language_server`（`--persistent_mode`）复用部署前的无代理旧进程 | 执行 `mihomo_ops.sh restart-antigravity` 清理旧进程和 `ls_*.json*`，回到本地重新连接并 Sign in |
| `install-binary` 提示无法获取官方 SHA256 | 服务器出口触发 GitHub API 匿名限流 | 确认网络后稍候重试、配置 `GITHUB_TOKEN` 环境变量，或在用户明确确认风险后传 `--allow-unverified` |
| `myip.ipip.net` 返回代理节点 IP 而非本机 IP | 规则顺序错误（存在早于 `MATCH,DIRECT` 的宽泛代理规则） | 运行 `render_config.py audit --config /etc/mihomo/config.yaml` 排查规则顺序并修正 |
| `ss -tulnp \| grep mihomo` 出现 `0.0.0.0` 或 `*` | 配置中 `allow-lan` 未关闭或开启了 `external-controller` | 立即停止服务，用 `render_config.py` 重新渲染并过 `audit` 后再启动 |
