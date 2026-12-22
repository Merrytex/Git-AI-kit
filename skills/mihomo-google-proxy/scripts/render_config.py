#!/usr/bin/env python3
"""Render, update, and audit Mihomo Google-only proxy configs using Python stdlib only."""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


DEFAULT_MIXED_PORT = 7890
DEFAULT_DNS_PORT = 1053

DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
SAFE_YAML_SCALAR_RE = re.compile(r"^[A-Za-z0-9._-]+$")
PLACEHOLDER_RE = re.compile(r"<[^>\s][^>]*>")

BUILTIN_GOOGLE_RULES = (
    "GEOSITE,google,PROXY",
    "DOMAIN-SUFFIX,google.com,PROXY",
    "DOMAIN-SUFFIX,googleapis.com,PROXY",
    "DOMAIN-SUFFIX,gstatic.com,PROXY",
    "DOMAIN-SUFFIX,googleusercontent.com,PROXY",
    "DOMAIN-SUFFIX,gvt1.com,PROXY",
    "DOMAIN-SUFFIX,gvt2.com,PROXY",
    "DOMAIN-SUFFIX,withgoogle.com,PROXY",
    "DOMAIN-SUFFIX,deepmind.com,PROXY",
    "DOMAIN-SUFFIX,deepmind.google,PROXY",
    "DOMAIN-SUFFIX,ai.google.dev,PROXY",
    "DOMAIN-SUFFIX,antigravity.google,PROXY",
    "DOMAIN-SUFFIX,pki.goog,PROXY",
    "DOMAIN-SUFFIX,goog,PROXY",
)

REQUIRED_AUDIT_RULES = (
    "GEOSITE,google,PROXY",
    "DOMAIN-SUFFIX,google.com,PROXY",
    "DOMAIN-SUFFIX,googleapis.com,PROXY",
    "DOMAIN-SUFFIX,antigravity.google,PROXY",
)

TEMPLATE_PROXIES_BLOCK = """\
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
      short-id: <REALITY_SHORT_ID>"""

TEMPLATE_PROXY_NAMES = ("US-Hysteria2", "US-VLESS-Reality")


def local_port(value):
    try:
        port = int(value)
    except ValueError:
        port = 0
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("本地端口须为 1024–65535")
    return port


def valid_domain(value):
    candidate = value.strip().lower()
    if not candidate or len(candidate) > 253 or not DOMAIN_RE.fullmatch(candidate):
        raise argparse.ArgumentTypeError(
            "域名格式无效：{}（须为不含协议、端口、通配符的合法域名，如 github.com）".format(value)
        )
    return candidate


def yaml_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if value is None:
        return "null"
    text = str(value)
    lower = text.lower()
    if (
        text
        and SAFE_YAML_SCALAR_RE.fullmatch(text)
        and lower not in ("true", "false", "null", "yes", "no", "on", "off")
        and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text)
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def unquote_yaml_value(raw):
    text = raw.strip()
    if not text:
        return ""
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text[1:-1]
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    # Strip trailing inline comment for unquoted values
    comment_match = re.search(r"\s+#.*$", text)
    if comment_match:
        text = text[: comment_match.start()].strip()
    return text


def extract_proxy_name(item_lines):
    first = item_lines[0].lstrip()
    if first.startswith("-"):
        rest = first[1:].strip()
        if rest.startswith("{"):
            # Flow-style Clash proxy line: - {name: "...", type: ...}
            joined = " ".join(line.strip() for line in item_lines)
            match = re.search(
                r"(?:\{|,)\s*name\s*:\s*(\"[^\"]*\"|'[^']*'|[^,}\n]+)",
                joined,
            )
            if match:
                return unquote_yaml_value(match.group(1))
            return ""
    for line in item_lines:
        stripped = line.lstrip()
        if stripped.startswith("-"):
            stripped = stripped[1:].lstrip()
        match = re.match(r"^name\s*:\s*(.+)$", stripped)
        if match:
            return unquote_yaml_value(match.group(1))
    return ""


def normalize_proxy_item(item_lines, base_indent):
    normalized = []
    for raw in item_lines:
        if not raw.strip():
            continue
        if len(raw) >= base_indent and raw[:base_indent].isspace():
            trimmed = raw[base_indent:]
        else:
            trimmed = raw.lstrip()
        normalized.append("  " + trimmed.rstrip())
    return "\n".join(normalized)


def parse_clash_proxies(text):
    lines = text.splitlines()
    start_idx = None
    for idx, line in enumerate(lines):
        if re.match(r"^proxies\s*:\s*(?:#.*)?$", line):
            start_idx = idx + 1
            break
    if start_idx is None:
        raise ValueError("源 Clash 文件中未找到顶层 proxies: 配置段")

    section_lines = []
    for line in lines[start_idx:]:
        if line and not line[0].isspace() and not line.startswith("#") and not line.startswith("-"):
            break
        section_lines.append(line)

    items = []
    current = []
    item_indent = None

    for line in section_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        is_dash = line[indent:].startswith("- ") or line[indent:] == "-"
        if item_indent is None:
            if not is_dash:
                raise ValueError("proxies: 配置段格式不受支持（预期以 '-' 列表项开头）")
            item_indent = indent
        if is_dash and indent == item_indent:
            if current:
                items.append(current)
            current = [line]
        else:
            if not current:
                raise ValueError("proxies: 列表项缩进异常")
            current.append(line)

    if current:
        items.append(current)

    if not items:
        raise ValueError("proxies: 配置段中未解析到任何代理节点")

    parsed = []
    seen = set()
    for item_lines in items:
        name = extract_proxy_name(item_lines)
        if not name:
            raise ValueError("存在缺少 name 字段的代理节点，无法导入")
        if name in seen:
            raise ValueError("存在重复代理节点名称：{}".format(name))
        seen.add(name)
        parsed.append((name, normalize_proxy_item(item_lines, item_indent)))
    return parsed


def format_yaml_dict(mapping, indent):
    lines = []
    pad = " " * indent
    for key, val in mapping.items():
        if isinstance(val, dict):
            lines.append("{}{}:".format(pad, key))
            lines.extend(format_yaml_dict(val, indent + 2))
        elif isinstance(val, list):
            lines.append("{}{}:".format(pad, key))
            for elem in val:
                if isinstance(elem, dict):
                    sub = format_yaml_dict(elem, indent + 4)
                    if sub:
                        lines.append("{}  - {}".format(pad, sub[0].lstrip()))
                        lines.extend(sub[1:])
                else:
                    lines.append("{}  - {}".format(pad, yaml_scalar(elem)))
        else:
            lines.append("{}{}: {}".format(pad, key, yaml_scalar(val)))
    return lines


def parse_nodes_json(text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("节点 JSON 解析失败：{}".format(exc))
    if not isinstance(data, list) or not data:
        raise ValueError("节点 JSON 必须是非空数组")
    parsed = []
    seen = set()
    for idx, node in enumerate(data):
        if not isinstance(node, dict):
            raise ValueError("第 {} 个节点不是 JSON 对象".format(idx + 1))
        name = str(node.get("name", "")).strip()
        node_type = str(node.get("type", "")).strip()
        if not name or not node_type:
            raise ValueError("第 {} 个节点缺少必填字段 name 或 type".format(idx + 1))
        if name in seen:
            raise ValueError("存在重复代理节点名称：{}".format(name))
        seen.add(name)
        # Keep name and type first for readability
        ordered = {"name": name, "type": node_type}
        for key, val in node.items():
            if key not in ("name", "type"):
                ordered[key] = val
        dict_lines = format_yaml_dict(ordered, 4)
        block_lines = ["  - " + dict_lines[0].lstrip()] + dict_lines[1:]
        parsed.append((name, "\n".join(block_lines)))
    return parsed


def render_proxy_groups(names):
    quoted_names = [yaml_scalar(n) for n in names]
    if len(names) == 1:
        return """\
proxy-groups:
  - name: "PROXY"
    type: select
    proxies:
      - {single}
      - DIRECT""".format(single=quoted_names[0])

    auto_entries = "\n".join("      - {}".format(n) for n in quoted_names)
    proxy_entries = "\n".join(
        ["      - Auto"] + ["      - {}".format(n) for n in quoted_names] + ["      - DIRECT"]
    )
    return """\
proxy-groups:
  - name: "Auto"
    type: url-test
    proxies:
{auto_entries}
    url: http://www.gstatic.com/generate_204
    interval: 180
    tolerance: 50

  - name: "PROXY"
    type: select
    proxies:
{proxy_entries}""".format(auto_entries=auto_entries, proxy_entries=proxy_entries)


def build_config(mixed_port, dns_port, proxy_names, proxies_block, extra_domains):
    dedup_extra = []
    seen_domains = {
        rule.split(",")[1].lower()
        for rule in BUILTIN_GOOGLE_RULES
        if rule.startswith("DOMAIN-SUFFIX,")
    }
    for domain in extra_domains:
        if domain not in seen_domains:
            seen_domains.add(domain)
            dedup_extra.append(domain)

    rule_lines = ["  # 仅 Google / Antigravity / Gemini 相关服务走代理"]
    rule_lines.extend("  - {}".format(r) for r in BUILTIN_GOOGLE_RULES)
    if dedup_extra:
        rule_lines.append("  # 按需追加放行域名")
        rule_lines.extend("  - DOMAIN-SUFFIX,{},PROXY".format(d) for d in dedup_extra)
    rule_lines.append("  # 其余所有流量全部直连（绝不经过代理节点）")
    rule_lines.append("  - MATCH,DIRECT")

    return """\
# Mihomo 仅 Google 相关服务走代理白名单模式（其余全部直连）

mixed-port: {mixed_port}
allow-lan: false
bind-address: "127.0.0.1"
mode: rule
log-level: info
ipv6: false

dns:
  enable: true
  listen: 127.0.0.1:{dns_port}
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
{proxies_block}

{proxy_groups}

rules:
{rules_block}
""".format(
        mixed_port=mixed_port,
        dns_port=dns_port,
        proxies_block=proxies_block,
        proxy_groups=render_proxy_groups(proxy_names),
        rules_block="\n".join(rule_lines),
    )


def write_secret_file(target_path, content):
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".mihomo-cfg-", dir=str(target.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, str(target))
        os.chmod(str(target), 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def cmd_render(args):
    if args.mixed_port == args.dns_port:
        raise ValueError("--mixed-port 与 --dns-port 不能使用相同端口")

    if args.template:
        if args.select_proxy:
            raise ValueError("--template 模式不支持 --select-proxy")
        proxy_names = list(TEMPLATE_PROXY_NAMES)
        proxies_block = TEMPLATE_PROXIES_BLOCK
    else:
        if args.from_clash:
            source_path = Path(args.from_clash)
            if not source_path.is_file():
                raise ValueError("找不到源 Clash 配置文件：{}".format(source_path))
            parsed = parse_clash_proxies(source_path.read_text(encoding="utf-8"))
        else:
            source_path = Path(args.nodes_json)
            if not source_path.is_file():
                raise ValueError("找不到节点 JSON 文件：{}".format(source_path))
            parsed = parse_nodes_json(source_path.read_text(encoding="utf-8"))

        if args.select_proxy:
            by_name = dict(parsed)
            missing = [name for name in args.select_proxy if name not in by_name]
            if missing:
                available = ", ".join(name for name, _ in parsed)
                raise ValueError(
                    "未找到指定节点：{}（可用节点：{}）".format(", ".join(missing), available)
                )
            selected = []
            seen_sel = set()
            for name in args.select_proxy:
                if name not in seen_sel:
                    seen_sel.add(name)
                    selected.append((name, by_name[name]))
            parsed = selected

        proxy_names = [name for name, _ in parsed]
        proxies_block = "\n\n".join(block for _, block in parsed)

    content = build_config(
        mixed_port=args.mixed_port,
        dns_port=args.dns_port,
        proxy_names=proxy_names,
        proxies_block=proxies_block,
        extra_domains=args.extra_domain or [],
    )

    if args.output:
        write_secret_file(args.output, content)
        print(
            "已写入 {}（权限 0600，节点数 {}：{}，代理端口 127.0.0.1:{}，DNS 端口 127.0.0.1:{}，额外放行域名 {} 个）".format(
                args.output,
                len(proxy_names),
                ", ".join(proxy_names),
                args.mixed_port,
                args.dns_port,
                len(set(args.extra_domain or [])),
            )
        )
    else:
        sys.stdout.write(content)
    return 0


def cmd_add_domain(args):
    config_path = Path(args.config)
    if not config_path.is_file():
        raise ValueError("找不到配置文件：{}".format(config_path))

    lines = config_path.read_text(encoding="utf-8").splitlines()
    rules_start = None
    rules_end = len(lines)
    for idx, line in enumerate(lines):
        if re.match(r"^rules\s*:\s*(?:#.*)?$", line):
            rules_start = idx + 1
            continue
        if rules_start is not None and line and not line[0].isspace() and not line.startswith("#"):
            rules_end = idx
            break

    if rules_start is None:
        raise ValueError("配置文件中缺少 rules: 段")

    match_idx = None
    existing_domains = set()
    for idx in range(rules_start, rules_end):
        stripped = lines[idx].strip()
        if not stripped or stripped.startswith("#"):
            continue
        rule_match = re.match(r"^-\s*(.+?)\s*(?:#.*)?$", stripped)
        if not rule_match:
            continue
        rule_val = rule_match.group(1).strip()
        if rule_val.upper() == "MATCH,DIRECT":
            match_idx = idx
        elif rule_val.upper().startswith("DOMAIN-SUFFIX,"):
            parts = [p.strip() for p in rule_val.split(",")]
            if len(parts) >= 3 and parts[2].upper() == "PROXY":
                existing_domains.add(parts[1].lower())

    if match_idx is None:
        raise ValueError("rules: 段中未找到 MATCH,DIRECT 兜底规则，拒绝修改")

    to_add = []
    skipped = []
    for domain in args.domains:
        if domain in existing_domains or domain in to_add:
            skipped.append(domain)
        else:
            to_add.append(domain)

    if not to_add:
        print("所有指定域名均已在代理规则中（跳过：{}）".format(", ".join(skipped)))
        return 0

    insert_idx = match_idx
    if insert_idx > rules_start and lines[insert_idx - 1].strip().startswith("#"):
        insert_idx -= 1

    match_indent = len(lines[match_idx]) - len(lines[match_idx].lstrip(" "))
    prefix = " " * match_indent
    new_lines = [prefix + "- DOMAIN-SUFFIX,{},PROXY".format(d) for d in to_add]
    updated = lines[:insert_idx] + new_lines + lines[insert_idx:]
    write_secret_file(config_path, "\n".join(updated) + "\n")
    msg = "已追加放行域名至 MATCH,DIRECT 之前：{}".format(", ".join(to_add))
    if skipped:
        msg += "（已存在并跳过：{}）".format(", ".join(skipped))
    print(msg)
    return 0


def cmd_audit(args):
    config_path = Path(args.config)
    if not config_path.is_file():
        raise ValueError("找不到配置文件：{}".format(config_path))

    text = config_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    errors = []

    top_values = {}
    section = None
    dns_values = {}
    proxy_count = 0
    rules = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            key_match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
            if key_match:
                section = key_match.group(1)
                val = unquote_yaml_value(key_match.group(2))
                if val:
                    top_values[section] = val
            continue

        if section == "dns":
            dns_match = re.match(r"^\s{2}([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
            if dns_match:
                val = unquote_yaml_value(dns_match.group(2))
                if val:
                    dns_values[dns_match.group(1)] = val
        elif section == "proxies":
            if re.match(r"^\s*-\s+", line):
                proxy_count += 1
        elif section == "rules":
            rule_match = re.match(r"^\s*-\s*(.+?)\s*(?:#.*)?$", line)
            if rule_match:
                rules.append(rule_match.group(1).strip())

    # 1. Loopback & no open LAN / controller
    if top_values.get("allow-lan", "").lower() != "false":
        errors.append("allow-lan 必须为 false")
    if top_values.get("bind-address") != "127.0.0.1":
        errors.append('bind-address 必须为 "127.0.0.1"')
    for forbidden in ("external-controller", "external-controller-tls", "external-controller-unix"):
        if forbidden in top_values:
            errors.append("禁止开启无鉴权控制端口：{}".format(forbidden))

    # 2. Ports & DNS loopback
    mixed_port = top_values.get("mixed-port", "")
    if not mixed_port.isdigit() or not (1024 <= int(mixed_port) <= 65535):
        errors.append("mixed-port 必须为 1024–65535 范围内的整数")

    if dns_values.get("enable", "").lower() != "true":
        errors.append("dns.enable 必须为 true")
    dns_listen = dns_values.get("listen", "")
    dns_match = re.fullmatch(r"127\.0\.0\.1:(\d+)", dns_listen)
    if not dns_match or not (1024 <= int(dns_match.group(1)) <= 65535):
        errors.append("dns.listen 必须仅绑定 127.0.0.1:<1024-65535>")

    # 3. Proxies present
    if proxy_count < 1:
        errors.append("proxies 段中未找到任何代理节点")

    # 4. Rules order & whitelist invariant
    if not rules:
        errors.append("rules 段为空")
    else:
        normalized_rules = [r.strip() for r in rules]
        if normalized_rules[-1].upper() != "MATCH,DIRECT":
            errors.append("rules 最后一条必须为 MATCH,DIRECT")
        match_positions = [i for i, r in enumerate(normalized_rules) if r.upper() == "MATCH,DIRECT"]
        if len(match_positions) != 1:
            errors.append("rules 中必须且只能有一条 MATCH,DIRECT")
        for req in REQUIRED_AUDIT_RULES:
            if req not in normalized_rules:
                errors.append("rules 缺少必需的 Google 白名单规则：{}".format(req))
            elif match_positions and normalized_rules.index(req) > match_positions[0]:
                errors.append("规则 {} 位于 MATCH,DIRECT 之后，无法生效".format(req))

    # 5. Unresolved placeholders
    if not args.allow_placeholders:
        if PLACEHOLDER_RE.search(text):
            errors.append("配置中仍存在未替换的 <...> 占位符")

    # 6. File permissions
    if args.check_perms:
        mode = stat.S_IMODE(os.stat(str(config_path)).st_mode)
        if mode != 0o600:
            errors.append("配置文件权限为 {:04o}，必须收紧为 0600".format(mode))

    if errors:
        print("AUDIT FAILED ({} 项问题):".format(len(errors)), file=sys.stderr)
        for item in errors:
            print("  - {}".format(item), file=sys.stderr)
        return 1

    print(
        "AUDIT OK: 127.0.0.1:{} (DNS {}), 节点 {} 个, 规则 {} 条, 末条 MATCH,DIRECT{}".format(
            mixed_port,
            dns_listen,
            proxy_count,
            len(rules),
            ", 权限 0600" if args.check_perms else "",
        )
    )
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_render = sub.add_parser("render", help="生成仅 Google 走代理的 Mihomo config.yaml")
    src = p_render.add_mutually_exclusive_group(required=True)
    src.add_argument("--template", action="store_true", help="输出含占位符的标准模板")
    src.add_argument("--from-clash", help="从已有 Clash/Mihomo YAML 文件导入 proxies 段")
    src.add_argument("--nodes-json", help="从 JSON 数组文件导入代理节点")
    p_render.add_argument(
        "--select-proxy",
        action="append",
        help="仅导入指定名称的节点（可重复传入）",
    )
    p_render.add_argument(
        "--mixed-port",
        type=local_port,
        default=DEFAULT_MIXED_PORT,
        help="本地混合代理端口（默认 7890）",
    )
    p_render.add_argument(
        "--dns-port",
        type=local_port,
        default=DEFAULT_DNS_PORT,
        help="本地 DNS 端口（默认 1053）",
    )
    p_render.add_argument(
        "--extra-domain",
        action="append",
        type=valid_domain,
        help="在 MATCH,DIRECT 之前额外放行的域名（可重复传入）",
    )
    p_render.add_argument(
        "--output",
        help="输出路径（以 0600 权限原子写入，不向 stdout 输出凭据）",
    )
    p_render.set_defaults(func=cmd_render)

    p_add = sub.add_parser("add-domain", help="在 MATCH,DIRECT 之前幂等追加放行域名")
    p_add.add_argument("--config", default="/etc/mihomo/config.yaml", help="配置文件路径")
    p_add.add_argument("domains", nargs="+", type=valid_domain, help="要放行的域名列表")
    p_add.set_defaults(func=cmd_add_domain)

    p_audit = sub.add_parser("audit", help="离线检查配置是否符合回环监听与白名单安全基线")
    p_audit.add_argument("--config", default="/etc/mihomo/config.yaml", help="配置文件路径")
    p_audit.add_argument("--check-perms", action="store_true", help="同时校验文件权限严格为 0600")
    p_audit.add_argument("--allow-placeholders", action="store_true", help="允许保留 <...> 占位符（用于模板检查）")
    p_audit.set_defaults(func=cmd_audit)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValueError as exc:
        print("ERROR: {}".format(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
