#!/usr/bin/env bash
set -euo pipefail

MIHOMO_PORT="${MIHOMO_PORT:-7890}"
MIHOMO_DNS_PORT="${MIHOMO_DNS_PORT:-1053}"
MIHOMO_DIR="${MIHOMO_DIR:-/etc/mihomo}"
MIHOMO_BIN="${MIHOMO_BIN:-/usr/local/bin/mihomo}"
SERVICE_FILE="${SERVICE_FILE:-/etc/systemd/system/mihomo.service}"
ENV_FILE="${ENV_FILE:-/etc/environment}"
PROFILE_SCRIPT="${PROFILE_SCRIPT:-/etc/profile.d/proxy.sh}"
BASHRC_FILE="${BASHRC_FILE:-/root/.bashrc}"
ANTIGRAVITY_HOME="${ANTIGRAVITY_HOME:-/root}"
NO_PROXY_VALUE="${NO_PROXY_VALUE:-localhost,127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,.aliyuncs.com}"

usage() {
  cat <<'EOF'
Usage: mihomo_ops.sh <subcommand> [options]

Subcommands:
  preflight                          Read-only check of OS, arch, ports, service, and Antigravity state
  install-binary [--allow-unverified] Download and install latest Mihomo with SHA256 verification
  install-geodata                    Download geoip/geosite/country/metadb files to /etc/mihomo
  install-service                    Validate config and enable systemd mihomo.service
  setup-env                          Configure /etc/environment and /etc/profile.d/proxy.sh helpers
  restart-antigravity                Terminate stale Antigravity language_server / agy-keeper daemons
  verify                             Verify loopback-only listen, Google proxy, direct IP, and match logs
  uninstall                          Stop service and cleanly remove Mihomo, configs, and proxy env vars
EOF
}

validate_port() {
  local port="$1"
  if ! [[ "$port" =~ ^[0-9]+$ ]] || [ "$port" -lt 1024 ] || [ "$port" -gt 65535 ]; then
    echo "ERROR: Invalid port: $port (expected 1024-65535)" >&2
    exit 2
  fi
}

remove_matching_lines() {
  local file="$1"
  local pattern="$2"
  [ -f "$file" ] || return 0
  local tmp
  tmp=$(mktemp)
  awk -v pat="$pattern" '$0 !~ pat' "$file" > "$tmp"
  cat "$tmp" > "$file"
  rm -f "$tmp"
}

cmd_preflight() {
  validate_port "$MIHOMO_PORT"
  validate_port "$MIHOMO_DNS_PORT"

  echo "=== System ==="
  if [ -f /etc/os-release ]; then
    grep -E '^(ID|VERSION_ID|PRETTY_NAME)=' /etc/os-release || true
  else
    uname -s
  fi
  echo "Arch: $(uname -m)"
  if [ -r /proc/cpuinfo ] && grep -q avx2 /proc/cpuinfo; then
    echo "CPU AVX2: yes (linux-amd64)"
  else
    echo "CPU AVX2: no (linux-amd64-compatible)"
  fi
  echo "User: $(id -un) (uid=$(id -u))"

  echo "=== Ports (${MIHOMO_PORT}, ${MIHOMO_DNS_PORT}) ==="
  if command -v ss >/dev/null 2>&1; then
    ss -tulnp | grep -E ":(${MIHOMO_PORT}|${MIHOMO_DNS_PORT})\b" || echo "Ports ${MIHOMO_PORT}/${MIHOMO_DNS_PORT} are free"
  else
    echo "ss not found; skip port check"
  fi

  echo "=== Existing Mihomo ==="
  if [ -x "$MIHOMO_BIN" ]; then
    "$MIHOMO_BIN" -v || true
  else
    echo "Binary: not installed (${MIHOMO_BIN})"
  fi
  if command -v systemctl >/dev/null 2>&1; then
    echo "Service: $(systemctl is-active mihomo 2>/dev/null || echo inactive)"
  fi
  if [ -f "${MIHOMO_DIR}/config.yaml" ]; then
    ls -l "${MIHOMO_DIR}/config.yaml"
  else
    echo "Config: absent (${MIHOMO_DIR}/config.yaml)"
  fi

  echo "=== Environment & Antigravity ==="
  if [ -f "$ENV_FILE" ] && grep -q '^HTTP_PROXY=' "$ENV_FILE"; then
    echo "${ENV_FILE}: HTTP_PROXY already present"
  else
    echo "${ENV_FILE}: no HTTP_PROXY entry"
  fi
  echo "Profile helper: $([ -f "$PROFILE_SCRIPT" ] && echo present || echo absent)"
  if command -v pgrep >/dev/null 2>&1; then
    if pgrep -af 'antigravity-hub-server.*language_server|agy-keeper' >/dev/null 2>&1; then
      echo "Antigravity daemon: running (restart-antigravity recommended after deploy)"
    else
      echo "Antigravity daemon: not detected"
    fi
  fi
}

cmd_install_binary() {
  local allow_unverified=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --allow-unverified)
        allow_unverified=1
        ;;
      *)
        echo "ERROR: Unknown option for install-binary: $1" >&2
        exit 2
        ;;
    esac
    shift
  done

  local tag arch_suffix file tmpdir expected_sha actual_sha downloaded url
  tag=$(curl -fsSI --connect-timeout 10 https://github.com/MetaCubeX/mihomo/releases/latest \
    | grep -i '^location:' | awk -F'/tag/' '{print $2}' | tr -d '\r\n')
  if [ -z "$tag" ]; then
    echo "ERROR: Failed to resolve latest mihomo release tag from GitHub" >&2
    exit 1
  fi
  echo "Latest mihomo tag: ${tag}"

  if [ -r /proc/cpuinfo ] && grep -q avx2 /proc/cpuinfo; then
    arch_suffix="linux-amd64"
  else
    arch_suffix="linux-amd64-compatible"
  fi

  file="mihomo-${arch_suffix}-${tag}.gz"
  tmpdir=$(mktemp -d)
  trap 'rm -rf "${tmpdir:-}"' RETURN

  local -a api_headers=()
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    api_headers=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
  fi

  expected_sha=$(
    curl -fsSL --connect-timeout 10 "${api_headers[@]}" \
      "https://api.github.com/repos/MetaCubeX/mihomo/releases/tags/${tag}" 2>/dev/null \
      | python3 -c "
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for asset in data.get('assets', []):
    if asset.get('name') == '${file}':
        digest = asset.get('digest') or ''
        if digest.startswith('sha256:'):
            print(digest[7:])
        break
" || true
  )

  if [ -n "$expected_sha" ]; then
    echo "Official SHA256: ${expected_sha}"
  elif [ "$allow_unverified" -eq 1 ]; then
    echo "WARNING: Official SHA256 unavailable; continuing because --allow-unverified was set" >&2
  else
    echo "ERROR: Failed to fetch official SHA256 from GitHub API (possible rate limit)." >&2
    echo "Set GITHUB_TOKEN and retry, or pass --allow-unverified only if you explicitly accept the risk." >&2
    exit 1
  fi

  local -a mirrors=(
    "https://ghfast.top/https://github.com/MetaCubeX/mihomo/releases/download/${tag}/${file}"
    "https://gh-proxy.com/https://github.com/MetaCubeX/mihomo/releases/download/${tag}/${file}"
    "https://ghproxy.net/https://github.com/MetaCubeX/mihomo/releases/download/${tag}/${file}"
    "https://github.com/MetaCubeX/mihomo/releases/download/${tag}/${file}"
  )

  downloaded=0
  for url in "${mirrors[@]}"; do
    echo "Trying ${url} ..."
    if curl -fL --connect-timeout 10 --max-time 60 "$url" -o "${tmpdir}/${file}"; then
      actual_sha=$(sha256sum "${tmpdir}/${file}" | awk '{print $1}')
      if [ -n "$expected_sha" ]; then
        if [ "$actual_sha" = "$expected_sha" ]; then
          echo "SHA256 verified OK: ${actual_sha}"
          downloaded=1
          break
        else
          echo "SHA256 mismatch! expected ${expected_sha}, got ${actual_sha}" >&2
          rm -f "${tmpdir}/${file}"
        fi
      else
        echo "Downloaded without SHA256 verification (--allow-unverified): ${actual_sha}"
        downloaded=1
        break
      fi
    fi
  done

  if [ "$downloaded" -ne 1 ]; then
    echo "ERROR: Failed to download ${file} from all mirrors" >&2
    exit 1
  fi

  mkdir -p "$(dirname "$MIHOMO_BIN")"
  gunzip -c "${tmpdir}/${file}" > "${tmpdir}/mihomo"
  chmod 755 "${tmpdir}/mihomo"
  mv -f "${tmpdir}/mihomo" "$MIHOMO_BIN"
  "$MIHOMO_BIN" -v
}

cmd_install_geodata() {
  mkdir -p "$MIHOMO_DIR"
  local tmpdir f
  tmpdir=$(mktemp -d)
  trap 'rm -rf "${tmpdir:-}"' RETURN

  for f in geoip.dat geosite.dat country.mmdb geoip.metadb; do
    echo "Downloading ${f} ..."
    curl -fL --connect-timeout 10 --max-time 60 \
      "https://testingcf.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@release/${f}" \
      -o "${tmpdir}/${f}"
    if [ ! -s "${tmpdir}/${f}" ]; then
      echo "ERROR: Downloaded ${f} is empty" >&2
      exit 1
    fi
    mv -f "${tmpdir}/${f}" "${MIHOMO_DIR}/${f}"
  done

  ls -lh "${MIHOMO_DIR}/"
}

cmd_install_service() {
  if [ ! -x "$MIHOMO_BIN" ]; then
    echo "ERROR: Mihomo binary not found at ${MIHOMO_BIN}" >&2
    exit 1
  fi
  if [ ! -f "${MIHOMO_DIR}/config.yaml" ]; then
    echo "ERROR: Config file not found at ${MIHOMO_DIR}/config.yaml" >&2
    exit 1
  fi

  chmod 600 "${MIHOMO_DIR}/config.yaml"
  "$MIHOMO_BIN" -t -d "$MIHOMO_DIR"

  mkdir -p "$(dirname "$SERVICE_FILE")"
  cat <<EOF > "$SERVICE_FILE"
[Unit]
Description=Mihomo (Clash Meta) Proxy Service
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=${MIHOMO_BIN} -d ${MIHOMO_DIR}
Restart=on-failure
RestartSec=5s
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
EOF

  systemctl daemon-reload
  systemctl enable --now mihomo
  systemctl status mihomo --no-pager
}

cmd_setup_env() {
  validate_port "$MIHOMO_PORT"
  local proxy_url="http://127.0.0.1:${MIHOMO_PORT}"

  mkdir -p "$(dirname "$ENV_FILE")" "$(dirname "$PROFILE_SCRIPT")" "$(dirname "$BASHRC_FILE")"
  touch "$ENV_FILE"

  if ! grep -q '^HTTP_PROXY=' "$ENV_FILE"; then
    cat <<EOF >> "$ENV_FILE"
http_proxy="${proxy_url}"
https_proxy="${proxy_url}"
HTTP_PROXY="${proxy_url}"
HTTPS_PROXY="${proxy_url}"
no_proxy="${NO_PROXY_VALUE}"
NO_PROXY="${NO_PROXY_VALUE}"
EOF
    echo "Updated ${ENV_FILE} with proxy variables (without ALL_PROXY)"
  else
    echo "${ENV_FILE} already defines HTTP_PROXY; skipped"
  fi

  cat <<EOF > "$PROFILE_SCRIPT"
# Mihomo 本地代理快捷命令
proxy_on() {
    export http_proxy="${proxy_url}"
    export https_proxy="${proxy_url}"
    export HTTP_PROXY="${proxy_url}"
    export HTTPS_PROXY="${proxy_url}"
    export no_proxy="${NO_PROXY_VALUE}"
    export NO_PROXY="\$no_proxy"
    echo "Proxy ON -> 127.0.0.1:${MIHOMO_PORT}"
}

proxy_off() {
    unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY
    echo "Proxy OFF"
}

proxy_status() {
    echo "Mihomo service: \$(systemctl is-active mihomo 2>/dev/null || echo unknown)"
    if [ -n "\${http_proxy:-}" ] || [ -n "\${https_proxy:-}" ]; then
        echo "Shell proxy: ON (\${https_proxy:-\$http_proxy})"
    else
        echo "Shell proxy: OFF"
    fi
}
EOF
  chmod 644 "$PROFILE_SCRIPT"
  echo "Wrote ${PROFILE_SCRIPT} (0644)"

  touch "$BASHRC_FILE"
  if ! grep -Fq "$PROFILE_SCRIPT" "$BASHRC_FILE" 2>/dev/null; then
    printf '\n# Load Mihomo proxy helper functions\n[ -f %s ] && source %s\n' \
      "$PROFILE_SCRIPT" "$PROFILE_SCRIPT" >> "$BASHRC_FILE"
    echo "Appended proxy helper hook to ${BASHRC_FILE}"
  else
    echo "${BASHRC_FILE} already sources ${PROFILE_SCRIPT}; skipped"
  fi
}

cmd_restart_antigravity() {
  pkill -f "${ANTIGRAVITY_HOME}/.antigravity-hub-server/bin/.*/language_server" 2>/dev/null || true
  pkill -f 'agy-keeper' 2>/dev/null || true
  rm -f "${ANTIGRAVITY_HOME}/.gemini/antigravity/daemon"/ls_*.json* 2>/dev/null || true
  echo "Cleared stale Antigravity language_server / agy-keeper processes and daemon state under ${ANTIGRAVITY_HOME}"
}

cmd_verify() {
  validate_port "$MIHOMO_PORT"
  local proxy_url="http://127.0.0.1:${MIHOMO_PORT}"
  local failed=0

  echo "=== 1. Loopback-only listen check ==="
  local listeners
  listeners=$(ss -tulnp | grep mihomo || true)
  if [ -z "$listeners" ]; then
    echo "FAIL: No listening sockets found for mihomo" >&2
    failed=1
  else
    echo "$listeners"
    local non_loopback
    non_loopback=$(echo "$listeners" | awk '{print $5}' | grep -Ev '^127\.0\.0\.1:[0-9]+$' || true)
    if [ -n "$non_loopback" ]; then
      echo "FAIL: Non-loopback listener detected: ${non_loopback}" >&2
      failed=1
    else
      echo "PASS: All mihomo sockets bound to 127.0.0.1"
    fi
  fi

  echo "=== 2. Google / Antigravity proxy endpoints ==="
  local url res code
  for url in \
    "https://www.google.com" \
    "https://oauth2.googleapis.com/token" \
    "https://generativelanguage.googleapis.com" \
    "https://daily-cloudcode-pa.googleapis.com"; do
    res=$(curl -s -o /dev/null -w "HTTP %{http_code} | %{time_total}s" \
      --connect-timeout 10 --max-time 15 -x "$proxy_url" "$url" || echo "HTTP 000 | error")
    echo "${url} -> ${res}"
    code=$(echo "$res" | awk '{print $2}')
    if [ "$code" = "000" ] || [ -z "$code" ]; then
      failed=1
    fi
  done

  echo "=== 3. Non-Google direct routing check ==="
  local proxied_ip direct_ip
  proxied_ip=$(curl -s --connect-timeout 10 --max-time 15 -x "$proxy_url" https://myip.ipip.net || true)
  direct_ip=$(curl -s --connect-timeout 10 --max-time 15 --noproxy '*' https://myip.ipip.net || true)
  echo "Via proxy : ${proxied_ip:-<failed>}"
  echo "Direct    : ${direct_ip:-<failed>}"
  if [ -z "$proxied_ip" ]; then
    failed=1
  elif [ -n "$direct_ip" ] && [ "$proxied_ip" != "$direct_ip" ]; then
    echo "FAIL: myip.ipip.net via proxy differs from direct server IP!" >&2
    failed=1
  fi

  echo "=== 4. Recent Mihomo match logs ==="
  if command -v journalctl >/dev/null 2>&1; then
    journalctl -u mihomo -n 15 --no-pager | grep match || echo "(no recent match lines)"
  else
    echo "journalctl unavailable"
  fi

  if [ "$failed" -ne 0 ]; then
    echo "VERIFY FAILED" >&2
    return 1
  fi
  echo "VERIFY OK"
}

cmd_uninstall() {
  if [ "${SKIP_SYSTEMCTL:-0}" != "1" ] && command -v systemctl >/dev/null 2>&1; then
    systemctl disable --now mihomo 2>/dev/null || true
  fi
  rm -f "$SERVICE_FILE"
  if [ "${SKIP_SYSTEMCTL:-0}" != "1" ] && command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload 2>/dev/null || true
  fi

  rm -rf "$MIHOMO_DIR" "$MIHOMO_BIN" "$PROFILE_SCRIPT"
  remove_matching_lines "$BASHRC_FILE" 'proxy\.sh|Load Mihomo proxy helper functions'
  remove_matching_lines "$ENV_FILE" '^(http_proxy|https_proxy|HTTP_PROXY|HTTPS_PROXY|no_proxy|NO_PROXY)='
  echo "Mihomo uninstall and environment rollback complete"
}

main() {
  if [ $# -lt 1 ]; then
    usage >&2
    exit 2
  fi
  local cmd="$1"
  shift
  case "$cmd" in
    -h|--help|help)
      usage
      ;;
    preflight)
      cmd_preflight "$@"
      ;;
    install-binary)
      cmd_install_binary "$@"
      ;;
    install-geodata)
      cmd_install_geodata "$@"
      ;;
    install-service)
      cmd_install_service "$@"
      ;;
    setup-env)
      cmd_setup_env "$@"
      ;;
    restart-antigravity)
      cmd_restart_antigravity "$@"
      ;;
    verify)
      cmd_verify "$@"
      ;;
    uninstall)
      cmd_uninstall "$@"
      ;;
    *)
      echo "ERROR: Unknown subcommand: ${cmd}" >&2
      usage >&2
      exit 2
      ;;
  esac
}

main "$@"
