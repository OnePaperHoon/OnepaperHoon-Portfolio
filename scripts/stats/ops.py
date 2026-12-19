#!/usr/bin/env python3
"""서버 한 대에 올린 서비스들의 운영 상태를 모아 /opt/stats/work/ops.json 으로 쓴다. 5분마다 cron.

- 서비스마다 공개 주소 점검(상태 코드·응답 시간·내용), TLS 만료일, 최근 24시간 Caddy 로그(요청·5xx·p95), 컨테이너 상태
- 서버 디스크·메모리·부하, 정기 작업(백업·수집·통계)이 제때 돌았는지
- FeedLine DB 에서 수집 실패 소스, 24시간 저장 글, AI 분석 스위치, 알림 설정 여부
- 점검 이력은 ops-history.jsonl 에 7일치만 남겨 가동률을 계산한다

render.py 가 이 파일을 읽어 /_stats/ 맨 위 "운영" 섹션을 그린다. 표준 라이브러리만 쓴다.
"""
import json, os, re, socket, ssl, sqlite3, subprocess, shutil, time, glob, datetime, urllib.request

WORK = "/opt/stats/work"
LOGS = "/var/lib/docker/volumes/knowmesh_caddy-logs/_data"
OUT = f"{WORK}/ops.json"
HISTORY = f"{WORK}/ops-history.jsonl"
UA = "onepaperhoon-ops/1.0 (+https://onepaperhoon.com/_stats/)"
FEEDLINE_DB = "/opt/feedline/data/feedline.sqlite"
NOW = time.time()
DAY = 86400


def feedline_content(body):
    d = json.loads(body)
    ok, total = d.get("sourceCount"), d.get("totalSourceCount")
    if not isinstance(ok, int) or not isinstance(total, int):
        return "warn", "응답 형식이 바뀜"
    return ("ok" if ok == total else "warn"), f"소스 {ok}/{total} 정상"


def sobok_content(body):
    d = json.loads(body)
    lag = d.get("lag") or {}
    obs = lag.get("obs_h")
    if d.get("ok") is not True or not isinstance(obs, (int, float)):
        return "warn", "헬스 응답 이상"
    text = f"관측 {obs:.1f}시간 전 · 예보 {lag.get('fcst_h', 0):.1f}시간 전"
    return ("warn" if lag.get("stale") else "ok"), text


SERVICES = [
    {"id": "onepaperhoon", "name": "onepaperhoon.com", "kind": "포트폴리오 · Astro 정적", "url": "https://onepaperhoon.com/", "host": "onepaperhoon.com", "log": "onepaperhoon.com.log", "deploy": "/srv/sites/onepaperhoon.com/index.html"},
    {"id": "rouletteside", "name": "rouletteside.com", "kind": "정적 사이트", "url": "https://rouletteside.com/", "host": "rouletteside.com", "log": "rouletteside.com.log", "deploy": "/srv/sites/rouletteside.com/index.html"},
    {"id": "psychicdollop", "name": "psychicdollop.com", "kind": "정적 사이트", "url": "https://psychicdollop.com/", "host": "psychicdollop.com", "log": "psychicdollop.com.log", "deploy": "/srv/sites/psychicdollop.com/index.html"},
    {"id": "feedline", "name": "FeedLine", "kind": "Next.js · 수집 cron", "url": "https://feedline.kr/api/public-status", "home": "https://feedline.kr/", "host": "feedline.kr", "log": "feedline.kr.log", "containers": ["feedline-web-1", "feedline-cron-1"], "content": feedline_content},
    {"id": "sobok", "name": "소복", "kind": "FastAPI · 기상 수집", "url": "https://sobok.onepaperhoon.com/api/health", "home": "https://sobok.onepaperhoon.com/", "host": "sobok.onepaperhoon.com", "log": "sobok.onepaperhoon.com.log", "containers": ["sobok-web-1"], "content": sobok_content},
    {"id": "knowmesh", "name": "Knowmesh", "kind": "Next.js · Postgres · Caddy", "url": "https://knowmesh.wiki/", "host": "knowmesh.wiki", "log": "access.log", "containers": ["knowmesh-web-1", "knowmesh-postgres-1", "knowmesh-caddy-1"]},
]


def worst(*levels):
    order = {"ok": 0, "warn": 1, "down": 2}
    return max(levels or ["ok"], key=lambda l: order[l])


def check_http(svc):
    started = time.time()
    req = urllib.request.Request(svc["url"], headers={"User-Agent": UA, "Accept": "application/json, text/html"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            body = res.read(2_000_000)
            code = res.status
    except urllib.error.HTTPError as e:
        return {"level": "down", "code": e.code, "ms": round((time.time() - started) * 1000), "note": f"HTTP {e.code}"}
    except Exception as e:  # 타임아웃, DNS, 연결 거부
        return {"level": "down", "code": 0, "ms": round((time.time() - started) * 1000), "note": type(e).__name__}
    ms = round((time.time() - started) * 1000)
    level, note = "ok", f"HTTP {code}"
    if svc.get("content"):
        try:
            level, note = svc["content"](body)
        except Exception:
            level, note = "warn", "응답을 읽지 못함"
    if level == "ok" and ms > 3000:
        level, note = "warn", f"{note} · 느림"
    return {"level": level, "code": code, "ms": ms, "note": note}


def tls_days(host):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as s:
                cert = s.getpeercert()
        return round((ssl.cert_time_to_seconds(cert["notAfter"]) - NOW) / DAY)
    except Exception:
        return None


def lines_since(path, since):
    """JSON 로그를 끝에서부터 읽어 since 이후 줄만 돌려준다 (큰 파일 전체를 읽지 않게)."""
    if not os.path.exists(path):
        return None
    out, buf = [], b""
    with open(path, "rb") as f:
        f.seek(0, 2)
        pos = f.tell()
        while pos > 0:
            step = min(1 << 20, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            parts = buf.split(b"\n")
            buf = parts[0]
            done = False
            for raw in reversed(parts[1:]):
                if not raw.strip():
                    continue
                m = re.search(rb'"ts":([0-9.]+)', raw)
                if m and float(m.group(1)) < since:
                    done = True
                    break
                out.append(raw)
            if done:
                break
    return out


def log_stats(svc):
    lines = lines_since(f"{LOGS}/{svc['log']}", NOW - DAY)
    if lines is None:
        return None
    total = s5 = s4 = 0
    durations, errors = [], {}
    for raw in lines:
        try:
            e = json.loads(raw)
        except Exception:
            continue
        req = e.get("request") or {}
        if req.get("host") not in (svc["host"], "www." + svc["host"]):
            continue
        if UA.split("/")[0] in json.dumps(req.get("headers", {}).get("User-Agent", [])):
            continue  # 이 점검기 자신
        total += 1
        status = e.get("status", 0)
        if status >= 500:
            s5 += 1
            key = f"{status} {req.get('method', '')} {req.get('uri', '').split('?')[0][:80]}"
            errors[key] = errors.get(key, 0) + 1
        elif status >= 400:
            s4 += 1
        if isinstance(e.get("duration"), (int, float)):
            durations.append(e["duration"])
    durations.sort()
    p = lambda q: round(durations[min(len(durations) - 1, int(len(durations) * q))] * 1000) if durations else None
    top = sorted(errors.items(), key=lambda kv: -kv[1])[:3]
    return {"requests": total, "s5": s5, "s4": s4, "p50": p(0.5), "p95": p(0.95), "errors": top}


def containers():
    try:
        ids = subprocess.run(["docker", "ps", "-aq"], capture_output=True, text=True, timeout=20).stdout.split()
        if not ids:
            return {}
        fmt = '{{json .Name}} {{json .State.Status}} {{if .State.Health}}{{json .State.Health.Status}}{{else}}""{{end}} {{.RestartCount}} {{json .State.StartedAt}} {{json .Config.Image}}'
        rows = subprocess.run(["docker", "inspect", "-f", fmt, *ids], capture_output=True, text=True, timeout=20).stdout.splitlines()
    except Exception:
        return {}
    out = {}
    for row in rows:
        m = re.match(r'"/?([^"]+)" "([^"]*)" "([^"]*)" (\d+) "([^"]*)" "([^"]*)"', row)
        if not m:
            continue
        name, state, health, restarts, started, image = m.groups()
        try:
            started_ts = datetime.datetime.fromisoformat(started[:26].rstrip("Z") + "+00:00").timestamp()
        except Exception:
            started_ts = None
        out[name] = {"state": state, "health": health, "restarts": int(restarts), "started": started_ts, "image": image}
    return out


def host_stats():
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


def newest(pattern):
    files = glob.glob(pattern)
    return max((os.path.getmtime(f) for f in files), default=None)


def feedline_db():
    if not os.path.exists(FEEDLINE_DB):
        return None
    try:
        db = sqlite3.connect(f"file:{FEEDLINE_DB}?mode=ro", uri=True, timeout=5)
        q = lambda sql, *a: db.execute(sql, a).fetchall()
        since = datetime.datetime.fromtimestamp(NOW - DAY, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        active = q("select count(*) from sources where active=1 and rss_url is not null")[0][0]
        failing = q("select name, consecutive_failures, last_success_at from sources where active=1 and consecutive_failures>0 order by consecutive_failures desc")
        last_err = {r[0]: r[1] for r in q("select s.name, (select message from collection_errors e where e.source_id=s.id order by occurred_at desc limit 1) from sources s where s.active=1 and s.consecutive_failures>0")}
        inserted = q("select count(*) from articles where collected_at > ?", since)[0][0]
        last_run = q("select max(finished_at) from collection_runs")[0][0]
        ai = q("select value from app_settings where key='ai_disabled'")
        # extractive(규칙 기반 요약)는 외부 API 를 부르지 않는다. 그 밖의 provider 만 과금 호출로 센다.
        ai_calls = q("select count(*) from article_analyses where created_at > ? and provider != 'extractive'", since)[0][0]
        db.close()
    except Exception as e:
        return {"error": type(e).__name__}
    webhook = ""
    try:
        webhook = subprocess.run(["docker", "exec", "feedline-cron-1", "printenv", "FEEDLINE_DISCORD_WEBHOOK_URL"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        pass
    to_ts = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None
    return {
        "active": active,
        "failing": [{"name": n, "count": c, "since": to_ts(s), "error": last_err.get(n)} for n, c, s in failing],
        "inserted_24h": inserted,
        "ai_calls_24h": ai_calls,
        "last_run": to_ts(last_run),
        "ai_disabled": (ai[0][0] == "1") if ai else None,
        # 값은 절대 내보내지 않고 "있다/없다"만
        "alerts_configured": bool(re.match(r"^https://(discord|discordapp)\.com/api/webhooks/\d+/", webhook)),
    }


def jobs(feed):
    """정기 작업이 기대한 주기 안에 돌았는지. (이름, 마지막 실행, 허용 간격 초, 설명)"""
    rows = [
        ("Knowmesh DB 백업", newest("/opt/knowmesh/backups/*.dump"), 26 * 3600, "매일 18:17 pg_dump"),
        ("방문 통계 집계", newest(f"{WORK}/all.json"), 2 * 3600, "매시 :07 goaccess"),
        ("Knowmesh 일일 점검", newest("/opt/knowmesh/data/daily/*.txt"), 26 * 3600, "매일 00:00"),
    ]
    if feed and not feed.get("error"):
        rows.append(("FeedLine 수집", feed.get("last_run"), 45 * 60, "15분마다 cron 컨테이너"))
    rows.append(("FeedLine DB 백업", newest("/opt/feedline/backup/feedline.sqlite.*") or None, 26 * 3600, "자동 백업 없음 — 수동 사본만"))
    rows.append(("소복 데이터 백업", newest("/opt/sobok/backup/*") or None, 26 * 3600, "자동 백업 없음"))
    out = []
    for name, last, every, note in rows:
        if last is None:
            level = "warn"
        else:
            level = "ok" if NOW - last <= every else "warn"
        out.append({"name": name, "last": last, "every": every, "note": note, "level": level})
    return out


def history_update(results):
    entry = {"t": round(NOW), "s": {sid: [1 if r["level"] != "down" else 0, r["ms"]] for sid, r in results.items()}}
    keep = []
    if os.path.exists(HISTORY):
        for line in open(HISTORY, encoding="utf-8"):
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("t", 0) >= NOW - 7 * DAY:
                keep.append(row)
    keep.append(entry)
    tmp = HISTORY + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for row in keep:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    os.replace(tmp, HISTORY)
    return keep


def uptime(hist, sid, seconds):
    rows = [r["s"][sid][0] for r in hist if sid in r.get("s", {}) and r["t"] >= NOW - seconds]
    return round(sum(rows) / len(rows) * 100, 2) if rows else None


def main():
    os.makedirs(WORK, exist_ok=True)
    boxes = containers()
    feed = feedline_db()
    checks = {s["id"]: check_http(s) for s in SERVICES}
    hist = history_update(checks)
    services = []
    for s in SERVICES:
        chk = checks[s["id"]]
        logs = log_stats(s)
        tls = tls_days(s["host"])
        cons = [{"name": n, **boxes[n]} if n in boxes else {"name": n, "state": "missing", "health": "", "restarts": 0, "started": None, "image": ""} for n in s.get("containers", [])]
        issues = []
        if chk["level"] == "down":
            issues.append(("down", f"공개 주소 응답 없음 ({chk['note']})"))
        elif chk["level"] == "warn" and not (s["id"] == "feedline" and feed and feed.get("failing")):
            # FeedLine 의 "소스 n/m 정상"은 아래 "수집 실패 소스"와 같은 이야기라 한 번만 띄운다
            issues.append(("warn", chk["note"]))
        if tls is not None and tls < 14:
            issues.append(("warn" if tls >= 3 else "down", f"TLS 인증서 {tls}일 남음"))
        for c in cons:
            if c["state"] != "running":
                issues.append(("down", f"컨테이너 {c['name']} {c['state']}"))
            elif c["health"] == "unhealthy":
                issues.append(("warn", f"컨테이너 {c['name']} unhealthy"))
        if logs and logs["requests"] >= 50 and logs["s5"] / logs["requests"] > 0.01:
            issues.append(("warn", f"24시간 5xx {logs['s5']}건 ({logs['s5'] / logs['requests'] * 100:.1f}%)"))
        if s["id"] == "feedline" and feed and not feed.get("error"):
            if feed["failing"]:
                issues.append(("warn", f"수집 실패 소스 {len(feed['failing'])}개"))
            if not feed["alerts_configured"]:
                issues.append(("warn", "Discord 운영 알림 꺼짐 (웹후크 미설정)"))
            if feed["last_run"] and NOW - feed["last_run"] > 45 * 60:
                issues.append(("down", "수집 cron 45분 넘게 멈춤"))
        deploy = os.path.getmtime(s["deploy"]) if s.get("deploy") and os.path.exists(s["deploy"]) else None
        if deploy is None and cons:
            started = [c["started"] for c in cons if c.get("started")]
            deploy = max(started) if started else None
        services.append({
            "id": s["id"], "name": s["name"], "kind": s["kind"], "url": s.get("home", s["url"]),
            "level": worst(*[lvl for lvl, _ in issues]) if issues else "ok",
            "check": chk, "tls_days": tls, "logs": logs, "containers": cons, "deploy": deploy,
            "issues": [{"level": l, "text": t} for l, t in issues],
            "uptime_24h": uptime(hist, s["id"], DAY), "uptime_7d": uptime(hist, s["id"], 7 * DAY),
            "spark": [[r["t"], *r["s"][s["id"]]] for r in hist if s["id"] in r.get("s", {}) and r["t"] >= NOW - DAY],
        })
    host = host_stats()
    job_rows = jobs(feed)
    host_issues = []
    if host["disk_used"] / host["disk_total"] > 0.85:
        host_issues.append({"level": "warn", "text": f"디스크 {host['disk_used'] / host['disk_total'] * 100:.0f}% 사용"})
    if host["mem_used"] / host["mem_total"] > 0.9:
        host_issues.append({"level": "warn", "text": "메모리 90% 넘게 사용"})
    if host["load"][1] > host["cpus"] * 1.5:
        host_issues.append({"level": "warn", "text": f"5분 부하 {host['load'][1]:.1f} (코어 {host['cpus']}개)"})
    doc = {"generated": NOW, "services": services, "host": host, "host_issues": host_issues, "jobs": job_rows, "feedline": feed}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(tmp, OUT)
    bad = [s["name"] for s in services if s["level"] != "ok"]
    print(f"ops {datetime.datetime.now().isoformat(timespec='seconds')}: {len(services)} services, needs attention: {', '.join(bad) or 'none'}")


if __name__ == "__main__":
    main()
