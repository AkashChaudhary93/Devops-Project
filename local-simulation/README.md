# Local Simulation & Drift Remediation Suite
## Akash Choudhary (12301625) - INT333 Capstone

This folder runs the full capstone stack locally with Docker Compose: two real
Puppet agent nodes, Nagios Core, an authenticated Nagios proxy, the project
portal and the operations API that drives the live demonstration.

### Quick start

```bash
cd local-simulation
docker compose up -d --build
```

First build takes a few minutes (it installs Puppet 8 on Ubuntu 24.04).
Validate the Puppet code before starting (same checks as CI):
```bash
./validate.sh
```

### Production-minded features

- **CI validation** — `.github/workflows/validate.yml` runs `puppet parser validate`,
  ERB syntax checks and `docker compose config` on every push/PR. `validate.sh`
  runs the same checks locally.
- **Autosign allow-list** — the Puppet Server no longer uses `autosign = true`.
  `puppet-master/autosign.sh` reads each incoming CSR and signs **only**
  `agent1.devops.local` and `agent2.devops.local`. Unknown nodes stay in the
  pending queue: `docker exec akash_puppet_master puppetserver ca list --all`.
- **Alert routing** — `nagios/conf.d/alerts.cfg` sends Nagios state changes to
  the operations webhook (`/api/alerts/ingest`). Replace `notify-webhook` with
  an email or Slack command for production.
- **Persistent reporting** — the `ops-data` volume keeps events, alerts and a
  one-per-minute status snapshot as JSONL files. They survive restarts and are
  shown in the *History & reporting* panel (`/api/history`, `/api/alerts`).
- **Persisted CA** — `puppet-ca` holds the Puppet Server CA so recreating the
  master does not invalidate agent certificates.

### Endpoints

| URL | Purpose |
| --- | --- |
| http://localhost:8080 | Project Control Center (portal / main frame) |
| http://localhost:8080/#ops | Live Operations Console (drives the demo) |
| http://localhost:8081 | Puppet Agent 1 rendered status page |
| http://localhost:8086 | Puppet Agent 2 rendered status page |
| http://localhost:8082 | Nagios Core directly (`nagiosadmin` / `akash12301625`) |
| http://localhost:8083/nagios/ | Nagios through the auto-auth proxy |
| https://localhost:8140/status/v1/simple | Puppet Server status (self-signed TLS) |
| http://localhost:8080/api/status | Operations API status JSON |

### Containers

| Container | Role |
| --- | --- |
| `akash_portal` | nginx portal + `/api/` reverse proxy |
| `akash_ops` | Python operations API (docker CLI, Puppet, Nagios checks) |
| `akash_puppet_master` | Puppet Server 7 on `:8140` — compiles and signs catalogs over TLS |
| `akash_agent_1` | Ubuntu 24.04 + Puppet 8 agent + nginx + sshd + NRPE |
| `akash_agent_2` | Second managed node with the same catalog |
| `akash_nagios` | Nagios Core 4.5 with checks mounted from `../nagios/conf.d` |
| `akash_nagios_proxy` | Injects credentials so the dashboard opens without a login prompt |

### What is actually running

- **Puppet Server:** the `puppet-master` container serves signed catalogs on TLS
  `:8140`. Agents can fetch with `puppet agent -t --server puppet`.
- **Puppet catalog:** `puppet apply` compiles `puppet/manifests/site.pp` and enforces
  the `nginx_server`, `ssh_hardening` and `nrpe_monitoring` modules on both agents.
- **Nagios:** 18 real service checks (HTTP, PING, SSH, NRPE load/disk/nginx process).
  Checks run every minute; the console can force an immediate check.
- **Operations API:** runs `puppet apply` or `puppet agent -t`, injects drift (stops a
  daemon, tampers a managed file), compiles the live catalog, forces Nagios checks and
  executes the TC-01 → TC-05 fault-injection suite.

### Demo flow (TC-01 → TC-05)

1. **TC-01** — `puppet apply` exits 0/2 and reports the catalog applied.
2. **TC-02** — HTTP 200 on agent1 with the Puppet-managed marker in the page.
3. **TC-03** — nginx is killed, Nagios marks HTTP **CRITICAL**.
4. **TC-04** — `puppet apply` restarts nginx; HTTP returns to 200.
5. **TC-05** — forced Nagios check returns HTTP to **OK**.

Run it from the console (`Run TC-01 → TC-05 suite`) or with `curl`:

```bash
curl -s -X POST http://localhost:8080/api/tests/run -H 'Content-Type: application/json' -d '{}'
```

### Operations API

| Method | Path | Action |
| --- | --- | --- |
| GET | `/api/health` | liveness probe |
| GET | `/api/status` | agents, containers, Puppet run summary, Nagios services |
| GET | `/api/catalog?node=agent1.devops.local` | compiled catalog + managed resources |
| GET | `/api/compliance` | `puppet apply --noop` dry run for both nodes |
| GET | `/api/events` | recent operations timeline |
| GET | `/api/history` | persisted suite/drift/remediation/snapshot counts |
| GET | `/api/alerts` | Nagios notifications received by the webhook |
| GET | `/api/alerts/ingest?type=…&host=…` | webhook used by the Nagios notify command |
| POST | `/api/puppet/apply` | run the real catalog on agent1 |
| POST | `/api/puppet/agent` | `{"node":"agent1.devops.local"}` — fetch catalog from master :8140 |
| POST | `/api/sabotage` | `{"action":"stop_nginx"\|"tamper_page"\|"stop_nrpe"\|"stop_ssh"}` |
| POST | `/api/checks` | force fresh Nagios checks |
| POST | `/api/tests/run` | run TC-01 → TC-05 |
| POST | `/api/reset` | restart services and re-apply the catalog |

### Useful commands

```bash
# master-agent run (TLS :8140)
docker exec akash_agent_1 /opt/puppetlabs/bin/puppet agent -t \
  --server puppet --certname agent1.devops.local

# apply the catalog manually
docker exec akash_agent_1 /opt/puppetlabs/bin/puppet apply \
  --modulepath=/etc/puppetlabs/code/modules \
  --detailed-exitcodes /etc/puppetlabs/code/manifests/site.pp

# compile and inspect a node catalog
docker exec akash_agent_1 /opt/puppetlabs/bin/puppet catalog compile \
  --modulepath=/etc/puppetlabs/code/modules agent1.devops.local --environment production

# validate Nagios object definitions
docker exec akash_nagios /opt/nagios/bin/nagios -v /opt/nagios/etc/nagios.cfg
```