# ASA Firewall Monitoring

A fully dockerized monitoring stack for the Cisco Firepower **FPR-2130 / ASA**
(`192.168.99.100`) from the FortiGate→ASA migration. It shows **logs, drops,
security events, traffic, connections, and interface/CPU/memory health**, split
into **LAN** and **DMZ** views.

> **Deploying on a new host? See [INSTALL.md](INSTALL.md)** for the full
> step-by-step guide (prerequisites, `.env`, GeoIP, ASA config, verify, tuning).

## Stack

```
              ┌──────────── syslog UDP/TCP 5514 ────────────┐
   ASA  ──────┤                                             ▼
 (logs) │                                             ┌──────────┐      ┌────────┐
        │                                             │  Vector  ├─logs─►│  Loki  │
        │                                             │ (parse)  │      └────┬───┘
        │                                             └────┬─────┘           │
        │                                        log-metrics (9598)          │
        │                                                  ▼                 │
   ASA  │   ┌───────────────┐   scrape    ┌────────────────────┐            │
 (SSH) ─┼──►│ asa-exporter  ├────────────►│     Prometheus     │            │
 read-  │   │ show asp drop │   (9114)    └─────────┬──────────┘            │
 only   │   │ conn/cpu/mem… │                       │                       │
        │   └───────────────┘                       ▼                       ▼
        │                                      ┌──────────────────────────────┐
        └─────────────────────────────────────►│          Grafana            │
                                                │  Overview · LAN · DMZ        │
                                                └──────────────────────────────┘
```

| Component | Role | Why |
|---|---|---|
| **Grafana** | Dashboards | single pane of glass |
| **Loki** | Log store | lightweight, label-indexed; right-sized for one firewall (vs. ELK) |
| **Vector** | Syslog receiver + parser | parses ASA message-IDs, severity, src/dst, bytes, ACL, **segment** (lan/dmz); ships to Loki + derives metrics |
| **Prometheus** | Metrics store | time-series for counters/gauges |
| **asa-exporter** | Custom SSH poller | the deep counters (`show asp drop`, `conn count`, `resource usage`, interfaces, CPU, memory) that syslog/SNMP can't give |
| **jt-gelflow** | Real-time flow visualizer | animated Flow / 2D map / 3D globe / Sankey of denied flows; fed GELF by Vector, geo-tagged locally (Apache-2.0) |

## Ports (host)

| Service | URL |
|---|---|
| Grafana | http://172.16.0.45:3001  (admin / admin — change it) |
| jt-gelflow | http://172.16.0.45:8099  (real-time flow / map / globe / sankey) |
| ASA syslog target | `172.16.0.45:5514` UDP & TCP |
| Loki (debug) | http://127.0.0.1:3101 |
| Prometheus (debug) | http://127.0.0.1:9091 |
| exporter (debug) | http://127.0.0.1:9114/metrics |

3000/9090 were already in use on this host, so Grafana/Prometheus use 3001/9091.

## Run

```bash
cp .env.example .env            # fill in: ASA creds, Grafana pw, MAXMIND_LICENSE_KEY
bash tools/update-geoip.sh      # REQUIRED first: downloads GeoLite2 City+ASN into vector/geo/
docker compose up -d --build    # builds asa-exporter + jt-gelflow images, starts all services
docker compose ps
```

> **Deploy order matters.** The MaxMind GeoLite2 `.mmdb` files are gitignored (large
> & licensed), so they are **not** in the repo. Run `tools/update-geoip.sh` **before**
> the first `docker compose up` — Vector's GeoIP enrichment won't start without them.
> You need a free [MaxMind](https://www.maxmind.com/en/geolite2/signup) account +
> license key in `.env`. The jt-gelflow image is built from a pinned upstream clone,
> so the host needs outbound internet for the first build.

Dashboards auto-provision into the **ASA Firewall** folder:
- **ASA Firewall — Overview** — box-wide: ASP drops by reason, conn-table vs 2M
  limit, CPU, events by category/severity, top message-IDs (with names), all logs, drops+security.
- **ASA Firewall — LAN (BG2)** — Et1/15/16 up, LAN throughput, LAN events, LAN logs,
  LAN drops/security.
- **ASA Firewall — DMZ (BG1)** — Et1/13/14 up, DMZ throughput, DMZ events, DMZ logs,
  DMZ drops/security.
- **ASA Firewall — Security** — dark-theme GeoIP map of blocked sources (keyless
  CARTO dark-matter tiles), top source countries / ASNs / source IPs, top denied
  destination ports, deny reasons, denies/sec by segment, auth & admin events,
  threat-detection, and the denied+security log stream. Variables: `segment`
  (all/lan/dmz), plus **click-to-filter drill-down** — click a top source IP or a
  top denied port (or type into the Blocker-IP / Dest-port regex boxes) to pivot
  the drill-down panels (ports from that IP, denies-over-time, filtered log stream).

Message IDs show with human names everywhere (e.g. `302303 · Built TCP
state-bypass conn`, `106023 · Deny by ACL`), driven by the `msg_name` map in
`vector/vector.yaml`.

Only the **4 ten-gig data interfaces** (Et1/13–16) are exported; all other
interfaces (admin-down ports, management, BVIs) are ignored. Change the set via
`MONITOR_INTERFACES` (comma-separated) on the `asa-exporter` service.

### GeoIP (local, private)

Source IPs are enriched against **local MaxMind GeoLite2** databases
(`vector/geo/GeoLite2-City.mmdb`, `GeoLite2-ASN.mmdb`) via Vector `geoip`
enrichment tables — lookups happen in-container, **no IP/device data is ever
sent to an external service**. City gives country + **latitude/longitude + city**
(so the Security map plots real markers in coordinate mode), ASN gives the
autonomous-system number/org. Refresh monthly with `tools/update-geoip.sh`
(reads `MAXMIND_LICENSE_KEY` from `.env`; cron it on the 1st).

### Real-time flow visualizer (jt-gelflow)

[jt-gelflow](https://github.com/jasoncheng7115/jt-gelflow) (Apache-2.0) gives an
animated **Flow / 2D map / 3D globe / Sankey** of denied flows at
**http://172.16.0.45:8099**. Vector ships denied flows to it as **GELF** (UDP
`12201`) via the `gelf` sink in `vector/vector.yaml`, carrying `source_ip`,
`destination_ip`, ports, and a `source_ip_geolocation` (`lat,lng`) field built
from our **local** MaxMind data — so jt-gelflow makes **no external geo calls**
(`auto_detect_location` is forced off in `jt-gelflow/config.json`).

> **Internal vs external ranges — important.** jt-gelflow's whole model is an
> internal⇄external split. Because the ASA is **transparent (L2, no NAT)**, the
> protected hosts keep **public** IPs, so the RFC1918 defaults match nothing and
> every flow looks "external→external" (blank views). `zones.internal_cidrs` in
> `jt-gelflow/config.json` is therefore set to the protected block
> **`140.235.236.0/23`** (plus RFC1918). Adjust it to your real protected
> network(s) — anything not listed is treated as "external/attacker".

## Point the ASA at it (ship real logs)

On the ASA (makes it send syslog to this host). Informational level captures
connection build/teardown (traffic), ACL denies (drops) and security events —
high volume, which Loki handles fine:

```
logging enable
logging timestamp
logging host management 172.16.0.45 udp/5514
logging trap informational
```

To dial back volume later: `logging trap notifications` (drops per-connection
traffic logs but keeps denies/security). The exporter needs no ASA change — it
polls read-only over SSH using the `.env` credentials.

## Test without the real ASA

```bash
python3 tools/fake_asa_syslog.py --host 127.0.0.1 --port 5514 --count 500
# or continuous:  --rate 20
```

## How logs are classified (Vector)

`%ASA-<sev>-<msgid>: text` → fields `asa_msgid`, `severity`, and:
- **category**: `traffic` (3020xx conn build/teardown), `drop` (106023/106100/313xxx…),
  `security` (111008 config, 605005 login, 733100 threat, 4xxxxx IPS…), `vpn`
  (713/750/751/602…), else `other`.
- **segment**: `lan` / `dmz` (from `lan-*` / `dmz-*` interface names) else `other`.
- plus `src_ip` / `dst_ip` / `acl` where present.

Loki labels: `job, host, severity, category, segment, msgid`. The full raw line is
the log body (search it in Grafana with LogQL, e.g. `{segment="lan"} |= "Deny"`).

## Log volume & sampling

A busy ASA at `logging trap informational` is a firehose — here **~6,000 events/sec**,
almost all per-connection build/teardown (`%ASA-6-302303/302304`, amplified by TCP
state bypass on the LAN). Storing every line (~500M/day, ~15B over 30 days) is not
feasible on a normal disk. So the pipeline is tuned to keep the value, not the bulk:

- **Metrics count 100% of events (lossless)** — `asa_events_total` by
  segment/category/severity/msgid. All traffic/drop **rates and graphs are complete**.
- **Loki keeps every drop / security / VPN / other line in full** (what you actually
  investigate), plus a **1% sample of connection (traffic) lines** for spot-checking.
  Set by the `loki_traffic_sampled` `sample` transform (`rate: 100`) in `vector/vector.yaml`.
- **Loki retention = 7 days** (`loki/loki-config.yaml`), ~a few GB here.

Tuning levers:
- Want every connection line? Put Loki's volume on a big disk and set the sample
  `rate: 1` (no sampling) — budget ~500M lines/day.
- Quieter at the source: on the ASA, `no logging message 302303` /
  `no logging message 302304` drops the state-bypass conn logs entirely, or
  `logging trap notifications` drops all level-6 traffic but keeps denies + security.
- Adjust `rate:` (sample ratio) or `retention_period:` to taste.

## Security notes

- `.env` holds the ASA credentials and is **gitignored** — keep it private; rotate
  if shared. The exporter connects **read-only** (only `show` commands).
- Grafana admin defaults to `admin/admin` — change `GF_ADMIN_PASSWORD` in `.env`.
- Loki/Prometheus/exporter are bound to `127.0.0.1` only; Grafana + syslog are
  exposed on the LAN so the ASA can reach the collector and you can reach the UI.
