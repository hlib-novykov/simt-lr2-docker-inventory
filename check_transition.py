"""Verify that the comparator detects a real change between two samples."""
from contextlib import closing

import docker
import paramiko

from inventory import api_inventory, cli_inventory, command, compare_inventory


def main():
    with paramiko.SSHClient() as ssh:
        ssh.load_system_host_keys()
        ssh.connect("127.0.0.1", port=22245, username="hlib", timeout=5)
        with closing(docker.DockerClient(base_url="ssh://hlib@127.0.0.1:22245")) as client:
            baseline = cli_inventory(ssh, "lr2")
            db = next(row for row in baseline.values() if row["service"] == "db")
            if db["state"] != "running":
                raise RuntimeError("Start the lab database before this test")
            try:
                command(ssh, "docker compose -p lr2 stop db")
                changed = api_inventory(client, "lr2")
                differences = compare_inventory(baseline, changed)
                print(*differences, sep="\n")
                if not any("state: running / exited" in line for line in differences):
                    raise RuntimeError("Expected database state change")
            finally:
                command(ssh, "docker compose -p lr2 start db")


if __name__ == "__main__":
    main()
