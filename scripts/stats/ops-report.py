#!/usr/bin/env python3
"""다른 VPS 에 두는 읽기 전용 상태 보고기. /usr/local/bin/ops-report 로 설치한다.

개발 서버의 ops.py 가 전용 SSH 키로 접속하면 이 스크립트만 실행된다(authorized_keys 의 restrict,command=).
자원(디스크·메모리·부하·가동 시간)과 컨테이너 상태를 JSON 한 줄로 출력하고 끝난다. 표준 라이브러리만 쓴다.
"""
import json, os, re, shutil, subprocess, datetime

DAY = 86400


def host():
    du = shutil.disk_usage("/")
    mem = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":", 1)
        mem[k] = int(v.split()[0])
    load = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
    up = float(open("/proc/uptime").read().split()[0])
    return {
        "disk_used": du.used, "disk_total": du.total,
        "mem_used": (mem["MemTotal"] - mem["MemAvailable"]) * 1024, "mem_total": mem["MemTotal"] * 1024,
        "load": load, "cpus": os.cpu_count() or 1, "uptime_days": round(up / DAY, 1),
    }


def containers():
    try:
        ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True, text=True, timeout=20).stdout.split()
        if not ids:
            return []
        fmt = '{{json .Name}} {{json .State.Status}} {{if .State.Health}}{{json .State.Health.Status}}{{else}}""{{end}} {{.RestartCount}} {{json .State.StartedAt}} {{json .Config.Image}} {{.State.ExitCode}}'
        rows = subprocess.run(["docker", "inspect", "-f", fmt, *ids], capture_output=True, text=True, timeout=20).stdout.splitlines()
    except Exception:
        return []
    out = []
    for row in rows:
        m = re.match(r'"/?([^"]+)" "([^"]*)" "([^"]*)" (\d+) "([^"]*)" "([^"]*)" (-?\d+)', row)
        if not m:
            continue
        name, state, health, restarts, started, image, code = m.groups()
        try:
            started_ts = datetime.datetime.fromisoformat(started[:26].rstrip("Z") + "+00:00").timestamp()
        except Exception:
            started_ts = None
        out.append({"name": name, "state": state, "health": health, "restarts": int(restarts), "started": started_ts, "image": image, "exit_code": int(code)})
    return sorted(out, key=lambda c: c["name"])


print(json.dumps({"host": host(), "containers": containers()}, separators=(",", ":")))
