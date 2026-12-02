# Project Execution & Demonstration Guide
## Akash Choudhary (Registration No: 12301625 | Roll No: 11)
### Course: INT333 – DevOps Advance Configuration Management

---

## Quick Links
- **Project Control Center (main frame):** [http://localhost:8080](http://localhost:8080)
- **Live Operations Console:** [http://localhost:8080/#ops](http://localhost:8080/#ops)
- **Word Final Report:** [`final_report/FINAL_PROJECT_REPORT.docx`](final_report/FINAL_PROJECT_REPORT.docx)
- **PDF Final Report:** [`final_report/FINAL_PROJECT_REPORT.pdf`](final_report/FINAL_PROJECT_REPORT.pdf)
- **Interactive Slides:** [`presentation/index.html`](presentation/index.html)
- **Puppet Manifests & Modules:** [`puppet/`](puppet/)
- **Local Simulation:** [`local-simulation/`](local-simulation/)

---

## Prerequisites

- Docker Desktop (with Docker Compose v2)
- A browser
- First run needs internet access to pull the Ubuntu/Puppet packages

---

## How to Run the Project Locally

1. Open a terminal in `local-simulation/`:
   ```bash
   cd local-simulation
   docker compose up -d --build
   ```
2. Wait for the two Puppet agents to finish their first catalog run (about 20 s):
   ```bash
   docker ps --filter name=akash_
   ```
3. Open the **Project Control Center**:
   - [http://localhost:8080](http://localhost:8080)

### Endpoints

| URL | What it shows |
| --- | --- |
| http://localhost:8080 | Portal / main frame with sidebar navigation |
| http://localhost:8080/#ops | Operations Console (run the live demo here) |
| http://localhost:8081 | Agent 1 page rendered by Puppet |
| http://localhost:8086 | Agent 2 page rendered by Puppet |
| http://localhost:8082 | Nagios Core (`nagiosadmin` / `akash12301625`) |
| http://localhost:8083/nagios/ | Nagios through the auto-auth proxy |
| https://localhost:8140/status/v1/simple | Puppet Server status (self-signed TLS) |

---

## Live Demonstration Script (≈5 minutes)

### 1. Show the main frame
Open `http://localhost:8080` and point out the sidebar: **Overview**,
**Operations Console**, **Agent Status**, **Nagios Dashboard**, and the deliverables.

### 2. Show a Puppet-managed node
Click **Agent Status** → `agent1.devops.local` page. Point out the node facts,
the three managed classes and the “managed by Puppet” marker. The same page is
served on `:8086` for `agent2.devops.local`.

### 3. Show the catalog
In the Operations Console, the **Puppet catalog** panel runs
`puppet catalog compile` live and lists every resource (packages, files,
services) the catalog enforces. Switch between agent1 and agent2.

### 4. Prove master-agent TLS
Under **Master-agent run · TLS :8140**, click `puppet agent · agent1`. The agent
requests a signed catalog from `https://puppet:8140`, applies it and exits 0/2.
The **Puppet master** tile shows green. Repeat for agent2.

### 5. Run the closed loop
Click **Run TC-01 → TC-05 suite** in the console. It executes:

| Test | Action | Expected |
| --- | --- | --- |
| TC-01 | `puppet apply` | catalog applied, exit 0/2 |
| TC-02 | HTTP probe of agent1 | 200 + Puppet marker |
| TC-03 | kill nginx, force Nagios check | HTTP service **CRITICAL** |
| TC-04 | re-run `puppet apply` | nginx restarted, HTTP 200 |
| TC-05 | force Nagios check | HTTP service **OK** |

The console shows **5/5 passed**, the suite progress bar reaches 100 % and the
event log records each step.

### 6. Manual drift (optional, high impact)
- Click **Stop nginx** under *Inject drift* — the drift banner appears and the
  Nagios table turns **CRITICAL**.
- Click **Run Puppet apply (remediate)** — nginx restarts and the banner clears.
- Click **Tamper page** then **Run Puppet apply** to show file-content enforcement.

### 7. Correlate with Nagios
Click **Nagios Dashboard** and show the **Services** view: 18 checks across
agent1, agent2 and the Nagios host, all green after remediation.

---

## Manual Commands

```bash
# master-agent run over TLS
docker exec akash_agent_1 /opt/puppetlabs/bin/puppet agent -t \
  --server puppet --certname agent1.devops.local

# apply the catalog on agent1
docker exec akash_agent_1 /opt/puppetlabs/bin/puppet apply \
  --modulepath=/etc/puppetlabs/code/modules \
  --detailed-exitcodes /etc/puppetlabs/code/manifests/site.pp

# run the five-test suite from the CLI
curl -s -X POST http://localhost:8080/api/tests/run \
  -H 'Content-Type: application/json' -d '{}'

# inject drift
curl -s -X POST http://localhost:8080/api/sabotage \
  -H 'Content-Type: application/json' -d '{"action":"stop_nginx"}'

# remediate
curl -s -X POST http://localhost:8080/api/puppet/apply \
  -H 'Content-Type: application/json' -d '{}'

# stop the stack
cd local-simulation
docker compose down
```

---

## Production-minded features (bonus marks)

1. **CI validation** — `.github/workflows/validate.yml` checks Puppet syntax,
   ERB templates and Compose config on every push; `local-simulation/validate.sh`
   does the same locally.
2. **Autosign allow-list** — `puppet-master/autosign.sh` signs only the two
   declared agents. Show a rejected unknown CSR:
   ```bash
   docker exec akash_puppet_master puppetserver ca list --all
   ```
3. **Alert routing** — stop nginx; within a minute a real Nagios PROBLEM
   notification appears under *Alert routing* in the console via the webhook.
4. **Persistent reporting** — *History & reporting* shows suite runs, drift
   events, remediations and one-minute snapshots stored in the `ops-data`
   volume; restart `akash_ops` and the data is still there.
5. **Persisted CA** — the `puppet-ca` volume keeps the master's CA across
   container recreation.

## Talking Points for the Viva

- **Idempotence:** the second `puppet apply` reports no changes because the node
  already matches the declared state.
- **Drift remediation:** killing nginx is corrected by the same catalog — no
  manual commands.
- **Closed loop:** Nagios detects the outage, Puppet restores the service, Nagios
  verifies recovery.
- **Separation of concerns:** `nginx_server`, `ssh_hardening` and
  `nrpe_monitoring` are independent modules combined in `site.pp`.
- **Security baseline:** the SSH module enforces key-only login, limited auth
  attempts and forwarding disabled.
- **Operations API:** the console does not fake data — it runs real
  `puppet apply` / `check_nrpe` / `check_http` commands against the containers.