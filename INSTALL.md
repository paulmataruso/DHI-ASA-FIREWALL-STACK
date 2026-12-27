# Install Guide — DHI ASA Firewall Monitoring Stack

Step-by-step deployment of the full stack (Grafana, Loki, Prometheus, Vector,
asa-exporter, jt-gelflow) on a fresh host. For architecture and tuning see
[README.md](README.md).

---

## 1. Prerequisites

**Host**
- Linux with **Docker Engine 24+** and the **Docker Compose v2** plugin
  (`docker compose version`).
- **Outbound internet** for the first build (pulls base images + clones
  jt-gelflow + downloads the GeoLite2 DBs).
- Disk: a few GB is plenty at the default 1% traffic sampling + 7-day Loki
  retention. Budget ~0.3–0.8 TB/month only if you disable sampling (see README).
- Reachability: the host must be able to **receive syslog from the ASA** and
  **SSH to the ASA** (read-only) for the exporter.

**Accounts / keys**
- A free **MaxMind** account for GeoLite2 (City + ASN):
  https://www.maxmind.com/en/geolite2/signup → generate a **license key**.

**Verify Docker:**
```bash
docker --version
docker compose version
```

---

## 2. Get the code

```bash
git clone https://github.com/paulmataruso/DHI-ASA-FIREWALL-STACK.git
cd DHI-ASA-FIREWALL-STACK
```

---

## 3. Configure credentials (`.env`)

```bash
cp .env.example .env
```

Edit `.env` and fill in every value:

| Variable | What it is |
|---|---|
| `ASA_HOST` | ASA management IP the exporter SSHes to (read-only) |
| `ASA_USER` | ASA SSH username |
| `ASA_PASS` | ASA SSH password |
| `ASA_ENABLE_PASS` | ASA enable password |
| `SCRAPE_INTERVAL` | exporter poll interval, seconds (default 60) |
| `GF_ADMIN_USER` | Grafana admin username |
| `GF_ADMIN_PASSWORD` | Grafana admin password — **change from default** |
| `MAXMIND_ACCOUNT` | MaxMind account ID |
| `MAXMIND_LICENSE_KEY` | MaxMind license key (for GeoLite2 downloads) |

`.env` is **gitignored** — it is never committed. Keep it private; rotate if shared.

---

## 4. Fetch the GeoIP databases (REQUIRED, before first start)

The MaxMind `.mmdb` files are large and licensed, so they are **not** in the repo.
Vector's GeoIP enrichment will not start without them, so fetch them first:

```bash
bash tools/update-geoip.sh
```

This reads `MAXMIND_LICENSE_KEY` from `.env`, downloads **GeoLite2-City** and
**GeoLite2-ASN** directly from MaxMind, and extracts them into `vector/geo/`.
No device/IP data leaves the host — only a public download from MaxMind.

Confirm:
```bash
ls -lh vector/geo/*.mmdb     # expect GeoLite2-City.mmdb (~50M) + GeoLite2-ASN.mmdb (~9M)
```

---

## 5. Build and start

```bash
docker compose up -d --build
docker compose ps            # all services should be "running"/"healthy"
```

First run builds the `asa-exporter` and `jt-gelflow` images (a few minutes).

---

## 6. Point the ASA at the collector

On the ASA (replace `172.16.0.45` with this host's LAN IP). Informational level
captures connection build/teardown (traffic), ACL denies (drops) and security
events:

```
logging enable
logging timestamp
logging host management 172.16.0.45 udp/5514
logging trap informational
```

To dial back volume later: `logging trap notifications` (keeps denies + security,
drops per-connection traffic logs). The exporter needs **no** ASA config — it
polls read-only over SSH with the `.env` credentials.

---

## 7. Verify

| Check | Command / URL |
|---|---|
| All containers up | `docker compose ps` |
| Vector is parsing | `docker compose logs --tail=20 vector` |
| Syslog arriving | `docker compose logs vector \| grep -i asa` (after ASA is pointed here) |
| Exporter metrics | `curl -s localhost:9114/metrics \| head` |
| Loki ready | `curl -s localhost:3101/ready` |
| Prometheus | http://HOST:9091 |
| **Grafana** | http://HOST:3001 (log in with `GF_ADMIN_*`) |
| **jt-gelflow** | http://HOST:8099 |

Dashboards auto-provision into the **ASA Firewall** folder (Overview, LAN, DMZ,
Security).

No real ASA yet? Generate fake syslog to smoke-test the pipeline:
```bash
python3 tools/fake_asa_syslog.py --host 127.0.0.1 --port 5514 --count 500
```

---

## 8. Tune jt-gelflow internal/external ranges (important)

jt-gelflow is built around an **internal⇄external** split. Because the ASA is
transparent (L2, no NAT), the protected hosts use **public** IPs — so you must
tell jt-gelflow which networks are "inside". Edit `jt-gelflow/config.json`:

```json
"zones": { "internal_cidrs": ["140.235.236.0/23", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"] }
```

Set `internal_cidrs` to **your** protected block(s). Anything not listed is
treated as external/attacker. Then:
```bash
docker compose restart jt-gelflow
```

---

## 9. Ports

| Port | Service | Exposure |
|---|---|---|
| 3001/tcp | Grafana UI | LAN |
| 8099/tcp | jt-gelflow UI | LAN |
| 5514/udp,tcp | ASA syslog target | LAN (ASA must reach it) |
| 9091/tcp | Prometheus | 127.0.0.1 only |
| 3101/tcp | Loki | 127.0.0.1 only |
| 9114/tcp | asa-exporter | 127.0.0.1 only |
| 12201/udp | GELF (Vector → jt-gelflow) | internal Docker network only |

> 3000/9090 are often already used on a host, so Grafana/Prometheus map to
> 3001/9091. Change the left side of the `ports:` mappings in
> `docker-compose.yml` if you need different host ports.

---

## 10. Maintenance

- **Refresh GeoIP monthly** — cron it:
  ```
  0 4 1 * *  cd /path/to/DHI-ASA-FIREWALL-STACK && bash tools/update-geoip.sh
  ```
- **Logs/retention** — Loki keeps 7 days (`loki/loki-config.yaml`); traffic logs
  are 1% sampled (`vector/vector.yaml`). See README "Log volume & sampling".
- **Update the stack** — `git pull && docker compose up -d --build`.
- **Stop** — `docker compose down` (add `-v` to also delete Loki/Prometheus data).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `vector` restarts / GeoIP errors | GeoLite2 DBs missing — run `bash tools/update-geoip.sh`, then `docker compose up -d`. |
| No logs in Grafana | ASA not pointed at the host, or a firewall is blocking UDP/TCP 5514. Confirm with `docker compose logs vector`. |
| Grafana map "API key required" | Hard-refresh the browser tab; the panel ships a keyless CARTO dark-matter basemap. |
| jt-gelflow loads but shows no data | `internal_cidrs` doesn't match your hosts — see step 8. |
| Grafana port 3001 busy | Change the host port in `docker-compose.yml`. |
| exporter has no metrics | Check ASA SSH creds in `.env`; `docker compose logs asa-exporter`. |
