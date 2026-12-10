import argparse
import csv
import json
import shlex
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import docker
import paramiko
import requests


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def command(ssh, cmd):
    _, stdout, stderr = ssh.exec_command(cmd, timeout=10)
    result = stdout.read().decode().strip()
    error = stderr.read().decode().strip()
    if stdout.channel.recv_exit_status():
        raise RuntimeError(f"{cmd}: {error}")
    return result


def cli_inventory(ssh, project):
    label = shlex.quote("label=com.docker.compose.project=" + project)
    lines = command(ssh, "docker ps -a --no-trunc --filter " + label +
                    " --format '{{.ID}} {{.Image}} {{.State}}'")
    template = (
        '{{.Name}} {{index .Config.Labels "com.docker.compose.service"}} {{.State.StartedAt}}'
        '\n{{json .NetworkSettings.Networks}}'
    )
    records = {}
    for line in lines.splitlines():
        cid, image, state = line.split()
        details, raw_networks = command(
            ssh, f"docker inspect --format {shlex.quote(template)} {cid}"
        ).split("\n", 1)
        name, service, started = details.split(" ")
        ports = []
        for binding in command(ssh, f"docker port {cid}").splitlines():
            target, address = binding.split(" -> ")
            host, port = address.rsplit(":", 1)
            ports.append([target, host.strip("[]"), int(port)])
        records[cid] = dict(name=name.lstrip("/"), service=service, image=image,
                            state=state, started=started,
                            networks=network_addresses(json.loads(raw_networks)),
                            ports=sorted(ports))
    return records


def network_addresses(networks):
    return {name: entry["IPAddress"] or "" for name, entry in (networks or {}).items()}


def api_inventory(client, project):
    records = {}
    for c in client.containers.list(all=True, filters={"label": "com.docker.compose.project="+project}):
        c.reload()
        a = c.attrs
        net = a["NetworkSettings"]
        ports = [[target, b["HostIp"], int(b["HostPort"])]
                 for target, bindings in (net["Ports"] or {}).items() for b in bindings or []]
        records[c.id] = dict(name=c.name, service=c.labels["com.docker.compose.service"],
                             image=a["Config"]["Image"], state=a["State"]["Status"],
                             started=a["State"]["StartedAt"], ports=sorted(ports),
                             networks=network_addresses(net["Networks"]))
    return records


def probe(url):
    start = time.monotonic()
    try:
        r = requests.get(url, timeout=5)
        visits = r.json().get("visits") if r.ok and "application/json" in r.headers.get("Content-Type","") else None
        return r.status_code, round(1000*(time.monotonic()-start),2), visits
    except (requests.RequestException, ValueError) as err:
        return type(err).__name__, round(1000*(time.monotonic()-start),2), None


def compare_inventory(cli, api):
    diff = []
    for cid in sorted(cli.keys() | api.keys()):
        if cid not in cli or cid not in api:
            diff.append(f"{cid}: only in {'CLI' if cid in cli else 'API'}")
            continue
        for key in cli[cid]:
            if cli[cid][key] != api[cid][key]:
                diff.append(f"{cid} {key}: {cli[cid][key]} / {api[cid][key]}")
    return diff


def publishing_violations(records):
    violations = []
    for r in records:
        if r["service"] == "proxy" and not r["ports"]:
            violations.append(f'{r["name"]}: відсутня обов’язкова публікація порту для proxy')
        elif r["service"] != "proxy" and r["ports"]:
            violations.append(f'{r["name"]}: заборонена публікація портів {r["ports"]}')
    return violations


def audit(ssh, client, args):
    print(command(ssh, "docker info --format '{{.Name}} Engine {{.ServerVersion}}'"))
    print(command(ssh, "docker compose -p "+shlex.quote(args.project)+" ps"))
    cli = cli_inventory(ssh,args.project)
    api = api_inventory(client,args.project)
    data = dict(host=command(ssh,"hostname"), project=args.project, time=now(), cli=cli, api=api)
    Path("inventory.json").write_text(json.dumps(data,indent=2),encoding="utf-8")
    diff = compare_inventory(cli, api)
    violations = publishing_violations(api.values())
    networks = {}
    for r in api.values():
        for net in r["networks"]:
            networks.setdefault(net,[]).append(r["name"])
    missing = {"proxy","app","db"} - {r["service"] for r in api.values()}
    violations.extend("missing "+s for s in sorted(missing))
    first, second = probe(args.url), probe(args.url)
    connected = (first[0] == second[0] == 200 and isinstance(first[2],int)
                 and isinstance(second[2],int) and second[2] == first[2]+1)
    rows = [("networks",json.dumps(networks)),("publishing",", ".join(violations) or "відповідає вимогам"),
            ("CLI/API","; ".join(diff) or "MATCH"),("HTTP 1 (status, ms, visits)",first),
            ("HTTP 2 (status, ms, visits)",second),("proxy-app-db", "PASS" if connected else "FAIL")]
    with open("report.csv","w",newline="",encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["check","result"])
        for key,value in rows:
            print(key,value)
            writer.writerow([key,value])
    return int(bool(diff or violations or not connected))


def monitor(client,args):
    with open("monitoring.csv","a",newline="",encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        if f.tell()==0:
            writer.writerow(["time_utc","service","container","state","http","ms","visits"])
        for index in range(args.count) if args.count else iter(int,1):
            start = time.monotonic()
            stamp = now()
            records = api_inventory(client,args.project)
            http = probe(args.url)
            for r in records.values():
                writer.writerow([stamp,r["service"],r["name"],r["state"],*http])
            f.flush()
            print(stamp,{r["service"]:r["state"] for r in records.values()},http,flush=True)
            if args.count and index+1 == args.count:
                break
            time.sleep(max(0,args.interval-(time.monotonic()-start)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ssh",default="ssh://hlib@127.0.0.1:22245")
    parser.add_argument("--project",default="lr2")
    parser.add_argument("--url",default="http://127.0.0.1:18082/")
    parser.add_argument("--interval",type=float)
    parser.add_argument("--count",type=int)
    args = parser.parse_args()
    if args.interval is not None and args.interval <= 0 or args.count is not None and args.count < 1:
        parser.error("interval and count must be positive")
    host = urlsplit(args.ssh)
    with paramiko.SSHClient() as ssh:
        ssh.load_system_host_keys()
        ssh.connect(host.hostname,port=host.port or 22,username=host.username,timeout=5)
        client = docker.DockerClient(base_url=args.ssh,timeout=10)
        try:
            if args.interval:
                monitor(client,args)
                return 0
            return audit(ssh,client,args)
        finally:
            client.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, paramiko.SSHException, docker.errors.DockerException) as exc:
        sys.exit(str(exc))

