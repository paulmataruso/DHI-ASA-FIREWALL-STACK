#!/usr/bin/env python3
"""
ASA exporter: logs into a Cisco ASA over SSH (read-only), runs a handful of
'show' commands, parses them, and exposes the results as Prometheus metrics.

Covers the deep counters that syslog/SNMP don't give cleanly:
  - ASP drop reasons (frame + flow)        show asp drop
  - connection table in-use / peak         show conn count
  - resource usage (conns/xlates/limits)   show resource usage
  - interface up/down + byte/packet totals  show interface ip brief / show interface
  - CPU and memory                          show cpu usage / show memory
"""
import os
import pty
import select
import sys
import time
import re
from prometheus_client import start_http_server, Gauge

ASA_HOST = os.environ.get("ASA_HOST", "192.168.99.100")
ASA_USER = os.environ.get("ASA_USER", "paulmataruso")
ASA_PASS = os.environ.get("ASA_PASS", "")
ASA_ENABLE = os.environ.get("ASA_ENABLE_PASS") or ASA_PASS
INTERVAL = int(os.environ.get("SCRAPE_INTERVAL", "60"))
PORT = int(os.environ.get("EXPORTER_PORT", "9114"))

# Only the 4 ten-gig data interfaces are of interest; everything else
# (admin-down ports, management, internal, BVIs) is ignored.
MONITOR_IFACES = {
    s.strip() for s in (
        os.environ.get("MONITOR_INTERFACES")
        or "Ethernet1/13,Ethernet1/14,Ethernet1/15,Ethernet1/16"
    ).split(",") if s.strip()
}

# Friendly names shown in Grafana for each physical interface.
IFACE_NAMES = {
    "Ethernet1/13": "DMZ outside",
    "Ethernet1/14": "DMZ inside",
    "Ethernet1/15": "LAN outside",
    "Ethernet1/16": "LAN inside",
}


def fname(iface):
    return IFACE_NAMES.get(iface, iface)

# ---- metrics -------------------------------------------------------------
g_asp = Gauge("asa_asp_drop_frames_total", "ASP frame drops (cumulative since last clear)", ["reason"])
g_flow = Gauge("asa_asp_drop_flows_total", "ASP flow drops (cumulative since last clear)", ["reason"])
g_conn_inuse = Gauge("asa_conn_in_use", "Connections currently in use")
g_conn_peak = Gauge("asa_conn_most_used", "Peak connections (most used)")
g_res = Gauge("asa_resource", "Resource usage from 'show resource usage'", ["resource", "kind"])
g_if_up = Gauge("asa_interface_up", "Interface protocol up(1)/down(0)", ["interface", "ip", "name"])
g_if_rxb = Gauge("asa_interface_rx_bytes_total", "Interface input bytes (cumulative)", ["interface", "name"])
g_if_txb = Gauge("asa_interface_tx_bytes_total", "Interface output bytes (cumulative)", ["interface", "name"])
g_if_rxp = Gauge("asa_interface_rx_packets_total", "Interface input packets (cumulative)", ["interface", "name"])
g_if_txp = Gauge("asa_interface_tx_packets_total", "Interface output packets (cumulative)", ["interface", "name"])
g_cpu = Gauge("asa_cpu_usage_percent", "CPU usage percent", ["window"])
g_mem = Gauge("asa_memory_bytes", "Memory bytes", ["kind"])
g_up = Gauge("asa_scrape_success", "1 if the last scrape succeeded else 0")
g_dur = Gauge("asa_scrape_duration_seconds", "Duration of the last scrape")


def run_asa(cmds, timeout=55):
    """Interactive pty login (user -> enable), run cmds, return raw transcript."""
    argv = [
        "sshpass", "-e", "ssh", "-tt",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "KexAlgorithms=+diffie-hellman-group14-sha1",
        "-o", "HostKeyAlgorithms=+ssh-rsa",
        "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa",
        "-o", "PreferredAuthentications=keyboard-interactive,password",
        f"{ASA_USER}@{ASA_HOST}",
    ]
    env = dict(os.environ)
    env["SSHPASS"] = ASA_PASS
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe("sshpass", argv, env)
        finally:
            os._exit(1)
    buf = ""
    log = []
    st = {"pw": 0, "en": 0, "enpw": 0, "cmds": 0, "exit": 0}
    start = time.time()

    def send(s):
        os.write(fd, s.encode())

    while time.time() - start < timeout:
        try:
            r, _, _ = select.select([fd], [], [], 1.0)
        except OSError:
            break
        if fd in r:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            t = data.decode(errors="replace")
            buf += t
            log.append(t)
            tail = buf[-200:]
            if "assword:" in tail and st["en"] == 0 and st["pw"] < 1:
                send(ASA_PASS + "\n"); st["pw"] += 1; buf = ""
            elif tail.rstrip().endswith(">") and st["en"] < 1:
                send("enable\n"); st["en"] += 1; buf = ""
            elif "assword:" in tail and st["en"] >= 1 and st["enpw"] < 1:
                send(ASA_ENABLE + "\n"); st["enpw"] += 1; buf = ""
            elif tail.rstrip().endswith("#") and st["enpw"] >= 1 and st["cmds"] < 1:
                send("terminal pager 0\n" + "\n".join(cmds) + "\n")
                st["cmds"] += 1; buf = ""
                time.sleep(6)
                send("exit\n"); st["exit"] += 1
        else:
            if st["cmds"] >= 1:
                break
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        os.waitpid(pid, 0)
    except OSError:
        pass
    return "".join(log)


def parse(out):
    # ---- ASP drops ----
    in_frame = in_flow = False
    for line in out.splitlines():
        if "Frame drop:" in line:
            in_frame, in_flow = True, False
            continue
        if "Flow drop:" in line:
            in_frame, in_flow = False, True
            continue
        if line.startswith("Last clearing"):
            in_frame = in_flow = False
            continue
        m = re.match(r'\s+.*?\((?P<name>[a-z0-9\-_]+)\)\s+(?P<val>\d+)\s*$', line)
        if m and (in_frame or in_flow):
            val = float(m.group("val"))
            (g_asp if in_frame else g_flow).labels(m.group("name")).set(val)

    # ---- conn count ----
    m = re.search(r'(\d+) in use, (\d+) most used', out)
    if m:
        g_conn_inuse.set(float(m.group(1)))
        g_conn_peak.set(float(m.group(2)))

    # ---- resource usage:  Name  Current  Peak  Limit  Denied  Context ----
    for m in re.finditer(r'^([A-Za-z][\w \[\]\-]*?)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\d+)\s+\w+\s*$', out, re.M):
        res = m.group(1).strip().replace(" ", "_")
        g_res.labels(res, "current").set(float(m.group(2)))
        g_res.labels(res, "peak").set(float(m.group(3)))
        if m.group(4).isdigit():
            g_res.labels(res, "limit").set(float(m.group(4)))
        g_res.labels(res, "denied").set(float(m.group(5)))

    # ---- interface ip brief ----
    for m in re.finditer(r'^(\S+)\s+(\d+\.\d+\.\d+\.\d+|unassigned)\s+\w+\s+\w+\s+(\w[\w ]*?)\s+(up|down)\s*$', out, re.M):
        iface, ip, _status, proto = m.group(1), m.group(2), m.group(3), m.group(4)
        if iface in MONITOR_IFACES:
            g_if_up.labels(iface, ip, fname(iface)).set(1.0 if proto == "up" else 0.0)

    # ---- CPU ----
    m = re.search(r'for 5 seconds = (\d+)%.*?1 minute: (\d+)%.*?5 minutes: (\d+)%', out, re.S)
    if m:
        g_cpu.labels("5s").set(float(m.group(1)))
        g_cpu.labels("1m").set(float(m.group(2)))
        g_cpu.labels("5m").set(float(m.group(3)))

    # ---- memory ----
    mu = re.search(r'Used memory:\s+(\d+)', out)
    mf = re.search(r'Free memory:\s+(\d+)', out)
    if mu:
        g_mem.labels("used").set(float(mu.group(1)))
    if mf:
        g_mem.labels("free").set(float(mf.group(1)))

    # ---- interface byte/packet counters (show interface) ----
    cur = None
    for line in out.splitlines():
        im = re.match(r'^Interface (\S+) "', line)
        if im:
            cur = im.group(1) if im.group(1) in MONITOR_IFACES else None
            continue
        if cur:
            pm = re.search(r'(\d+) packets input, (\d+) bytes', line)
            if pm:
                g_if_rxp.labels(cur, fname(cur)).set(float(pm.group(1)))
                g_if_rxb.labels(cur, fname(cur)).set(float(pm.group(2)))
                continue
            qm = re.search(r'(\d+) packets output, (\d+) bytes', line)
            if qm:
                g_if_txp.labels(cur, fname(cur)).set(float(qm.group(1)))
                g_if_txb.labels(cur, fname(cur)).set(float(qm.group(2)))


def scrape():
    t0 = time.time()
    out = run_asa([
        "show asp drop",
        "show conn count",
        "show resource usage",
        "show interface ip brief",
        "show cpu usage",
        "show memory",
        "show interface",
    ])
    if not out or "#" not in out:
        g_up.set(0)
        print("scrape: no usable output from ASA", file=sys.stderr, flush=True)
        return
    parse(out)
    g_dur.set(time.time() - t0)
    g_up.set(1)


def main():
    start_http_server(PORT)
    print(f"asa-exporter listening on :{PORT}, polling {ASA_HOST} every {INTERVAL}s", flush=True)
    while True:
        try:
            scrape()
        except Exception as e:  # noqa: BLE001 - never let the loop die
            g_up.set(0)
            print(f"scrape error: {e}", file=sys.stderr, flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
