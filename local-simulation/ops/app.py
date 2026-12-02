#!/usr/bin/env python3
"""INT333 operations API.

Runs inside the Docker stack and drives the demo:
  - real `puppet apply` catalog runs on the agent containers
  - drift injection (stop a daemon / tamper a managed file)
  - live Nagios checks via check_http / check_nrpe and status.dat
  - the TC-01..TC-05 fault-injection suite

Only the local Docker socket is used; no host paths are read.
"""
import json
import os
import re
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

AGENT1 = "akash_agent_1"
AGENT2 = "akash_agent_2"
NAGIOS = "akash_nagios"

PUPPET = ["docker", "exec", AGENT1, "/opt/puppetlabs/bin/puppet", "apply",
          "--modulepath=/etc/puppetlabs/code/modules",
          "--detailed-exitcodes",
          "/etc/puppetlabs/code/manifests/site.pp"]

PUPPET_SUMMARY = "/opt/puppetlabs/puppet/public/last_run_summary.yaml"

# Persistent ops data (named volume ops-data), so history survives restarts.
DATA_DIR = "/data"
EVENTS_FILE = os.path.join(DATA_DIR, "events.jsonl")
HISTORY_FILE = os.path.join(DATA_DIR, "history.jsonl")
ALERTS_FILE = os.path.join(DATA_DIR, "alerts.jsonl")

LOCK = threading.Lock()
FILE_LOCK = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def append_line(path, payload):
    """Append one JSON record to a persistent JSONL file."""
    try:
        with FILE_LOCK:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload) + "\n")
    except OSError:
        pass  # history is best-effort; the demo must keep working


def read_lines(path, limit=50):
    try:
        with FILE_LOCK:
            with open(path, "r", encoding="utf-8") as fh:
                rows = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        return []
    return list(reversed(rows))[:limit]


def load_events():
    return read_lines(EVENTS_FILE, 80)


EVENTS = deque(load_events(), maxlen=80)


def event(kind, message):
    item = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "kind": kind,
        "message": message,
    }
    EVENTS.appendleft(item)
    append_line(EVENTS_FILE, {**item, "timestamp": now_iso()})


def record_history(kind, **fields):
    append_line(HISTORY_FILE, {"timestamp": now_iso(), "kind": kind, **fields})


def run(cmd, timeout=90):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "command timed out"
    except FileNotFoundError as exc:
        return 127, str(exc)


def dock(*args, timeout=90):
    return run(["docker", *args], timeout=timeout)


def agent_exec(container, shell_cmd, timeout=60):
    return dock("exec", container, "sh", "-c", shell_cmd, timeout=timeout)


def http_probe(host, timeout=6):
    code, out = run(["curl", "-s", "-o", "/dev/null",
                     "-w", "%{http_code} %{time_total}",
                     "--max-time", str(timeout), f"http://{host}/"], timeout=timeout + 4)
    try:
        status, secs = out.split()[:2]
        return {"code": int(status), "ms": round(float(secs) * 1000)}
    except Exception:
        return {"code": 0, "ms": 0}


def fetch_body(host, timeout=6):
    code, out = run(["curl", "-s", "--max-time", str(timeout), f"http://{host}/"],
                    timeout=timeout + 4)
    return code, out


def master_probe():
    code, out = run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}",
                     "--max-time", "5", "https://puppet:8140/status/v1/simple"],
                    timeout=9)
    status = (out or "").strip()
    return {"ok": status == "200", "code": status, "url": "https://puppet:8140"}


def nrpe_probe(host, command):
    code, out = dock("exec", NAGIOS, "/opt/nagios/libexec/check_nrpe",
                     "-H", host, "-c", command, "-t", "8", timeout=20)
    state = {0: "OK", 1: "WARNING", 2: "CRITICAL", 3: "UNKNOWN"}.get(code, "UNKNOWN")
    return {"exit": code, "state": state, "output": out.strip().splitlines()[-1] if out.strip() else ""}


def nagios_status():
    code, text = dock("exec", NAGIOS, "cat", "/opt/nagios/var/status.dat", timeout=30)
    services = []
    if code != 0:
        return services
    for block in re.findall(r"servicestatus \{(.*?)\n\s*\}", text, re.S):
        fields = {}
        for line in block.strip().splitlines():
            if "=" in line:
                key, val = line.split("=", 1)
                fields[key.strip()] = val.strip()
        if "host_name" not in fields:
            continue
        services.append({
            "host": fields.get("host_name", ""),
            "service": fields.get("service_description", ""),
            "state": int(fields.get("current_state", "3") or 3),
            "state_name": {0: "OK", 1: "WARNING", 2: "CRITICAL", 3: "UNKNOWN"}.get(
                int(fields.get("current_state", "3") or 3), "UNKNOWN"),
            "output": fields.get("plugin_output", ""),
            "last_check": int(fields.get("last_check", "0") or 0),
        })
    return services


def force_check(host, service):
    stamp = int(time.time())
    cmd = (f'echo "[{stamp}] SCHEDULE_FORCED_SVC_CHECK;{host};{service};{stamp}" '
           f'> /opt/nagios/var/rw/nagios.cmd')
    return dock("exec", NAGIOS, "sh", "-c", cmd, timeout=15)


def wait_for_state(host, service, wanted, timeout=25):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        for svc in nagios_status():
            if svc["host"] == host and svc["service"] == service:
                last = svc
                if svc["state_name"] == wanted:
                    return svc
        time.sleep(1)
    return last


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def clean_output(text):
    return ANSI_RE.sub("", text or "").strip()


def puppet_apply():
    started = time.time()
    code, out = run(PUPPET, timeout=180)
    return {
        "exit": code,
        "ok": code in (0, 2),
        "changed": code in (2, 6),
        "duration_ms": int((time.time() - started) * 1000),
        "output": clean_output(out)[-4000:],
    }


def _yaml_section(text, name):
    """Minimal reader for the two-level YAML in last_run_summary.yaml."""
    match = re.search(rf"^{name}:\n((?:  [^\n]*\n?)+)", text, re.M)
    if not match:
        return {}
    values = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, raw = line.strip().split(":", 1)
        raw = raw.strip()
        try:
            num = float(raw)
            values[key] = int(num) if num.is_integer() else round(num, 4)
        except ValueError:
            values[key] = raw
    return values


def puppet_agent_run(node):
    """Run a real `puppet agent -t` against the master over TLS :8140."""
    certname = "agent2.devops.local" if "agent2" in node else "agent1.devops.local"
    container = AGENT2 if "agent2" in node else AGENT1
    started = time.time()
    code, out = run(["docker", "exec", container, "/opt/puppetlabs/bin/puppet", "agent",
                     "-t", "--server", "puppet", "--certname", certname], timeout=240)
    return {
        "exit": code,
        "ok": code in (0, 2),
        "node": certname,
        "master": "https://puppet:8140",
        "duration_ms": int((time.time() - started) * 1000),
        "output": clean_output(out)[-4000:],
    }


def puppet_last_run():
    code, out = dock("exec", AGENT1, "cat", PUPPET_SUMMARY, timeout=15)
    if code != 0:
        return {"epoch": 0, "age_seconds": None, "resources": {}, "run_seconds": None}
    resources = _yaml_section(out, "resources")
    timing = _yaml_section(out, "time")
    epoch = int(timing.get("last_run", 0) or 0)
    return {
        "epoch": epoch,
        "age_seconds": int(time.time() - epoch) if epoch else None,
        "resources": resources,
        "run_seconds": timing.get("total"),
    }


def catalog_summary(host="agent1.devops.local"):
    """Compile the real catalog for a node and summarise its resources."""
    code, out = dock(
        "exec", AGENT1, "/opt/puppetlabs/bin/puppet", "catalog", "compile",
        "--modulepath=/etc/puppetlabs/code/modules", host,
        "--environment", "production", timeout=90,
    )
    start = out.find("{")
    if code != 0 or start < 0:
        return {"ok": False, "error": out.strip()[-1200:]}
    try:
        catalog = json.loads(out[start:])
    except Exception as exc:
        return {"ok": False, "error": f"could not parse catalog: {exc}"}
    resources = catalog.get("resources", [])
    managed = [
        {"type": r.get("type"), "title": r.get("title")}
        for r in resources
        if r.get("type") in ("File", "Package", "Service", "Exec", "User", "Group")
    ]
    counts = {}
    for res in resources:
        counts[res.get("type", "?")] = counts.get(res.get("type", "?"), 0) + 1
    return {
        "ok": True,
        "node": catalog.get("name", host),
        "version": catalog.get("version"),
        "environment": catalog.get("environment"),
        "total_resources": len(resources),
        "managed": managed,
        "counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
    }


def containers():
    names = ["akash_portal", "akash_ops", "akash_agent_1", "akash_agent_2",
             "akash_puppet_master", "akash_nagios", "akash_nagios_proxy"]
    code, out = dock("inspect", "--format",
                     "{{.Name}}|{{.State.Status}}|{{.State.StartedAt}}", *names, timeout=30)
    rows = []
    for line in out.strip().splitlines():
        parts = line.split("|")
        if len(parts) >= 2:
            rows.append({"name": parts[0].lstrip("/"), "state": parts[1],
                         "started": parts[2] if len(parts) > 2 else ""})
    return rows


def build_status():
    a1 = http_probe("agent1")
    a2 = http_probe("agent2")
    _, body = fetch_body("agent1")
    services = nagios_status()
    critical = [s for s in services if s["state"] == 2]
    last = puppet_last_run()
    return {
        "time": now_iso(),
        "containers": containers(),
        "agents": {
            "agent1": {
                "http": {**a1, "ok": a1["code"] == 200,
                         "managed_marker": "Puppet" in body or "Managed" in body},
                "nrpe": nrpe_probe("agent1", "check_load"),
            },
            "agent2": {
                "http": {**a2, "ok": a2["code"] == 200},
                "nrpe": nrpe_probe("agent2", "check_load"),
            },
        },
        "puppet": {"last": last, "catalog": "manifests/site.pp",
                   "modules": ["nginx_server", "ssh_hardening", "nrpe_monitoring"]},
        "master": master_probe(),
        "nagios": {
            "services": services,
            "ok": len([s for s in services if s["state"] == 0]),
            "critical": len(critical),
            "critical_names": [f'{s["host"]}/{s["service"]}' for s in critical],
        },
        "drift": bool(critical) or a1["code"] != 200,
    }


def snapshot():
    """One minute-level report row — lightweight alternative to PuppetDB."""
    try:
        status = build_status()
        record_history(
            "snapshot",
            ok=status["nagios"]["ok"],
            critical=status["nagios"]["critical"],
            services=len(status["nagios"]["services"]),
            drift=status["drift"],
            master=status["master"]["ok"],
            agent1=status["agents"]["agent1"]["http"]["ok"],
            agent2=status["agents"]["agent2"]["http"]["ok"],
        )
    except Exception as exc:
        record_history("snapshot_error", error=str(exc))


def snapshot_loop():
    while True:
        time.sleep(60)
        snapshot()


def compliance_check(node):
    container = AGENT2 if node.startswith("agent2") else AGENT1
    cmd = ["docker", "exec", container, "/opt/puppetlabs/bin/puppet", "apply",
           "--noop", "--modulepath=/etc/puppetlabs/code/modules",
           "/etc/puppetlabs/code/manifests/site.pp"]
    code, out = run(cmd, timeout=180)
    changes = []
    for line in out.splitlines():
        clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if "(noop)" in clean or "Would have triggered" in clean:
            changes.append(clean)
    return {
        "node": node,
        "compliant": not changes,
        "exit": code,
        "changes": changes[:8],
        "change_count": len(changes),
    }


# --------------------------------------------------------------------------
# Demo actions
# --------------------------------------------------------------------------
def action_sabotage(kind):
    if kind == "stop_nginx":
        code, out = agent_exec(AGENT1, "pkill -TERM -x nginx >/dev/null 2>&1; true")
        event("sabotage", "Stopped nginx on agent1 (drift injected)")
    elif kind == "tamper_page":
        code, out = agent_exec(AGENT1,
                               'printf "\\n<!-- UNAUTHORIZED CHANGE -->" >> /var/www/html/index.html')
        event("sabotage", "Appended unauthorized content to /var/www/html/index.html")
    elif kind == "stop_nrpe":
        code, out = agent_exec(AGENT1, "service nagios-nrpe-server stop >/dev/null 2>&1; pkill -x nrpe >/dev/null 2>&1; true")
        event("sabotage", "Stopped NRPE daemon on agent1")
    elif kind == "stop_ssh":
        code, out = agent_exec(AGENT1, "service ssh stop >/dev/null 2>&1; pkill -x sshd >/dev/null 2>&1; true")
        event("sabotage", "Stopped sshd on agent1")
    else:
        return {"ok": False, "error": f"unknown sabotage: {kind}"}
    record_history("drift", action=kind, node="agent1.devops.local")
    return {"ok": True, "output": (out or "").strip()[-1500:]}


def action_checks():
    for host in ("agent1", "agent2"):
        for svc in ("HTTP", "PING", "NRPE Load", "NRPE Disk", "SSH"):
            force_check(host, svc)
    event("nagios", "Forced fresh Nagios checks for both agents")
    return {"ok": True}


def run_suite():
    results = []

    def record(tc, title, passed, detail, started):
        results.append({
            "id": tc, "title": title, "pass": bool(passed),
            "detail": detail, "ms": int((time.time() - started) * 1000),
        })

    started = time.time()
    apply = puppet_apply()
    record("TC-01", "Catalog apply on managed node", apply["ok"],
           f'puppet apply exit={apply["exit"]} ({apply["duration_ms"]} ms)',
           started)

    started = time.time()
    probe = http_probe("agent1")
    _, body = fetch_body("agent1")
    marked = "Puppet" in body or "Managed" in body
    record("TC-02", "Managed web page served", probe["code"] == 200 and marked,
           f"HTTP {probe['code']}, managed marker={'yes' if marked else 'no'}", started)

    started = time.time()
    action_sabotage("stop_nginx")
    time.sleep(1)
    probe = http_probe("agent1")
    force_check("agent1", "HTTP")
    svc = wait_for_state("agent1", "HTTP", "CRITICAL", timeout=25)
    record("TC-03", "Outage detected as CRITICAL",
           probe["code"] != 200 and svc and svc["state_name"] == "CRITICAL",
           f'HTTP {probe["code"]}, Nagios={svc["state_name"] if svc else "n/a"}', started)

    started = time.time()
    apply = puppet_apply()
    probe = http_probe("agent1")
    record("TC-04", "Puppet restores drifted service", apply["ok"] and probe["code"] == 200,
           f'puppet apply exit={apply["exit"]}, HTTP {probe["code"]}', started)

    started = time.time()
    force_check("agent1", "HTTP")
    svc = wait_for_state("agent1", "HTTP", "OK", timeout=25)
    record("TC-05", "Nagios returns to OK", bool(svc and svc["state_name"] == "OK"),
           f'Nagios={svc["state_name"] if svc else "n/a"}', started)

    passed = sum(r["pass"] for r in results)
    event("suite", f'Chaos suite finished: {passed}/5 passed')
    record_history("suite", passed=passed, total=5)
    return {"results": results, "passed": passed, "total": 5}


def history_summary(limit=40):
    rows = read_lines(HISTORY_FILE, limit)
    counts = {}
    for row in rows:
        counts[row.get("kind", "?")] = counts.get(row.get("kind", "?"), 0) + 1
    return {
        "entries": rows,
        "counts": counts,
        "total": len(rows),
        "files": [os.path.basename(p) for p in (EVENTS_FILE, HISTORY_FILE, ALERTS_FILE)
                  if os.path.exists(p)],
    }


def ingest_alert(params):
    item = {
        "timestamp": now_iso(),
        "type": params.get("type", [""])[0],
        "host": params.get("host", [""])[0],
        "service": params.get("service", [""])[0],
        "state": params.get("state", [""])[0],
        "output": params.get("output", [""])[0],
    }
    append_line(ALERTS_FILE, item)
    event("alert", f'{item["type"]} · {item["host"]}/{item["service"]} '
                   f'→ {item["state"]}')
    record_history("alert", host=item["host"], service=item["service"],
                   state=item["state"])
    return item


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send({}, 204)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/health":
                self._send({"ok": True, "time": now_iso()})
            elif path == "/api/status":
                self._send(build_status())
            elif path == "/api/catalog":
                node = "agent1.devops.local"
                for part in parsed.query.split("&"):
                    if part.startswith("node="):
                        node = part.split("=", 1)[1] or node
                self._send(catalog_summary(node))
            elif path == "/api/compliance":
                self._send({
                    "nodes": [
                        compliance_check("agent1.devops.local"),
                        compliance_check("agent2.devops.local"),
                    ],
                    "time": now_iso(),
                })
            elif path == "/api/events":
                self._send({"events": list(EVENTS)})
            elif path == "/api/history":
                self._send(history_summary())
            elif path == "/api/alerts":
                self._send({"alerts": read_lines(ALERTS_FILE, 50)})
            elif path == "/api/alerts/ingest":
                self._send({"ok": True, "alert": ingest_alert(parse_qs(parsed.query))})
            else:
                self._send({"error": "not found"}, 404)
        except Exception as exc:  # keep the API alive for the demo
            self._send({"error": str(exc)}, 500)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode() or "{}")
        except Exception:
            body = {}

        if not LOCK.acquire(blocking=False):
            self._send({"error": "another demo action is running"}, 409)
            return
        try:
            if path == "/api/puppet/apply":
                result = puppet_apply()
                event("puppet", f'puppet apply finished: exit {result["exit"]}')
                record_history("remediation", exit=result["exit"], node="agent1.devops.local")
                self._send(result)
            elif path == "/api/puppet/agent":
                node = body.get("node", "agent1.devops.local")
                result = puppet_agent_run(node)
                event("puppet", f'puppet agent -t {result["node"]} → master :8140 (exit {result["exit"]})')
                self._send(result)
            elif path == "/api/sabotage":
                self._send(action_sabotage(body.get("action", "")))
            elif path == "/api/checks":
                self._send(action_checks())
            elif path == "/api/tests/run":
                self._send(run_suite())
            elif path == "/api/reset":
                agent_exec(AGENT1, "service ssh start; service nagios-nrpe-server start; service nginx start")
                result = puppet_apply()
                event("reset", "Environment reset and catalog re-applied")
                record_history("reset", exit=result["exit"])
                self._send(result)
            else:
                self._send({"error": "not found"}, 404)
        except Exception as exc:
            self._send({"error": str(exc)}, 500)
        finally:
            LOCK.release()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    os.makedirs(DATA_DIR, exist_ok=True)
    event("system", "Operations API started")
    threading.Thread(target=snapshot_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8085), Handler).serve_forever()
