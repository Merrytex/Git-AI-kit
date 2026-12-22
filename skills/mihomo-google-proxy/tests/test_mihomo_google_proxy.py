"""Offline unit tests for the mihomo-google-proxy skill.

Run from ai-kit root:
    python3 -B -m unittest discover -s skills/mihomo-google-proxy/tests -v
"""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit


SKILL = Path(__file__).resolve().parents[1]
RENDER_SCRIPT = SKILL / "scripts" / "render_config.py"
OPS_SCRIPT = SKILL / "scripts" / "mihomo_ops.sh"

SAMPLE_BLOCK_CLASH = """\
mixed-port: 7899
allow-lan: true
external-controller: 0.0.0.0:9090

proxies:
  - name: "US-Hysteria2"
    type: hysteria2
    server: 203.0.113.10
    port: 8443
    password: secret-hy2-password-value
    sni: hy2.local
    skip-cert-verify: true
    up: "200 Mbps"
    down: "200 Mbps"

  - name: "US-VLESS-Reality"
    type: vless
    server: 203.0.113.20
    port: 443
    uuid: 11111111-2222-3333-4444-555555555555
    network: tcp
    tls: true
    udp: true
    flow: xtls-rprx-vision
    servername: www.microsoft.com
    client-fingerprint: chrome
    reality-opts:
      public-key: secret-reality-pubkey
      short-id: abcd1234

proxy-groups:
  - name: Global
    type: select
    proxies:
      - US-Hysteria2
"""

SAMPLE_FLOW_CLASH = """\
proxies:
  - {name: "SG Node 01", type: ss, server: 198.51.100.5, port: 8388, cipher: aes-256-gcm, password: "flow-secret-password"}
  - { name: 'JP-02', type: trojan, server: 198.51.100.6, port: 443, password: 'trojan-secret-password' }

rules:
  - MATCH,PROXY
"""


def run_render(*args, check=True):
    return subprocess.run(
        [sys.executable, "-B", str(RENDER_SCRIPT), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=check,
    )


class SkillMetadataTest(unittest.TestCase):
    def test_manual_skill_frontmatter_and_links(self):
        document = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        parts = document.split("---\n", 2)
        self.assertEqual(len(parts), 3)
        header = parts[1]
        self.assertIn("name: " + SKILL.name + "\n", header)
        self.assertIn("disable-model-invocation: true\n", header)
        self.assertIn("/mihomo-google-proxy", header)
        self.assertLess(len(document.splitlines()), 500)

        for guide in SKILL.glob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", guide.read_text(encoding="utf-8")):
                target = urlsplit(link)
                if not target.scheme and not target.netloc and target.path:
                    self.assertTrue((guide.parent / target.path).is_file(), (guide.name, link))

    def test_scripts_present_executable_and_valid_syntax(self):
        self.assertTrue(RENDER_SCRIPT.is_file())
        self.assertTrue(OPS_SCRIPT.is_file())
        self.assertTrue(os.access(str(OPS_SCRIPT), os.X_OK))
        res = subprocess.run(
            ["bash", "-n", str(OPS_SCRIPT)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


class RenderConfigTest(unittest.TestCase):
    def test_template_render_and_audit(self):
        res = run_render("render", "--template")
        out = res.stdout
        self.assertIn("mixed-port: 7890", out)
        self.assertIn("allow-lan: false", out)
        self.assertIn('bind-address: "127.0.0.1"', out)
        self.assertIn("listen: 127.0.0.1:1053", out)
        self.assertIn("https://1.1.1.1/dns-query#PROXY", out)
        self.assertIn('name: "Auto"', out)
        self.assertIn('name: "PROXY"', out)
        self.assertIn("- GEOSITE,google,PROXY", out)
        self.assertIn("- DOMAIN-SUFFIX,antigravity.google,PROXY", out)
        self.assertTrue(out.rstrip().endswith("- MATCH,DIRECT"))
        self.assertNotIn("external-controller", out)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "template.yaml"
            cfg.write_text(out, encoding="utf-8")
            # Default audit rejects unresolved <...> placeholders
            fail = run_render("audit", "--config", str(cfg), check=False)
            self.assertNotEqual(fail.returncode, 0)
            self.assertIn("占位符", fail.stderr)
            # Allowing placeholders passes
            ok = run_render("audit", "--config", str(cfg), "--allow-placeholders")
            self.assertIn("AUDIT OK", ok.stdout)

    def test_from_clash_multi_and_single_node_with_0600_and_no_secret_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            clash_file = Path(tmp) / "clash.yml"
            clash_file.write_text(SAMPLE_BLOCK_CLASH, encoding="utf-8")

            # Multi-node import with extra domains
            out_multi = Path(tmp) / "multi.yaml"
            res = run_render(
                "render",
                "--from-clash", str(clash_file),
                "--extra-domain", "github.com",
                "--extra-domain", "openai.com",
                "--extra-domain", "github.com",  # duplicate deduplicated
                "--output", str(out_multi),
            )
            # Stdout summary must NEVER leak credentials
            for secret in (
                "secret-hy2-password-value",
                "11111111-2222-3333-4444-555555555555",
                "secret-reality-pubkey",
                "abcd1234",
            ):
                self.assertNotIn(secret, res.stdout)
                self.assertNotIn(secret, res.stderr)

            mode = stat.S_IMODE(os.stat(str(out_multi)).st_mode)
            self.assertEqual(mode, 0o600)

            content = out_multi.read_text(encoding="utf-8")
            self.assertIn("allow-lan: false", content)
            self.assertNotIn("external-controller", content)
            self.assertIn('name: "Auto"', content)
            self.assertIn("- US-Hysteria2", content)
            self.assertIn("- US-VLESS-Reality", content)
            self.assertEqual(content.count("DOMAIN-SUFFIX,github.com,PROXY"), 1)
            self.assertLess(
                content.index("DOMAIN-SUFFIX,openai.com,PROXY"),
                content.index("MATCH,DIRECT"),
            )

            audit = run_render("audit", "--config", str(out_multi), "--check-perms")
            self.assertIn("AUDIT OK", audit.stdout)
            self.assertNotIn("secret-hy2-password-value", audit.stdout)

            # Single-node import via --select-proxy omits Auto group
            out_single = Path(tmp) / "single.yaml"
            run_render(
                "render",
                "--from-clash", str(clash_file),
                "--select-proxy", "US-Hysteria2",
                "--output", str(out_single),
            )
            single_text = out_single.read_text(encoding="utf-8")
            self.assertNotIn('name: "Auto"', single_text)
            self.assertIn('name: "PROXY"', single_text)
            self.assertIn("- US-Hysteria2", single_text)
            self.assertNotIn("US-VLESS-Reality", single_text)
            run_render("audit", "--config", str(out_single), "--check-perms")

    def test_from_clash_flow_style_and_nodes_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            flow_file = Path(tmp) / "flow.yml"
            flow_file.write_text(SAMPLE_FLOW_CLASH, encoding="utf-8")
            out_flow = Path(tmp) / "flow_out.yaml"
            run_render("render", "--from-clash", str(flow_file), "--output", str(out_flow))
            flow_text = out_flow.read_text(encoding="utf-8")
            # Name with spaces must be safely YAML-quoted in proxy-groups
            self.assertIn('- "SG Node 01"', flow_text)
            self.assertIn("- JP-02", flow_text)
            run_render("audit", "--config", str(out_flow), "--check-perms")

            nodes_json = Path(tmp) / "nodes.json"
            nodes_json.write_text(
                json.dumps([
                    {
                        "name": "Custom-HY2",
                        "type": "hysteria2",
                        "server": "203.0.113.55",
                        "port": 8443,
                        "password": "json-secret-value",
                        "skip-cert-verify": True,
                    }
                ]),
                encoding="utf-8",
            )
            out_json = Path(tmp) / "json_out.yaml"
            res = run_render(
                "render",
                "--nodes-json", str(nodes_json),
                "--mixed-port", "17890",
                "--dns-port", "11053",
                "--output", str(out_json),
            )
            self.assertNotIn("json-secret-value", res.stdout)
            text = out_json.read_text(encoding="utf-8")
            self.assertIn("mixed-port: 17890", text)
            self.assertIn("listen: 127.0.0.1:11053", text)
            self.assertIn("skip-cert-verify: true", text)
            self.assertNotIn('name: "Auto"', text)
            run_render("audit", "--config", str(out_json), "--check-perms")

    def test_add_domain_idempotent_and_preserves_perms(self):
        with tempfile.TemporaryDirectory() as tmp:
            clash_file = Path(tmp) / "clash.yml"
            clash_file.write_text(SAMPLE_BLOCK_CLASH, encoding="utf-8")
            cfg = Path(tmp) / "config.yaml"
            run_render("render", "--from-clash", str(clash_file), "--output", str(cfg))

            res1 = run_render("add-domain", "--config", str(cfg), "github.com", "openai.com")
            self.assertIn("github.com", res1.stdout)
            self.assertIn("openai.com", res1.stdout)

            res2 = run_render("add-domain", "--config", str(cfg), "github.com")
            self.assertIn("跳过", res2.stdout)

            content = cfg.read_text(encoding="utf-8")
            self.assertEqual(content.count("DOMAIN-SUFFIX,github.com,PROXY"), 1)
            self.assertLess(content.index("DOMAIN-SUFFIX,github.com,PROXY"), content.index("MATCH,DIRECT"))
            self.assertEqual(stat.S_IMODE(os.stat(str(cfg)).st_mode), 0o600)
            run_render("audit", "--config", str(cfg), "--check-perms")

    def test_audit_catches_security_and_routing_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            clash_file = Path(tmp) / "clash.yml"
            clash_file.write_text(SAMPLE_BLOCK_CLASH, encoding="utf-8")
            base = Path(tmp) / "base.yaml"
            run_render("render", "--from-clash", str(clash_file), "--output", str(base))
            good = base.read_text(encoding="utf-8")

            cases = {
                "open_lan": good.replace("allow-lan: false", "allow-lan: true"),
                "wildcard_bind": good.replace('bind-address: "127.0.0.1"', 'bind-address: "0.0.0.0"'),
                "controller_exposed": "external-controller: 0.0.0.0:9090\n" + good,
                "dns_non_loopback": good.replace("listen: 127.0.0.1:1053", "listen: 0.0.0.0:1053"),
                "rule_after_match": good + "  - DOMAIN-SUFFIX,github.com,PROXY\n",
                "wrong_match_target": good.replace("- MATCH,DIRECT", "- MATCH,PROXY"),
            }
            for label, broken in cases.items():
                with self.subTest(case=label):
                    bad_file = Path(tmp) / "{}.yaml".format(label)
                    bad_file.write_text(broken, encoding="utf-8")
                    os.chmod(str(bad_file), 0o600)
                    res = run_render("audit", "--config", str(bad_file), "--check-perms", check=False)
                    self.assertNotEqual(res.returncode, 0, label)

            # Permission check failure on 0644
            os.chmod(str(base), 0o644)
            perm_res = run_render("audit", "--config", str(base), "--check-perms", check=False)
            self.assertNotEqual(perm_res.returncode, 0)
            self.assertIn("0644", perm_res.stderr)

    def test_invalid_arguments_fail_cleanly(self):
        bad_invocations = (
            ("render", "--template", "--mixed-port", "80"),
            ("render", "--template", "--mixed-port", "7890", "--dns-port", "7890"),
            ("render", "--template", "--extra-domain", "https://github.com"),
            ("render", "--template", "--extra-domain", "*.github.com"),
            ("render", "--from-clash", "/nonexistent/clash.yml"),
            ("add-domain", "--config", "/nonexistent/config.yaml", "github.com"),
        )
        for args in bad_invocations:
            with self.subTest(args=args):
                res = run_render(*args, check=False)
                self.assertNotEqual(res.returncode, 0)


class OpsScriptTest(unittest.TestCase):
    def test_help_lists_all_subcommands(self):
        res = subprocess.run(
            ["bash", str(OPS_SCRIPT), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        for cmd in (
            "preflight",
            "install-binary",
            "install-geodata",
            "install-service",
            "setup-env",
            "restart-antigravity",
            "verify",
            "uninstall",
        ):
            self.assertIn(cmd, res.stdout)

    def test_setup_env_idempotent_and_uninstall_clean_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / "environment"
            profile_script = root / "proxy.sh"
            bashrc_file = root / "bashrc"
            mihomo_dir = root / "etc_mihomo"
            mihomo_bin = root / "bin_mihomo"
            service_file = root / "mihomo.service"

            env_file.write_text('PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin"\n', encoding="utf-8")
            bashrc_file.write_text("export CUSTOM_KEEP=1\n", encoding="utf-8")
            mihomo_dir.mkdir()
            (mihomo_dir / "config.yaml").write_text("dummy: true\n", encoding="utf-8")
            mihomo_bin.write_text("binary", encoding="utf-8")
            service_file.write_text("[Unit]\n", encoding="utf-8")

            env = os.environ.copy()
            env.update({
                "MIHOMO_PORT": "17890",
                "MIHOMO_DIR": str(mihomo_dir),
                "MIHOMO_BIN": str(mihomo_bin),
                "SERVICE_FILE": str(service_file),
                "ENV_FILE": str(env_file),
                "PROFILE_SCRIPT": str(profile_script),
                "BASHRC_FILE": str(bashrc_file),
                "SKIP_SYSTEMCTL": "1",
            })

            # Run setup-env twice to verify idempotency
            first = subprocess.run(
                ["bash", str(OPS_SCRIPT), "setup-env"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                check=True,
            )
            self.assertIn("Updated", first.stdout)
            second = subprocess.run(
                ["bash", str(OPS_SCRIPT), "setup-env"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                check=True,
            )
            self.assertIn("skipped", second.stdout)

            env_text = env_file.read_text(encoding="utf-8")
            self.assertEqual(env_text.count('HTTP_PROXY="http://127.0.0.1:17890"'), 1)
            self.assertIn('https_proxy="http://127.0.0.1:17890"', env_text)
            self.assertIn('NO_PROXY="localhost,127.0.0.1', env_text)
            self.assertNotIn("ALL_PROXY", env_text)
            self.assertNotIn("all_proxy", env_text)
            self.assertIn('PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin"', env_text)

            self.assertEqual(stat.S_IMODE(os.stat(str(profile_script)).st_mode), 0o644)
            bashrc_text = bashrc_file.read_text(encoding="utf-8")
            self.assertEqual(bashrc_text.count(str(profile_script)), 2)  # [ -f X ] && source X

            # Verify shell helper functions work cleanly
            helper_check = subprocess.run(
                [
                    "bash", "-c",
                    'source "$1"; proxy_on; test "$HTTPS_PROXY" = "http://127.0.0.1:17890"; '
                    'proxy_status | grep -q "Shell proxy: ON"; '
                    'proxy_off; test -z "${HTTPS_PROXY:-}"; '
                    'proxy_status | grep -q "Shell proxy: OFF"',
                    "_", str(profile_script),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                check=True,
            )
            self.assertEqual(helper_check.returncode, 0)

            # Run uninstall and verify clean removal while preserving unrelated lines
            un = subprocess.run(
                ["bash", str(OPS_SCRIPT), "uninstall"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                check=True,
            )
            self.assertIn("rollback complete", un.stdout)
            self.assertFalse(mihomo_dir.exists())
            self.assertFalse(mihomo_bin.exists())
            self.assertFalse(service_file.exists())
            self.assertFalse(profile_script.exists())

            after_env = env_file.read_text(encoding="utf-8")
            self.assertIn('PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin"', after_env)
            for forbidden in ("http_proxy=", "https_proxy=", "HTTP_PROXY=", "HTTPS_PROXY=", "no_proxy=", "NO_PROXY="):
                self.assertNotIn(forbidden, after_env)

            after_bashrc = bashrc_file.read_text(encoding="utf-8")
            self.assertIn("export CUSTOM_KEEP=1", after_bashrc)
            self.assertNotIn("proxy.sh", after_bashrc)
            self.assertNotIn("Load Mihomo proxy", after_bashrc)


if __name__ == "__main__":
    unittest.main()
