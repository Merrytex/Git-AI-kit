"""Render a project-specific Nginx configuration without changing the host."""

import argparse
import ipaddress
import re
import sys
from textwrap import indent


PROJECT = r"[a-z](?:[a-z0-9-]{0,38}[a-z0-9])?"
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


def project_name(value):
    if not re.fullmatch(PROJECT, value):
        raise argparse.ArgumentTypeError("项目名须为 1–40 位小写字母、数字和短横线，以字母开头且不能以短横线结尾")
    return value


def hostname(value):
    value = value.lower()
    try:
        return str(ipaddress.IPv4Address(value))
    except ipaddress.AddressValueError:
        pass
    labels = value.split(".")
    if (len(value) > 253 or len(labels) < 2 or labels[-1].isdigit()
            or not all(re.fullmatch(LABEL, label) for label in labels)):
        raise argparse.ArgumentTypeError("入口须为域名（国际化域名用 Punycode）或 IPv4，不带协议、端口或路径")
    return value


def local_port(value):
    try:
        port = int(value)
    except ValueError:
        port = 0
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("应用端口须为 1024–65535")
    return port


def absolute_path(value):
    if (not re.fullmatch(r"/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*/?", value)
            or any(p in (".", "..") for p in value.split("/"))):
        raise argparse.ArgumentTypeError("路径须为不含空格、通配符、变量或相对路径段的绝对路径")
    return value.rstrip("/")


def location(name, port, route, shared=False):
    prefix, upstream_path = {
        "template": ("/{}/api/v1/".format(name), "/api/v1/"),
        "preserve-prefix": ("/{}/".format(name), ""),
        "strip-prefix": ("/{}/".format(name), "/"),
    }[route]
    return """location ^~ %s {
    proxy_pass http://127.0.0.1:%s%s;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_read_timeout 75s;
    client_max_body_size 24m;
%s}
""" % (prefix, port, upstream_path, "    access_log off;\n" if shared else "")


def render(args):
    if args.mode == "location":
        return location(args.project, args.port, args.route, shared=True)
    log_name = "tc_init_" + args.project
    log = "access_log /var/log/nginx/{}.access.log {};".format(args.project, log_name)
    fallback = "return 404;"
    if args.mode == "https":
        fallback = "return 308 https://{}$request_uri;".format(args.host)
    http = """log_format %s '$remote_addr [$time_local] "$request_method $uri $server_protocol" $status $body_bytes_sent';

server {
    listen 80;
    server_name %s;
    %s

    location ^~ /.well-known/acme-challenge/ {
        root %s;
        default_type text/plain;
        try_files $uri =404;
    }

    location / {
        %s
    }
}
""" % (log_name, args.host, log, args.webroot, fallback)
    if args.mode == "challenge":
        return http
    cert_dir = "/etc/letsencrypt/live/" + args.host
    tls = """
server {
    listen 443 ssl;
    server_name %s;
    %s
    ssl_certificate %s;
    ssl_certificate_key %s;
    ssl_protocols TLSv1.2 TLSv1.3;

%s
    location / {
        return 404;
    }
}
""" % (args.host, log, args.certificate or cert_dir + "/fullchain.pem",
       args.private_key or cert_dir + "/privkey.pem",
       indent(location(args.project, args.port, args.route), "    "))
    return http + tls


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("challenge", "https", "location"))
    parser.add_argument("--project", required=True, type=project_name)
    parser.add_argument("--port", required=True, type=local_port)
    parser.add_argument("--host", type=hostname)
    parser.add_argument("--route", choices=("template", "preserve-prefix", "strip-prefix"),
                        default="template")
    parser.add_argument("--webroot", type=absolute_path, default="/var/www/texcloud-acme")
    parser.add_argument("--certificate", type=absolute_path)
    parser.add_argument("--private-key", type=absolute_path)
    args = parser.parse_args(argv)
    if args.mode != "location" and not args.host:
        parser.error("challenge / https 模式需要 --host")
    if (args.certificate is None) != (args.private_key is None):
        parser.error("--certificate 和 --private-key 必须同时提供")
    if args.mode != "https" and args.certificate:
        parser.error("只有 https 模式可以指定证书")
    sys.stdout.write(render(args))


if __name__ == "__main__":
    main()
