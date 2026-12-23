"""Apply bounded controls only to an active Waydroid cgroup and network namespace."""

import json, os, subprocess, sys
from pathlib import Path
import re

LXC = ["-P", "/var/lib/waydroid/lxc", "-n", "waydroid"]


def integer(v, lo, hi):
    if type(v) != int or not lo <= v <= hi:
        raise ValueError(f"Valeur hors limites ({lo}–{hi})")
    return v


def rules(p):
    lines = [
        "table inet polydroid {",
        "chain output { type filter hook output priority -5; policy accept;",
        'oifname "lo" accept',
        "tcp sport 5555 ip daddr 192.168.240.1 accept",
    ]
    if p.get("offline"):
        lines.append("counter reject")
    if p.get("noLan"):
        lines.extend(
            [
                "ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } udp dport 53 accept",
                "ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } counter reject",
                "ip6 daddr { fc00::/7, fe80::/10 } counter reject",
            ]
        )
    for uid in p.get("blocked", []):
        lines.append(
            "meta skuid " + str(integer(uid, 10000, 99999)) + " counter reject"
        )
    return "\n".join(lines + ["}", "}", ""])


def main(p):
    os.environ.clear()
    os.environ["PATH"] = "/usr/bin"
    pid = subprocess.check_output(["lxc-info", *LXC, "-pH"], text=True).strip()
    if not pid.isdigit() or int(pid) <= 1:
        raise RuntimeError("Conteneur introuvable")
    if not re.fullmatch("[a-f0-9]{8}", p["instance"]):
        raise ValueError("Session invalide.")
    cfg = Path("/var/lib/waydroid/lxc/waydroid/config_session").read_text()
    if "/instances/" + p["instance"] + "/xdg/waydroid/data data " not in cfg:
        raise RuntimeError("Session Waydroid différente.")

    def run(cmd, **kwargs):
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=12, **kwargs
        )
        if result.returncode:
            raise RuntimeError(result.stderr[:280] or cmd[0] + " a échoué")
        return result.stdout

    if p["kind"] == "resources":
        cores = integer(p["cpu"], 0, os.cpu_count() or 1)
        ram = integer(p["ram"], 0, 65536)
        if ram and ram < 1536:
            raise ValueError("Minimum 1536 Mio")
        cpu = str(cores * 100000) if cores else "max"
        hard = p.get("hard") is True
        ceiling = str(ram * 1024**2) if ram else "max"
        for prop, value in [
            ("cpu.max", cpu + " 100000"),
            ("memory.high", "max" if hard else ceiling),
            ("memory.max", ceiling if hard else "max"),
        ]:
            run(["lxc-cgroup", *LXC, prop, value])
            print(prop, run(["lxc-cgroup", *LXC, prop]).strip())
    elif p["kind"] == "network":
        ns = Path("/proc") / pid / "ns/net"
        if ns.samefile("/proc/self/ns/net"):
            raise RuntimeError("Espace réseau partagé avec l’hôte. Opération refusée.")
        prefix = ["nsenter", "-t", pid, "-n", "--"]
        config = rules(p)
        rate = integer(p["rate"], 0, 10000)
        delay = integer(p["latency"], 0, 3000)
        if (
            "table inet polydroid"
            in run(prefix + ["nft", "list", "tables"]).splitlines()
        ):
            config = "delete table inet polydroid\n" + config
        run(prefix + ["nft", "-f", "-"], input=config)
        tc = prefix + ["tc", "qdisc"]
        existing = run(tc + ["show", "dev", "eth0"])
        if "netem 713:" in existing:
            run(tc + ["del", "dev", "eth0", "root", "handle", "713:"])
        if rate or delay:
            args = (["delay", f"{delay}ms"] if delay else []) + (
                ["rate", f"{rate}mbit"] if rate else []
            )
            run(tc + ["add", "dev", "eth0", "root", "handle", "713:", "netem", *args])
        print("Règles actives sur eth0 du conteneur uniquement.")
    else:
        raise ValueError("Contrôle inconnu")


if __name__ == "__main__":
    try:
        main(json.loads(sys.argv[1]))
    except Exception as exc:
        sys.exit(str(exc))
