#!/usr/bin/env python3
"""goaccess JSON(합산 1개 + 사이트별 N개) → 한국어 한 장 대시보드 HTML.
사용: render.py <out.html> <combined.json> <domain>=<json> [<domain>=<json> ...]
"""
import json, sys, html, datetime, re
# 취약점 탐색 봇이 두드리는 주소는 인기 페이지에서 뺀다
PROBE = re.compile(r"\.(php|asp|aspx|env|git|sql|bak|xml|txt)$|^/(wp-|wordpress|cgi-bin|vendor|\.|admin|phpmyadmin|xmlrpc)", re.I)

OUT = sys.argv[1]
# 스캐너가 보낸 깨진 주소가 goaccess JSON 에 UTF-8 이 아닌 바이트로 들어오기도 한다. 그 글자만 대체하고 읽는다.
combined = json.load(open(sys.argv[2], encoding="utf-8", errors="replace"))
sites = {}
for arg in sys.argv[3:]:
    domain, path = arg.split("=", 1)
    try:
        sites[domain] = json.load(open(path, encoding="utf-8", errors="replace"))
    except Exception:
        sites[domain] = None

KST = datetime.timezone(datetime.timedelta(hours=9))
now = datetime.datetime.now(KST)
today = now.strftime("%Y%m%d")
days = [(now - datetime.timedelta(days=i)).strftime("%Y%m%d") for i in range(29, -1, -1)]
d7 = set(days[-7:])
OWN = set(sites.keys()) | {"www." + d for d in sites}

def panel(data, name):
    return (data or {}).get(name, {}).get("data", []) or []

def daily(data):
    """날짜 → (방문자, 페이지뷰)"""
    out = {}
    for row in panel(data, "visitors"):
        out[row["data"]] = (row["visitors"]["count"], row["hits"]["count"])
    return out

def sums(dm, keys):
    v = sum(dm.get(k, (0, 0))[0] for k in keys)
    h = sum(dm.get(k, (0, 0))[1] for k in keys)
    return v, h

def esc(s):
    return html.escape(str(s))

def fmt(n):
    return f"{n:,}"

def merge(rows):
    """goaccess 는 같은 주소도 메서드·프로토콜(HTTP/1.1, HTTP/3)별로 나눠 준다. 주소 기준으로 합친다."""
    out = {}
    for r in rows:
        key = r["data"]
        if key not in out:
            out[key] = {"data": key, "hits": {"count": 0}, "visitors": {"count": 0}}
        out[key]["hits"]["count"] += r["hits"]["count"]
        out[key]["visitors"]["count"] += r["visitors"]["count"]
    return sorted(out.values(), key=lambda r: (-r["visitors"]["count"], -r["hits"]["count"]))

def bar_rows(rows, label_fn, max_items=8, unit="명"):
    rows = merge(rows)[:max_items]
    if not rows:
        return '<p class="empty">아직 기록이 없습니다.</p>'
    top = max(r["visitors"]["count"] for r in rows) or 1
    out = ['<ol class="bars">']
    for r in rows:
        v = r["visitors"]["count"]
        out.append(
            f'<li><span class="bars__label" title="{esc(r["data"])}">{label_fn(r)}</span>'
            f'<span class="bars__track"><i style="width:{v / top * 100:.1f}%"></i></span>'
            f'<span class="bars__num">{fmt(v)}<small>{unit}</small></span></li>'
        )
    out.append("</ol>")
    return "".join(out)

# ---- 운영 (ops.py 가 5분마다 쓰는 ops.json). 없으면 이 섹션은 건너뛴다.
import os
OPS_PATH = os.path.join(os.path.dirname(os.path.abspath(sys.argv[2])), "ops.json")
try:
    ops = json.load(open(OPS_PATH, encoding="utf-8"))
except Exception:
    ops = None

LEVEL_KO = {"ok": "정상", "warn": "확인 필요", "down": "장애"}

def ago(ts):
    if not ts:
        return "기록 없음"
    sec = max(0, now.timestamp() - ts)
    if sec < 90:
        return "방금"
    if sec < 3600:
        return f"{int(sec // 60)}분 전"
    if sec < 86400 * 2:
        return f"{int(sec // 3600)}시간 전"
    return f"{int(sec // 86400)}일 전"

def when(ts):
    return datetime.datetime.fromtimestamp(ts, KST).strftime("%m/%d %H:%M") if ts else "—"

def pct(v):
    return "—" if v is None else (f"{v:.0f}%" if v >= 99.995 or v == 0 else f"{v:.2f}%")

def gb(n):
    return f"{n / 1024 ** 3:.1f}GB"

def strip(spark):
    """최근 24시간을 5분 칸 288개로. 칸마다 그 시각 점검 결과."""
    slots = [None] * 288
    start = now.timestamp() - 86400
    for t, up, ms in spark:
        i = int((t - start) // 300)
        if 0 <= i < 288:
            slots[i] = (up, ms, t)
    out = ['<svg class="strip" viewBox="0 0 864 26" preserveAspectRatio="none" role="img" aria-label="최근 24시간 5분 점검">']
    for i, slot in enumerate(slots):
        if slot is None:
            cls, tip = "is-none", "기록 없음"
        else:
            cls = "is-up" if slot[0] else "is-down"
            tip = f"{when(slot[2])} · {'응답' if slot[0] else '응답 없음'} · {slot[1]}ms"
        out.append(f'<rect class="{cls}" x="{i * 3}" y="0" width="2.2" height="26"><title>{tip}</title></rect>')
    out.append("</svg>")
    return "".join(out)

def svc_card(s):
    logs = s.get("logs") or {}
    chk = s["check"]
    facts = [
        ("가동률 24시간", pct(s.get("uptime_24h"))),
        ("가동률 7일", pct(s.get("uptime_7d"))),
        ("요청 24시간", fmt(logs["requests"]) if logs else "로그 없음"),
        ("5xx 24시간", (f'{fmt(logs["s5"])}건' if logs else "—")),
        ("응답 p95", (f'{logs["p95"]}ms' if logs and logs.get("p95") is not None else "—")),
        ("인증서", (f'{s["tls_days"]}일 남음' if s.get("tls_days") is not None else "확인 실패")),
        ("배포·재시작", ago(s.get("deploy"))),
        ("점검 응답", f'{chk["ms"]}ms'),
    ]
    issues = "".join(f'<li class="is-{esc(i["level"])}">{esc(i["text"])}</li>' for i in s.get("issues", []))
    errs = "".join(f"<li><code>{esc(k)}</code> × {v}</li>" for k, v in (logs.get("errors") or []))
    cons = " · ".join(
        f'<span class="con con--{"ok" if (c["state"] == "running" and c.get("health") != "unhealthy") or (c["state"] == "exited" and c.get("exit_code") == 0) else "bad"}" title="{esc(c.get("image", ""))} · 재시작 {c.get("restarts", 0)}회 · 시작 {when(c.get("started"))}">{esc(c["name"])}</span>'
        for c in s.get("containers", [])
    )
    return f"""<article class="paper svc svc--{esc(s['level'])}">
 <p class="paper__label">{esc(s['kind'])}<small>{LEVEL_KO[s['level']]}</small></p>
 <h3 class="paper__title"><a href="{esc(s['url'])}" target="_blank" rel="noreferrer">{esc(s['name'])}</a></h3>
 <p class="svc__note">{esc(chk['note'])}</p>
 {strip(s.get('spark', []))}
 <dl class="svc__facts">{"".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in facts)}</dl>
 {f'<ul class="svc__issues">{issues}</ul>' if issues else ''}
 {f'<ul class="svc__errs">{errs}</ul>' if errs else ''}
 {f'<p class="svc__cons">{cons}</p>' if cons else ''}
</article>"""

def meter(label, used, total, sub):
    ratio = used / total if total else 0
    return f'<li><span class="meter__label">{label}</span><span class="bars__track"><i style="width:{ratio * 100:.1f}%"></i></span><span class="meter__num">{ratio * 100:.0f}%<small>{sub}</small></span></li>'

def con_list(cons):
    return " · ".join(
        f'<span class="con con--{"ok" if (c["state"] == "running" and c.get("health") != "unhealthy") or (c["state"] == "exited" and c.get("exit_code") == 0) else "bad"}" title="{esc(c.get("image", ""))} · 재시작 {c.get("restarts", 0)}회 · 시작 {when(c.get("started"))}">{esc(c["name"])}</span>'
        for c in cons
    )

def vps_card(v):
    h = v.get("host")
    site = v.get("site")
    local = v["id"] == "vps:dev"
    if h:
        load_sub = "{:.2f} · 코어 {}".format(h["load"][1], h["cpus"])
        meters = (
            '<ol class="bars meters">'
            + meter("디스크", h["disk_used"], h["disk_total"], gb(h["disk_used"]) + " / " + gb(h["disk_total"]))
            + meter("메모리", h["mem_used"], h["mem_total"], gb(h["mem_used"]) + " / " + gb(h["mem_total"]))
            + meter("부하 5분", h["load"][1], h["cpus"], load_sub)
            + "</ol>"
        )
    else:
        meters = '<p class="empty">자원 보고를 받지 못했습니다.</p>'
    facts = [("지역", v["region"]), ("가동", f'{h["uptime_days"]}일' if h else "—")]
    if not local:
        facts += [("닿음 24시간", pct(v.get("uptime_24h"))), ("닿음 7일", pct(v.get("uptime_7d")))]
    if site:
        facts += [("사이트 응답", f'{site["ms"]}ms' if site["level"] != "down" else site["note"]), ("인증서", f'{site["tls_days"]}일 남음' if site.get("tls_days") is not None else "확인 실패")]
    issues = "".join(f'<li class="is-{esc(i["level"])}">{esc(i["text"])}</li>' for i in v.get("issues", []))
    cons = con_list(v.get("containers", []))
    return f"""<article class="paper svc svc--{esc(v['level'])}">
 <p class="paper__label">Contabo VPS · {esc(v['vmi'])}<small>{LEVEL_KO[v['level']]}</small></p>
 <h3 class="paper__title">{f'<a href="{esc(v["url"])}" target="_blank" rel="noreferrer">{esc(v["name"])}</a>' if v.get("url") else esc(v["name"])}</h3>
 <p class="svc__note">{esc(v['ip'])} · {esc(v['roles'])}</p>
 {'' if local else strip(v.get('spark', []))}
 {meters}
 <dl class="svc__facts">{"".join(f"<div><dt>{esc(k)}</dt><dd>{esc(x)}</dd></div>" for k, x in facts)}</dl>
 {f'<ul class="svc__issues">{issues}</ul>' if issues else ''}
 {f'<p class="svc__cons">{cons}</p>' if cons else ''}
</article>"""

def contabo_card(c):
    items = c.get("items", [])
    rows = "".join(
        f'<li class="{"is-ours" if x["ours"] else "is-other"}"><p class="notice__meta"><b>{esc(x["kind_ko"])}</b> · {esc(when(x["ts"]))} · {"도쿄·전 지역" if x["ours"] else "다른 지역"}</p>'
        f'<a href="https://contabo-status.com/#{esc(x["id"])}" target="_blank" rel="noreferrer">{esc(x["title"])}</a><p class="notice__sum">{esc(x["summary"])}</p></li>'
        for x in items
    ) or '<li><p class="notice__sum">올라온 공지가 없습니다.</p></li>'
    state = f'읽기 실패 ({esc(c["error"])}) · 지난 결과' if c.get("error") else f'{ago(c.get("fetched"))} 확인'
    return f"""<section class="paper paper--wide notices">
 <p class="paper__label">contabo-status.com<small>{state}</small></p>
 <h3 class="paper__title">Contabo 공지</h3>
 <p class="svc__note">장애·점검 공지. 도쿄나 전 지역에 걸린 것만 진하게, 맨 위 알림에도 올립니다.</p>
 <ul class="notice-list">{rows}</ul>
</section>"""

ops_html = ""
ops_head = ""
if ops:
    services = ops.get("services", [])
    vps = ops.get("vps", [])
    contabo = ops.get("contabo")
    issues = [(s["name"], i) for s in services for i in s.get("issues", [])]
    issues += [("서버", i) for i in ops.get("host_issues", [])]
    issues += [(v["name"], i) for v in vps for i in v.get("issues", [])]
    issues += [("Contabo", i) for i in (contabo or {}).get("issues", [])]
    issues += [("정기 작업", {"level": j["level"], "text": f'{j["name"]} — {ago(j["last"]) if j["last"] else j["note"]}'}) for j in ops.get("jobs", []) if j["level"] != "ok"]
    issues.sort(key=lambda x: {"down": 0, "warn": 1}.get(x[1]["level"], 2))
    downs = sum(1 for _, i in issues if i["level"] == "down")
    title = "모두 돌아가는 중." if not issues else (f"장애 {downs}건, 확인할 것 {len(issues) - downs}건." if downs else f"확인할 것 {len(issues)}건.")
    checked = datetime.datetime.fromtimestamp(ops["generated"], KST).strftime("%m월 %d일 %H:%M")
    alert_list = "".join(f'<li class="is-{esc(i["level"])}"><b>{esc(n)}</b><span>{esc(i["text"])}</span></li>' for n, i in issues)
    h = ops["host"]
    jobs_rows = "".join(
        f'<tr class="is-{esc(j["level"])}"><th>{esc(j["name"])}</th><td>{esc(ago(j["last"]))}</td><td>{esc(j["note"])}</td></tr>'
        for j in ops.get("jobs", [])
    )
    f = ops.get("feedline") or {}
    feed_html = ""
    if f and not f.get("error"):
        fail_rows = "".join(
            f'<li><b>{esc(x["name"])}</b><span>{fmt(x["count"])}회 연속 · {esc(x.get("error") or "")} · 마지막 성공 {esc(ago(x.get("since")))}</span></li>'
            for x in f.get("failing", [])
        ) or '<li class="is-ok"><span>실패 중인 소스 없음</span></li>'
        ai = "꺼짐" if f.get("ai_disabled") else ("켜짐" if f.get("ai_disabled") is False else "기본값(환경 변수)")
        feed_html = f"""<section class="paper">
   <p class="paper__label">FeedLine<small>수집 DB 직접 조회</small></p>
   <h3 class="paper__title">수집과 비용</h3>
   <dl class="svc__facts">
    <div><dt>활성 소스</dt><dd>{fmt(f.get("active", 0))}개</dd></div>
    <div><dt>24시간 저장 글</dt><dd>{fmt(f.get("inserted_24h", 0))}건</dd></div>
    <div><dt>마지막 수집</dt><dd>{esc(ago(f.get("last_run")))}</dd></div>
    <div><dt>외부 AI 호출 24시간</dt><dd>{fmt(f.get("ai_calls_24h", 0))}건</dd></div>
    <div><dt>AI 분석 스위치</dt><dd>{ai}</dd></div>
    <div><dt>Discord 운영 알림</dt><dd>{"켜짐" if f.get("alerts_configured") else "꺼짐"}</dd></div>
   </dl>
   <p class="svc__sub">연속 실패 중인 소스</p>
   <ul class="alerts alerts--plain">{fail_rows}</ul>
  </section>"""
    if vps:
        contabo_html = (
            '<section class="shell section"><div class="section__head"><h2>Contabo.</h2>'
            f"<p>VPS {len(vps)}대 · 막대 = 5분마다 SSH 포트에 닿았는지, 최근 24시간</p></div>"
            f'<div class="grid grid--svc">{"".join(vps_card(v) for v in vps)}</div>{contabo_card(contabo) if contabo else ""}</section>'
        )
        host_html = ""
    else:  # 예전 ops.json (VPS 목록 없음)
        contabo_html = ""
        host_html = (
            f'<section class="paper"><p class="paper__label">Host<small>코어 {h["cpus"]}개</small></p><h3 class="paper__title">자원</h3>'
            '<ol class="bars meters">'
            + meter("디스크", h["disk_used"], h["disk_total"], gb(h["disk_used"]) + " / " + gb(h["disk_total"]))
            + meter("메모리", h["mem_used"], h["mem_total"], gb(h["mem_used"]) + " / " + gb(h["mem_total"]))
            + "</ol></section>"
        )
    ops_head = f"""<p class="eyebrow eyebrow--accent">Ops · Contabo VPS {max(1, len(vps))}대, 서비스 {len(services)}개</p>
  <h1 class="headline" style="margin-top:14px">{esc(title)}</h1>
  <p class="lede">5분마다 공개 주소, 인증서, 컨테이너, 접근 로그, 서버 자원, 정기 작업을 점검하고 Contabo 공지를 확인합니다. 마지막 점검 {checked}.</p>
  {f'<ul class="alerts">{alert_list}</ul>' if issues else ''}"""
    ops_html = f"""<section class="shell section">
  <div class="section__head"><h2>서비스.</h2><p>막대 한 칸 = 5분 점검 한 번, 최근 24시간. 주황은 응답 없음</p></div>
  <div class="grid grid--svc">{"".join(svc_card(s) for s in services)}</div>
 </section>
 {contabo_html}
 <section class="shell section">
  <div class="section__head"><h2>정기 작업.</h2><p>개발 서버 cron · 컨테이너</p></div>
  <div class="grid">
   {host_html}
   <section class="paper paper--wide">
    <p class="paper__label">Jobs<small>허용 간격을 넘기면 주황</small></p>
    <h3 class="paper__title">정기 작업</h3>
    <table class="jobs"><tbody>{jobs_rows}</tbody></table>
   </section>
   {feed_html}
  </div>
 </section>"""

# ---- 합산 숫자
cd = daily(combined)
t_v, t_h = sums(cd, [today])
w_v, w_h = sums(cd, d7)
m_v, m_h = sums(cd, days)

# ---- 일별 그래프 (SVG)
W, H, PAD = 900, 180, 24
top = max([cd.get(k, (0, 0))[0] for k in days] + [1])
bw = (W - PAD * 2) / len(days)
svg = [f'<svg viewBox="0 0 {W} {H + 30}" class="chart" role="img" aria-label="최근 30일 일별 방문자">', f'<line x1="{PAD}" y1="{H}" x2="{W - PAD}" y2="{H}" />']
for i, k in enumerate(days):
    v = cd.get(k, (0, 0))[0]
    h = (H - PAD) * v / top
    x = PAD + i * bw
    cls = ' class="is-today"' if k == today else ""
    svg.append(f'<rect{cls} x="{x + 2:.1f}" y="{H - h:.1f}" width="{bw - 4:.1f}" height="{h:.1f}" rx="3"><title>{k[:4]}-{k[4:6]}-{k[6:]} · 방문자 {v}명 · 페이지뷰 {cd.get(k, (0, 0))[1]}</title></rect>')
    if v:
        svg.append(f'<text x="{x + bw / 2:.1f}" y="{H - h - 6:.1f}" text-anchor="middle" class="chart__val">{v}</text>')
    if i % 5 == 0 or k == today:
        svg.append(f'<text x="{x + bw / 2:.1f}" y="{H + 20}" text-anchor="middle" class="chart__day">{int(k[4:6])}/{int(k[6:])}</text>')
svg.append("</svg>")

# ---- 사이트별 표 + 인기 페이지
site_rows, site_pages = [], []
for domain, data in sites.items():
    dm = daily(data)
    tv, th = sums(dm, [today]); wv, wh = sums(dm, d7); mv, mh = sums(dm, days)
    site_rows.append(f"<tr><th><a href=\"https://{esc(domain)}\" target=\"_blank\" rel=\"noreferrer\">{esc(domain)}</a></th><td>{fmt(tv)}</td><td>{fmt(wv)}</td><td><b>{fmt(mv)}</b></td><td>{fmt(mh)}</td></tr>")
    pages = [r for r in panel(data, "requests") if r["data"] not in ("/robots.txt", "/sitemap-index.xml", "/sitemap-0.xml", "/rss.xml", "/favicon.svg") and not PROBE.search(r["data"])]
    site_pages.append(f'<section class="paper"><p class="paper__label">Pages<small>30일</small></p><h3 class="paper__title">{esc(domain)}</h3>{bar_rows(pages, lambda r: esc(r["data"]))}</section>')

# ---- 유입 경로 / 브라우저 / 기기
refs = [r for r in panel(combined, "referring_sites") if r["data"] not in OWN]
browsers = [r for r in panel(combined, "browsers") if r["data"] not in ("Others", "Crawlers", "Unknown")]
oses = [r for r in panel(combined, "os") if r["data"] not in ("Unknown", "Crawlers")]
os_label = {"Windows": "Windows", "macOS": "Mac", "iOS": "iPhone·iPad", "Android": "Android", "Linux": "Linux", "Chrome OS": "Chromebook"}

doc = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>운영 · 방문 — onepaperhoon</title><meta http-equiv="refresh" content="300">
<link rel="icon" type="image/svg+xml" href="https://onepaperhoon.com/favicon.svg">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Unbounded:wght@800;900&family=JetBrains+Mono:wght@400;500&display=swap">
<style>
/* onepaperhoon 종이 한 장 디자인 시스템과 같은 토큰 (src/styles/global.css) */
@font-face{{font-family:Pretendard;font-weight:500;font-display:swap;src:url(fonts/Pretendard-Medium.otf) format("opentype")}}
@font-face{{font-family:Pretendard;font-weight:800;font-display:swap;src:url(fonts/Pretendard-ExtraBold.otf) format("opentype")}}
:root{{/* 60·30·10 팔레트: Cappuccino Foam(바탕·종이) · Petrol Velvet(글자·막대·어두운 카드) · Flame Orange #FF5A1F(경고·강조만) */--cream:#EDE3D6;--cream-2:#E2D6C5;--paper:#F6F0E7;--ink:#24474F;--ink-2:#1B3940;--muted:#5F7479;--line:rgba(36,71,79,.14);--accent:#FF5A1F;--lilac:rgba(237,227,214,.72);--sky-top:#24474F;--sky-mid:#EDE3D6;--green:#FF5A1F;
--sans:"Pretendard Variable",Pretendard,-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",system-ui,sans-serif;--display:"Unbounded",var(--sans);--mono:"JetBrains Mono",ui-monospace,Consolas,monospace;--gutter:clamp(20px,5vw,72px);--radius:28px;--ease:cubic-bezier(.22,1,.36,1)}}
*,*::before,*::after{{box-sizing:border-box}}html{{-webkit-text-size-adjust:100%}}
body{{margin:0;background:var(--cream);color:var(--ink);font-family:var(--sans);font-size:17px;line-height:1.65;word-break:keep-all;-webkit-font-smoothing:antialiased}}
a{{color:inherit}}h1,h2,h3,p{{margin:0}}::selection{{background:var(--accent);color:#fff}}
.shell{{width:min(1200px,100% - var(--gutter)*2);margin-inline:auto}}
.site-header{{position:sticky;top:0;z-index:20;background:rgba(237,227,214,.88);backdrop-filter:blur(16px) saturate(1.4);-webkit-backdrop-filter:blur(16px) saturate(1.4)}}
.site-header__inner{{display:flex;align-items:center;justify-content:space-between;height:84px}}
.brand{{display:inline-flex;align-items:center;gap:10px;font-family:var(--display);font-size:.95rem;font-weight:800;letter-spacing:-.04em;text-decoration:none}}
.brand__sheet{{width:17px;height:23px;border-radius:2px;background:currentColor;clip-path:polygon(0 0,62% 0,100% 28%,100% 100%,0 100%)}}
.site-nav{{display:flex;gap:clamp(14px,2.6vw,30px);font-size:.95rem;font-weight:700}}.site-nav a{{text-decoration:none;opacity:.78}}.site-nav a:hover,.site-nav a[aria-current]{{opacity:1;text-decoration:underline;text-underline-offset:6px;text-decoration-thickness:2px}}
.eyebrow{{font-size:.78rem;font-weight:800;letter-spacing:.2em;text-transform:uppercase}}.eyebrow--accent{{color:var(--accent)}}
.headline{{font-size:clamp(2.2rem,5.2vw,4.5rem);font-weight:800;letter-spacing:-.045em;line-height:1.08}}
.lede{{font-size:clamp(1.05rem,1.6vw,1.35rem);line-height:1.6;color:var(--muted)}}
.page-top{{padding:clamp(60px,9vw,110px) 0 clamp(40px,6vw,70px)}}.page-top .lede{{margin-top:18px;max-width:34em}}
.section{{padding:clamp(28px,4vw,56px) 0}}
.section__head{{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:8px 20px;margin-bottom:clamp(18px,2.6vw,30px)}}
.section__head h2{{font-size:clamp(1.5rem,3vw,2.3rem);font-weight:800;letter-spacing:-.04em;line-height:1.15}}.section__head p{{color:var(--muted);font-size:.95rem}}
.stats{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin-top:clamp(34px,5vw,60px)}}
.stat{{padding:6px clamp(14px,3vw,40px);text-align:center}}.stat+.stat{{border-left:1.5px solid rgba(36,71,79,.22)}}
.stat__value{{display:block;font-family:var(--display);font-size:clamp(2.4rem,5.4vw,4.2rem);font-weight:800;letter-spacing:-.06em;line-height:1}}
.stat__label{{display:block;margin-top:14px;font-size:1rem;font-weight:500}}.stat__sub{{display:block;margin-top:4px;color:var(--muted);font-size:.86rem}}
.cell{{position:relative;padding:clamp(26px,3vw,36px);border-radius:var(--radius);background:var(--ink);color:var(--cream);overflow:hidden}}
.cell__label{{color:var(--lilac);font-size:.78rem;font-weight:800;letter-spacing:.2em;text-transform:uppercase}}
.cell__title{{margin-top:12px;font-size:clamp(1.3rem,2.2vw,1.8rem);font-weight:400;letter-spacing:-.035em;line-height:1.26}}.cell__title strong{{font-weight:800}}
.chart{{display:block;width:100%;height:auto;margin-top:22px}}.chart rect{{fill:var(--sky-mid);opacity:.85}}.chart rect.is-today{{fill:var(--green)}}.chart__val{{font-size:12px;fill:rgba(255,255,255,.8);font-family:var(--mono)}}.chart__day{{font-size:12px;fill:rgba(255,255,255,.5);font-family:var(--mono)}}.chart line{{stroke:rgba(255,255,255,.14)}}
.facts{{width:100%;border-collapse:collapse;border-top:1.5px solid var(--ink)}}
.facts th,.facts td{{padding:16px 10px 16px 0;text-align:right;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}}
.facts th:first-child,.facts td:first-child{{text-align:left}}.facts thead th{{padding-top:18px;color:var(--muted);font-size:.78rem;font-weight:800;letter-spacing:.16em;text-transform:uppercase}}
.facts tbody th{{font-weight:800;font-size:1.05rem}}.facts tbody th a{{text-decoration:none}}.facts td b{{font-family:var(--display);font-size:1.15rem;letter-spacing:-.04em}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}}
.paper{{position:relative;padding:clamp(22px,2.6vw,32px);border-radius:6px;background:var(--paper);box-shadow:0 1px 0 var(--line),0 24px 50px -36px rgba(36,71,79,.45)}}
.paper::before{{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;background:linear-gradient(135deg,rgba(255,255,255,.35),transparent 40%)}}
.paper__label{{display:flex;align-items:center;gap:.6em;padding-bottom:12px;border-bottom:1px solid var(--line);font-size:.74rem;font-weight:800;letter-spacing:.18em;text-transform:uppercase}}
.paper__label::before{{content:"";width:7px;height:7px;border-radius:50%;background:var(--ink)}}.paper__label small{{margin-left:auto;color:var(--muted);font-weight:600;letter-spacing:0;text-transform:none;font-size:.78rem}}
.paper__title{{margin-top:16px;font-size:1.25rem;font-weight:800;letter-spacing:-.04em}}
.bars{{margin:16px 0 0;padding:0;list-style:none;display:grid;gap:9px}}.bars li{{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr) 68px;align-items:center;gap:10px;font-size:.92rem}}
.bars__label{{overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-family:var(--mono);font-size:.84rem}}.bars__track{{height:8px;border-radius:4px;background:var(--cream-2);overflow:hidden}}.bars__track i{{display:block;height:100%;background:var(--ink);border-radius:4px}}
.bars__num{{text-align:right;font-family:var(--display);font-weight:800;font-size:.95rem;letter-spacing:-.04em}}.bars__num small{{margin-left:3px;color:var(--muted);font-family:var(--sans);font-weight:500;font-size:.78rem}}
.empty{{margin:16px 0 0;color:var(--muted);font-size:.92rem}}
.foot{{padding:clamp(40px,6vw,80px) 0;color:var(--muted);font-size:.88rem}}.foot a{{text-decoration-color:var(--accent);text-decoration-thickness:2px;text-underline-offset:4px}}
@media(max-width:860px){{.stats{{grid-template-columns:repeat(2,minmax(0,1fr));row-gap:28px}}.stat:nth-child(3){{border-left:0}}.facts thead{{display:none}}.facts td b{{font-size:1rem}}}}
@media(max-width:560px){{.site-nav a:nth-child(n+3){{display:none}}}}
:root{{--ok:var(--ink);--warn:#F39A6E;--down:var(--accent)}}
.alerts{{margin:28px 0 0;padding:0;list-style:none;display:grid;gap:8px;max-width:820px}}
.alerts li{{display:grid;grid-template-columns:10px minmax(7em,max-content) minmax(0,1fr);align-items:baseline;gap:12px;padding:12px 16px;border-radius:14px;background:var(--paper);box-shadow:0 1px 0 var(--line)}}
.alerts li::before{{content:"";width:10px;height:10px;border-radius:50%;background:var(--warn);transform:translateY(1px)}}.alerts li.is-down::before{{background:var(--down)}}.alerts li.is-ok::before{{background:var(--ok)}}
.alerts li b{{font-weight:800}}.alerts li span{{color:var(--muted)}}.alerts--plain{{margin-top:10px}}.alerts--plain li{{grid-template-columns:10px minmax(0,1fr);background:var(--cream);box-shadow:none}}.alerts--plain li span{{display:block;font-size:.88rem}}.alerts--plain li b+span{{grid-column:2}}
.grid--svc{{grid-template-columns:repeat(auto-fit,minmax(340px,1fr))}}
.svc .paper__label::before{{background:var(--ok)}}.svc--warn .paper__label::before{{background:var(--warn)}}.svc--down .paper__label::before{{background:var(--down)}}
.svc--warn{{box-shadow:0 0 0 2px var(--warn),0 24px 50px -36px rgba(36,71,79,.45)}}.svc--down{{box-shadow:0 0 0 3px var(--down),0 24px 50px -36px rgba(36,71,79,.45)}}
.svc .paper__title a{{text-decoration:none}}.svc__note{{margin-top:4px;color:var(--muted);font-size:.92rem}}
.strip{{display:block;width:100%;height:26px;margin-top:16px}}.strip .is-up{{fill:var(--ink);opacity:.82}}.strip .is-down{{fill:var(--down)}}.strip .is-none{{fill:var(--cream-2)}}
.svc__facts{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px 14px;margin:18px 0 0}}.svc__facts dt{{color:var(--muted);font-size:.72rem;font-weight:700;letter-spacing:.02em}}.svc__facts dd{{margin:2px 0 0;font-weight:800;font-size:.98rem;letter-spacing:-.02em;font-variant-numeric:tabular-nums}}
.svc__issues,.svc__errs{{margin:16px 0 0;padding:12px 0 0;border-top:1px solid var(--line);list-style:none;display:grid;gap:6px;font-size:.9rem}}.svc__issues li::before{{content:"● ";color:var(--warn)}}.svc__issues li.is-down::before{{color:var(--down)}}
.svc__errs code{{font-family:var(--mono);font-size:.8rem}}.svc__cons{{margin-top:14px;font-family:var(--mono);font-size:.76rem;color:var(--muted)}}.con::before{{content:"● ";color:var(--ok)}}.con--bad::before{{color:var(--down)}}
.svc__sub{{margin-top:20px;font-size:.78rem;font-weight:800;letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}}
.meters li{{grid-template-columns:5.5em minmax(0,1fr) 128px}}.meter__label{{font-weight:700;font-size:.9rem}}.meter__num{{text-align:right;font-family:var(--display);font-weight:800;font-size:.95rem;letter-spacing:-.04em}}.meter__num small{{display:block;color:var(--muted);font-family:var(--sans);font-weight:500;font-size:.74rem;letter-spacing:0}}
.jobs{{width:100%;margin-top:12px;border-collapse:collapse;font-size:.9rem}}.jobs th,.jobs td{{padding:9px 8px 9px 0;border-bottom:1px solid var(--line);text-align:left;vertical-align:baseline}}.jobs th{{font-weight:800}}.jobs th::before{{content:"● ";color:var(--ok)}}.jobs tr.is-warn th::before{{color:var(--warn)}}.jobs td:nth-child(2){{white-space:nowrap;font-variant-numeric:tabular-nums}}.jobs td:last-child{{color:var(--muted);font-size:.84rem}}
.svc .meters{{margin-top:18px}}
.notices{{margin-top:14px}}.notice-list{{margin:14px 0 0;padding:0;list-style:none;display:grid;gap:0}}.notice-list li{{padding:14px 0;border-top:1px solid var(--line)}}
.notice-list a{{font-weight:800;letter-spacing:-.02em;text-decoration:none}}.notice-list a:hover{{text-decoration:underline}}.notice__meta{{font-size:.76rem;color:var(--muted)}}.notice__meta b{{color:var(--ink)}}
.notice-list li.is-ours .notice__meta b::before{{content:"● ";color:var(--warn)}}.notice-list li.is-other{{opacity:.55}}.notice__sum{{margin-top:4px;color:var(--muted);font-size:.86rem;line-height:1.55}}
.divider{{margin-top:clamp(30px,5vw,60px);padding-top:clamp(30px,5vw,60px);border-top:1.5px solid var(--ink)}}
@media(max-width:560px){{.svc__facts{{grid-template-columns:repeat(2,minmax(0,1fr))}}.grid--svc{{grid-template-columns:minmax(0,1fr)}}.alerts li{{grid-template-columns:10px minmax(0,1fr)}}.alerts li span{{grid-column:2}}}}
</style></head><body>
<header class="site-header"><div class="shell site-header__inner">
 <a class="brand" href="https://onepaperhoon.com/"><span class="brand__sheet" aria-hidden="true"></span><span>onepaperhoon</span></a>
 <nav class="site-nav" aria-label="주요 메뉴"><a href="https://onepaperhoon.com/#work">Work</a><a href="https://onepaperhoon.com/notes">Notes</a><a href="https://onepaperhoon.com/about">About</a><a href="#" aria-current="page">Ops</a></nav>
</div></header>
<main>
 {f'<section class="shell page-top">{ops_head}</section>' if ops else ''}
 {ops_html}
 <section class="shell {'section' if ops else 'page-top'}">
  <div class="{'divider' if ops else ''}">
  <p class="eyebrow eyebrow--accent">Stats · 세 사이트 합산</p>
  <{'h2' if ops else 'h1'} class="headline" style="margin-top:14px">숫자는 있는 그대로.</{'h2' if ops else 'h1'}>
  <p class="lede">onepaperhoon.com · rouletteside.com · psychicdollop.com 의 최근 30일. 매시간 갱신, 마지막 갱신 {now.strftime("%m월 %d일 %H:%M")}.</p>
  <div class="stats">
   <div class="stat"><span class="stat__value">{fmt(t_v)}</span><span class="stat__label">오늘 방문자</span><span class="stat__sub">페이지뷰 {fmt(t_h)}</span></div>
   <div class="stat"><span class="stat__value">{fmt(w_v)}</span><span class="stat__label">최근 7일</span><span class="stat__sub">페이지뷰 {fmt(w_h)}</span></div>
   <div class="stat"><span class="stat__value">{fmt(m_v)}</span><span class="stat__label">최근 30일</span><span class="stat__sub">페이지뷰 {fmt(m_h)}</span></div>
   <div class="stat"><span class="stat__value">{(m_v / max(1, len([k for k in days if k in cd]))):.1f}</span><span class="stat__label">하루 평균</span><span class="stat__sub">기록이 있는 날 기준</span></div>
  </div>
  </div>
 </section>

 <section class="shell section">
  <article class="cell">
   <p class="cell__label">Daily</p>
   <h2 class="cell__title">최근 30일, <strong>하루하루의 방문자.</strong> <span style="opacity:.6;font-size:.8em">주황 막대가 오늘</span></h2>
   {"".join(svg)}
  </article>
 </section>

 <section class="shell section">
  <div class="section__head"><h2>사이트별.</h2><p>방문자 = 같은 날 같은 IP·브라우저를 한 명으로</p></div>
  <table class="facts"><thead><tr><th>사이트</th><th>오늘</th><th>7일</th><th>30일 방문자</th><th>30일 페이지뷰</th></tr></thead><tbody>{"".join(site_rows)}</tbody></table>
 </section>

 <section class="shell section">
  <div class="section__head"><h2>많이 본 페이지.</h2><p>최근 30일 방문자 수 기준</p></div>
  <div class="grid">{"".join(site_pages)}</div>
 </section>

 <section class="shell section">
  <div class="section__head"><h2>어디서, 무엇으로 왔나.</h2><p>직접 입력·북마크는 유입 사이트에 잡히지 않습니다</p></div>
  <div class="grid">
   <section class="paper"><p class="paper__label">Referrers</p><h3 class="paper__title">유입 사이트</h3>{bar_rows(refs, lambda r: esc(r["data"]))}</section>
   <section class="paper"><p class="paper__label">Browsers</p><h3 class="paper__title">브라우저</h3>{bar_rows(browsers, lambda r: esc(r["data"]), 6)}</section>
   <section class="paper"><p class="paper__label">Devices</p><h3 class="paper__title">기기</h3>{bar_rows(oses, lambda r: esc(os_label.get(r["data"], r["data"])), 6)}</section>
  </div>
 </section>

 <footer class="shell foot">IP는 익명화해 저장하고 30일 뒤 지웁니다. 봇·크롤러·정적 파일 요청·이 페이지 자체는 집계에서 뺐습니다. 더 자세한 원본은 <a href="detail.html">goaccess 리포트</a>.</footer>
</main>
</body></html>"""
open(OUT, "w", encoding="utf-8").write(doc)
print(f"rendered {OUT}: today {t_v}/{t_h}, 30d {m_v}/{m_h}, ops {'yes' if ops else 'no'}")
