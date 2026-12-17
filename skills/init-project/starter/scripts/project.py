"""Run from a business checkout on the deployment host. Python 3.6+, stdlib only."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import datetime
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parents[1]
APPS = ROOT / "apps"
LIVE = Path("/opt/apps")
NAME = r"[a-z](?:[a-z0-9-]{0,38}[a-z0-9])?"
BACKUP = r"[0-9]{8}T[0-9]{12}Z"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def output(*args):
    return subprocess.check_output(args, cwd=str(ROOT), universal_newlines=True).strip()


def validate(name, port, origin):
    require(re.fullmatch(NAME, name), "项目名应为 1–40 位小写字母、数字、短横线，以字母开头，不能以短横线结尾")
    require(type(port) is int and 1024 <= port <= 65535, "端口范围为 1024–65535")
    if origin:
        match = re.fullmatch(r"https?://[a-zA-Z0-9][a-zA-Z0-9.-]*(?::([0-9]{1,5}))?", origin)
        require(match and 0 < int(match.group(1) or 80) <= 65535, "入口只允许 http(s)://主机[:端口]")


def location(name, port):
    return """location /%s/api/v1/ {
    proxy_pass http://127.0.0.1:%d/api/v1/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
""" % (name, port)


def metadata(path, name):
    data = json.loads((path / "project.json").read_text())
    require(data["name"] == name, "目录与项目名不一致")
    validate(name, data["port"], data["origin"])
    require((path / "nginx.location.conf").read_text() == location(name, data["port"]),
            "Nginx 入口与登记端口或项目不一致")
    return data


def port_free(port):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def create(name, port, origin):
    validate(name, 18000 if port is None else port, origin)
    target = APPS / name
    require(not os.path.lexists(str(target)) and not os.path.lexists(str(LIVE / name)),
            "源码或运行目录已存在，请接入已有项目")
    used = {json.loads(p.read_text())["port"] for p in list(APPS.glob("*/project.json"))
            + list(LIVE.glob("*/current/project.json"))}
    ports = range(18000, 19000) if port is None else [port]
    for candidate in ports:
        if candidate not in used and port_free(candidate):
            break
    else:
        raise ValueError("端口已被占用或已登记，请更换端口")
    data = dict(name=name, port=candidate, origin=origin)
    template = APPS / "_template"
    require(not template.is_symlink() and (template / "compose.yaml").is_file(), "缺少公共模板")
    require(not any(p.is_symlink() or p.name in ("config.env", ".env")
                    for p in template.rglob("*")), "模板含链接或运行配置，停止复制")
    shutil.copytree(str(template), str(target), ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (target / "project.json").write_text(json.dumps(data, indent=2) + "\n")
    (target / "nginx.location.conf").write_text(location(name, candidate))
    print("已创建 apps/{}，回环端口 {}".format(name, candidate))


def config(data):
    name = data["name"]
    return {
        "INFRA_MODE": "local",
        "PROJECT_NAME": name,
        "API_PORT": str(data["port"]),
        "DB_NAME": "app_" + name.replace("-", "_"),
        "PUBLIC_URL": data["origin"] + "/" + name + "/webapp/" if data["origin"] else "",
    }


def write_env(path, data):
    values = config(data)
    values.update(DB_ADMIN_PASSWORD=secrets.token_hex(32), APP_DB_PASSWORD=secrets.token_hex(32))
    with os.fdopen(os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        for key, value in values.items():
            stream.write("{}={}\n".format(key, value))


def compose(path, env_file, name, *args, **kwargs):
    # Host variables otherwise override Compose --env-file, even across projects.
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")
           and k not in ("PROJECT_NAME", "API_PORT", "DB_NAME", "PUBLIC_URL",
                         "DB_ADMIN_PASSWORD", "APP_DB_PASSWORD")}
    subprocess.run(["docker", "compose", "-p", "tc-" + name, "--env-file", str(env_file),
                    "-f", str(path / "compose.yaml"), *args],
                   cwd=str(path), env=env, check=True, **kwargs)


def check(path, name, offline=False):
    data = metadata(path, name)
    for file in ("compose.yaml", "init.sql", "backend/Dockerfile", "backend/requirements.txt",
                 "backend/app/main.py", "backend/alembic.ini", "backend/alembic/env.py"):
        require((path / file).is_file(), "缺少 " + file)
    if offline and (not shutil.which("docker") or
                    subprocess.call(["docker", "compose", "version"], stdout=subprocess.DEVNULL)):
        print("已检查项目元数据；未安装 Compose，跳过配置校验")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "config.env"
            write_env(env_file, data)
            compose(path, env_file, name, "config", "--quiet")
        print("项目元数据及 Compose 配置校验通过")
    return data


def health(data):
    url = "http://127.0.0.1:{}/api/v1/health".format(data["port"])
    with build_opener(ProxyHandler({})).open(url, timeout=8) as response:
        result = json.load(response)
        require(response.status == 200 and response.geturl() == url and result == {
            "code": 0, "message": "success",
            "data": {"project": data["name"], "postgres": "ok", "redis": "ok"},
        }, "健康接口未通过或响应来自其他项目")
    print("{} 机内健康检查通过：PostgreSQL、Redis 正常".format(data["name"]))


def stage_commit(name, stage):
    branch = "project/" + name
    require(output("git", "branch", "--show-current") == branch, "请切到 " + branch)
    require(not output("git", "status", "--porcelain"), "工作树不干净，先同步变更")
    commit = output("git", "rev-parse", "HEAD")
    remote = output("git", "ls-remote", "--exit-code", "origin", "refs/heads/" + branch)
    require(remote.split()[0] == commit, "远端分支与 HEAD 不同，停止发布")
    # Export only tracked blobs for this app; never copy untracked files or follow symlinks.
    tree = subprocess.check_output(["git", "ls-tree", "-rz", commit + ":apps/" + name], cwd=str(ROOT))
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        info, filename = entry.split(b"\t", 1)
        mode, kind, sha = info.decode().split()
        dest = stage / filename.decode()
        require(kind == "blob" and mode in ("100644", "100755"), "不支持符号链接或子模块")
        require(dest.name not in ("config.env", ".env", ".revision", ".ready"), "仓库含运行配置或标记")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as stream:
            subprocess.run(["git", "cat-file", "blob", sha], cwd=str(ROOT), stdout=stream, check=True)
        dest.chmod(int(mode, 8) & 0o777)
    (stage / ".revision").write_text(commit + "\n")


def snapshot(current, env_file, name, backups):
    dest = backups / datetime.utcnow().strftime("%Y%m%dT%H%M%S%fZ")
    dest.mkdir(parents=True, mode=0o700)
    # Never replace a previously healthy release if its database cannot be backed up.
    if (current / ".ready").exists():
        with (dest / "postgres.dump").open("xb") as dump:
            compose(current, env_file, name, "exec", "-T", "postgres", "pg_dump", "-U",
                    "postgres", "-Fc", "app_" + name.replace("-", "_"), stdout=dump)
        require((dest / "postgres.dump").stat().st_size > 0, "数据库备份为空")
    current.rename(dest / "app")
    print("上一版已保留，备份号：" + dest.name)


def release(name, backup):
    live = LIVE / name
    current = live / "current"
    env_file = live / "config.env"
    backups = LIVE / "_backups" / name
    require(not any(p.is_symlink() for p in (live, current, env_file, backups.parent, backups)),
            "运行或备份路径为符号链接，停止")
    if live.exists():
        require((current / ".revision").is_file() and env_file.is_file(),
                "运行目录不属于本脚手架或配置已丢失，停止")
    with tempfile.TemporaryDirectory(dir=str(LIVE)) as tmp:
        stage = Path(tmp) / "app"
        if backup:
            source = backups / backup / "app"
            require((source / ".ready").is_file(), "只能回退到已验收的备份")
            shutil.copytree(str(source), str(stage), ignore=shutil.ignore_patterns(".ready"))
        else:
            stage.mkdir()
            stage_commit(name, stage)
        data = check(stage, name)
        if live.exists():
            require(env_file.stat().st_mode & 0o077 == 0, "config.env 权限应为 600")
            values = dict(line.split("=", 1) for line in env_file.read_text().splitlines() if "=" in line)
            require(all(values.get(k) == v for k, v in config(data).items()),
                    "项目配置与运行环境不一致，请先核对，不能直接替换")
            require(all(re.fullmatch("[a-f0-9]{64}", values.get(k, ""))
                        for k in ("DB_ADMIN_PASSWORD", "APP_DB_PASSWORD")), "运行密钥缺失或格式异常")
            if (not backup and (current / ".ready").exists()
                    and (current / ".revision").read_text() == (stage / ".revision").read_text()):
                try:
                    health(data)
                except (OSError, ValueError):
                    print("同版本未通过健康检查，尝试重新部署")
                else:
                    print("已是当前版本，无需重复发布")
                    return
        else:
            require(not backup and port_free(data["port"]), "首次部署端口已占用或缺少原运行目录")
            label = "label=com.docker.compose.project=tc-" + name
            require(not output("docker", "ps", "-aq", "--filter", label)
                    and not output("docker", "volume", "ls", "-q", "--filter", label),
                    "同名容器或数据卷已存在，请先核实归属")
            live.mkdir(mode=0o700)
            write_env(env_file, data)
        if current.exists():
            snapshot(current, env_file, name, backups)
        stage.rename(current)

    def run(*args):
        compose(current, env_file, name, *args)

    run("build", "backend")
    run("up", "-d", "--wait", "--wait-timeout", "120", "postgres", "redis")
    if not backup:
        run("run", "--rm", "--no-deps", "backend", "alembic", "upgrade", "head")
    run("up", "-d", "--no-build", "--wait", "--wait-timeout", "120", "backend")
    health(data)
    (current / ".ready").touch()
    print("已验收版本 " + (current / ".revision").read_text().strip()[:12])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action")
    for action in ("new", "check", "deploy", "health", "logs", "rollback"):
        command = commands.add_parser(action)
        command.add_argument("name")
        if action == "new":
            command.add_argument("--port", type=int)
            command.add_argument("--origin", default="")
        if action == "rollback":
            command.add_argument("--backup", required=True)
    args = parser.parse_args()
    if not args.action:
        parser.error("请选择操作")
    name = args.name
    require(re.fullmatch(NAME, name), "无效项目名")
    require(Path.cwd().resolve() == ROOT and (ROOT / ".git").exists()
            and output("git", "rev-parse", "--show-toplevel") == str(ROOT),
            "请先把 starter 复制到独立业务仓库，并在业务仓库根目录执行")
    if args.action == "new":
        branch = output("git", "branch", "--show-current")
        preview = branch == "main" and not output("git", "rev-list", "--all", "--max-count=1")
        require(preview or branch == "project/" + name, "请先建立对应项目分支 project/" + name)
        create(name, args.port, args.origin.rstrip("/"))
    elif args.action == "check":
        check(APPS / name, name, offline=True)
    elif args.action in ("deploy", "rollback"):
        backup = getattr(args, "backup", None)
        require(backup is None or re.fullmatch(BACKUP, backup), "无效备份号")
        LIVE.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(str(LIVE / ".init-project.lock"),
                               os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release(name, backup)
    else:
        current = LIVE / name / "current"
        data = metadata(current, name)
        if args.action == "health":
            health(data)
        else:
            compose(current, current.parent / "config.env", name, "logs", "--tail=80", "--no-color")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit("操作停止：{}".format(exc))
