#!/usr/bin/env python3
"""biopaper — SCI/SCIE 논문 키워드 알림

PubMed에 새로 등록된 논문 중
  [필수 키워드] AND [주제 키워드 1개 이상]  이고  SCIE 저널(ISSN 목록)인 것만
  (solo 표시된 키워드는 필수 키워드 없이 단독으로도 검색)
텔레그램·이메일로 보냅니다.

설정(키워드·받는 메일·발송 시각 등)은 대시보드 '설정' 탭에서 바꾸며
docs/settings.enc 에 암호화되어 저장됩니다 (해독 키 = Secret SETTINGS_KEY).

사용:
  python3 paper.py auto           GitHub Actions가 1시간마다 실행 — 설정한 시각/방식에 맞으면 발송
  python3 paper.py daily          지금 바로 일일 알림 발송
  python3 paper.py run            새 논문이 있을 때만 발송
  python3 paper.py <명령> --dry    발송·기록 없이 미리보기
  python3 paper.py search 30      최근 30일 검색 결과 표시 (발송 없음)
  python3 paper.py test           알림 연결 시험 메시지
  python3 paper.py sample         최근 3건으로 실제 모양의 예시 알림 (초록 영문+한글 포함)
  python3 paper.py show           현재 설정 요약 보기

환경변수(.env 또는 GitHub Secrets):
  SETTINGS_KEY                    settings.enc 해독 키
  TG_TOKEN, TG_CHAT_ID            텔레그램
  SMTP_USER, SMTP_PASS            보내는 Gmail(앱 비밀번호)
  MAIL_TO                         설정에 받는 메일이 비어 있을 때의 기본 주소
  CONFIG_JSON                     settings.enc가 없을 때 쓰는 예비 키워드 조건
"""
import base64, hashlib, html, json, os, re, smtplib, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from email.mime.text import MIMEText

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
SETTINGS = os.path.join(HERE, "docs", "settings.enc")
SEEN = os.path.join(HERE, "data", "seen.json")
STATE = os.path.join(HERE, "data", "state.json")
ISSN = os.path.join(HERE, "docs", "scie_issn.txt")
EU = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
KST = timezone(timedelta(hours=9))
WEEK = "월화수목금토일"

DEFAULT_DELIVERY = {
    "mode": "daily",          # daily = 매일 정해진 시각 1회, instant = 새 논문 나오면 1시간 안에
    "hour": 8,                # 발송 시각 (한국시간 0~23)
    "days": [0, 1, 2, 3, 4, 5, 6],  # 발송 요일 (0=월 … 6=일)
    "send_empty": True,       # 새 논문이 없을 때도 '없음' 안내
    "email_on": True,
    "mail_to": [],            # 비어 있으면 Secret MAIL_TO 사용
    "telegram_on": True,
    "abstract": False,        # 알림에 초록 앞부분 포함
    "max_items": 30,          # 한 번에 보낼 최대 논문 수
}


def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


load_env()
E = lambda k: (os.environ.get(k) or "").strip()


# ---------------- 설정 ----------------
def load_settings():
    """settings.enc(대시보드에서 저장) → 없으면 CONFIG_JSON/config.json + 기본 발송 설정"""
    if E("SETTINGS_KEY") and os.path.exists(SETTINGS):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        enc = json.load(open(SETTINGS, encoding="utf-8"))
        key = base64.b64decode(E("SETTINGS_KEY"))
        s = json.loads(AESGCM(key).decrypt(base64.b64decode(enc["iv"]), base64.b64decode(enc["ct"]), None))
    else:
        cfg = json.loads(E("CONFIG_JSON")) if E("CONFIG_JSON") else json.load(open(CONFIG, encoding="utf-8"))
        s = {"config": cfg, "delivery": {}}
    s["delivery"] = {**DEFAULT_DELIVERY, **s.get("delivery", {})}
    return s


def key(pmid):
    # 공개 저장소에 논문 번호가 그대로 남지 않도록 해시로 기록
    return hashlib.sha256(("biopaper:" + pmid).encode()).hexdigest()[:16]


def jload(p, default):
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default


def jsave(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=0, ensure_ascii=False)


# ---------------- PubMed ----------------
def eutils(path, params, as_json=True):
    params = dict(params, tool="biopaper")
    if E("NCBI_API_KEY"):
        params["api_key"] = E("NCBI_API_KEY")
    data = urllib.parse.urlencode(params).encode()
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(EU + path, data, {"User-Agent": "biopaper/1.0"}), timeout=60) as r:
                b = r.read().decode("utf-8", "replace")
                return json.loads(b) if as_json else b
        except Exception:
            if i == 3:
                raise
            time.sleep(2 * (i + 1))
        finally:
            time.sleep(0.4)


def group_query(terms):
    return "(" + " OR ".join(f'"{t}"[tiab]' for t in terms) + ")"


def solo_mode(cfg):
    """단독 검색 키워드가 하나라도 있으면 True (없으면 기존 방식: 필수 AND 주제)"""
    return bool(cfg["required"].get("solo") or any(t.get("solo") for t in cfg["topics"]))


def build_query(cfg):
    q_req = group_query(cfg["required"]["terms"])
    if cfg["required"].get("mesh"):  # MeSH 색인도 포함
        q_req = q_req[:-1] + f' OR "{cfg["required"]["mesh"]}"[mh])'
    if solo_mode(cfg):
        parts = [q_req] if cfg["required"].get("solo") else []
        parts += [group_query(t["terms"]) if t.get("solo") else f"({q_req} AND {group_query(t['terms'])})"
                  for t in cfg["topics"] if t.get("terms")]
        return "(" + " OR ".join(parts) + ")"
    q_topic = "(" + " OR ".join(group_query(t["terms"]) for t in cfg["topics"] if t.get("terms")) + ")"
    return f"{q_req} AND {q_topic}"


def fetch(cfg, days):
    q = build_query(cfg)
    ids, start = [], 0
    while True:
        r = eutils("esearch.fcgi", {"db": "pubmed", "term": q, "retmode": "json", "retmax": 500,
                                    "retstart": start, "datetype": "edat", "reldate": days, "sort": "pub_date"})["esearchresult"]
        ids += r.get("idlist", [])
        start += 500
        if start >= int(r.get("count", 0)):
            break
    out = []
    for i in range(0, len(ids), 200):
        s = eutils("esummary.fcgi", {"db": "pubmed", "id": ",".join(ids[i:i + 200]), "retmode": "json"})["result"]
        out += [s[p] for p in ids[i:i + 200] if p in s]
    return out


def abstracts(pmids):
    """{pmid: (제목+초록+저자 키워드, 초록, MeSH 목록)}"""
    res = {}
    for i in range(0, len(pmids), 100):
        xml = eutils("efetch.fcgi", {"db": "pubmed", "id": ",".join(pmids[i:i + 100]), "retmode": "xml"}, as_json=False)
        for art in re.findall(r"<PubmedArticle>.*?</PubmedArticle>", xml, re.S):
            m = re.search(r"<PMID[^>]*>(\d+)</PMID>", art)
            if not m:
                continue
            t = " ".join(re.findall(r"<ArticleTitle[^>]*>(.*?)</ArticleTitle>", art, re.S))
            a = " ".join(re.findall(r"<AbstractText[^>]*>(.*?)</AbstractText>", art, re.S))
            clean = lambda x: html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x))).strip()
            kw = " ; ".join(re.findall(r"<Keyword\b[^>]*>(.*?)</Keyword>", art, re.S))
            mesh = [clean(x) for x in re.findall(r"<DescriptorName[^>]*>(.*?)</DescriptorName>", art, re.S)]
            res[m.group(1)] = (clean(t + " " + a + " ; " + kw), clean(a), mesh)
    return res


# ---------------- 판정 ----------------
def load_issn():
    return {l.strip().upper() for l in open(ISSN, encoding="utf-8") if l.strip() and not l.startswith("#")}


def norm(s):
    # PubMed처럼 하이픈과 공백을 같게 취급
    return re.sub(r"[\s\-\u2010-\u2013]+", " ", s.lower())


def matched_topics(cfg, text, mesh=()):
    t, r = norm(text), cfg["required"]
    has = lambda terms: any(norm(x) in t for x in terms)
    req = not solo_mode(cfg) or has(r["terms"]) or (r.get("mesh") in mesh)
    return ([r["name"]] if r.get("solo") and req else []) + [
        tp["name"] for tp in cfg["topics"] if (tp.get("solo") or req) and has(tp.get("terms", []))]


def pick(papers, n):
    """n건 초과 시 건수 많은 키워드가 나머지를 밀어내지 않도록 키워드별로 번갈아 고르고, 키워드끼리 모아 정렬"""
    groups = {}
    for p in papers:
        groups.setdefault(p["topics"][0], []).append(p)
    if len(papers) > n:
        kept, left = {g: [] for g in groups}, n
        for i in range(max(map(len, groups.values()))):
            for g, ps in groups.items():
                if i < len(ps) and left > 0:
                    kept[g].append(ps[i])
                    left -= 1
        groups = kept
    return [p for ps in groups.values() for p in ps]


def label(cfg):
    return "등록한 키워드" if solo_mode(cfg) else cfg["required"]["name"]


def select(cfg, days):
    scie = load_issn()
    docs = fetch(cfg, days)
    texts = abstracts([d["uid"] for d in docs]) if docs else {}
    out, skipped = [], 0
    for d in docs:
        if any(x in cfg.get("exclude_types", []) for x in d.get("pubtype", [])):
            continue
        issns = {x.upper() for x in (d.get("issn"), d.get("essn")) if x}
        if cfg.get("sci_only", True) and not issns & scie:
            skipped += 1
            continue
        full, ab, mesh = texts.get(d["uid"], (d.get("title", ""), "", []))
        doi = next((a["value"] for a in d.get("articleids", []) if a.get("idtype") == "doi"), "")
        au = [a["name"] for a in d.get("authors", [])]
        out.append({
            "pmid": d["uid"], "doi": doi, "abstract": ab,
            "title": re.sub(r"<[^>]+>", "", d.get("title", "")).strip(),
            "journal": d.get("fulljournalname") or d.get("source", ""),
            "authors": ", ".join(au[:3]) + (" et al." if len(au) > 3 else ""),
            "date": d.get("pubdate", ""), "topics": matched_topics(cfg, full, mesh) or ["(MeSH 색인)"],
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{d['uid']}/",
        })
    return out, len(docs), skipped


# ---------------- 발송 ----------------
_ko_cache = {}


def ko(text):
    """영문 → 한국어 (무료 번역 엔드포인트, 실패 시 빈 문자열 → 영문만 표시)"""
    if not text or text in _ko_cache:
        return _ko_cache.get(text, "")
    u = "https://clients5.google.com/translate_a/t?client=dict-chrome-ex&sl=en&tl=ko"
    for i in range(3):
        try:
            req = urllib.request.Request(u, urllib.parse.urlencode({"q": text}).encode(), {"User-Agent": "Mozilla/5.0"})
            d = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
            out = d[0] if isinstance(d, list) and d and isinstance(d[0], str) else ""
            if isinstance(d, list) and d and isinstance(d[0], list):
                out = d[0][0]
            _ko_cache[text] = out.strip()
            time.sleep(0.3)
            return _ko_cache[text]
        except Exception:
            time.sleep(1.5 * (i + 1))
    return ""


def snippet(a, limit=600):
    """문장 단위로 limit자 안쪽까지 자르기"""
    if len(a) <= limit:
        return a
    cut = a[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[:end + 1] if end > limit * 0.4 else cut.rsplit(" ", 1)[0]) + " …"


def fmt(p, cfg, with_abs):
    tags = ("" if solo_mode(cfg) else cfg["required"]["name"] + " + ") + ", ".join(p["topics"])
    s = (f"📄 {p['title']}\n"
         f"🏷 {tags}\n"
         f"📰 {p['journal']} ({p['date']})\n"
         f"👥 {p['authors']}\n"
         f"🔗 {p['url']}" + (f"\nDOI: {p['doi']}" if p["doi"] else ""))
    if with_abs and p["abstract"]:
        en = snippet(p["abstract"])
        s += f"\n📝 Abstract: {en}"
        k = ko(en)
        if k:
            s += f"\n📝 초록(번역): {k}"
    return s


def telegram(text):
    tok = E("TG_TOKEN")
    chats = [c.strip() for c in E("TG_CHAT_ID").split(",") if c.strip()]
    if not (tok and chats):
        return None
    ok = True
    for c in chats:
        for i in range(0, len(text), 3800):
            body = urllib.parse.urlencode({"chat_id": c, "text": text[i:i + 3800], "disable_web_page_preview": "true"}).encode()
            try:
                urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", body, timeout=30)
            except Exception as e:
                print("텔레그램 실패:", type(e).__name__)
                ok = False
                break
    print("텔레그램", "발송 완료" if ok else "일부 실패")
    return ok


def mail(subject, text, to):
    user, pw = E("SMTP_USER"), E("SMTP_PASS").replace(" ", "")
    if not (user and pw and to):
        return None
    m = MIMEText(text, _charset="utf-8")
    m["Subject"], m["From"], m["To"] = subject, user, ", ".join(to)
    try:
        with smtplib.SMTP(E("SMTP_HOST") or "smtp.gmail.com", 587, timeout=30) as s:
            s.starttls()
            s.login(user, pw)
            s.send_message(m, to_addrs=to)
        print(f"메일 발송 완료 ({len(to)}명)")
        return True
    except smtplib.SMTPAuthenticationError:
        print("메일 실패: 로그인 거부 → Gmail 앱 비밀번호(16자) 확인")
    except Exception as e:
        print("메일 실패:", type(e).__name__)
    return False


def notify(dl, subject, text):
    r = []
    if dl["telegram_on"]:
        r.append(telegram(text))
    if dl["email_on"]:
        to = [x.strip() for x in dl["mail_to"] if x.strip()] or [x.strip() for x in E("MAIL_TO").split(",") if x.strip()]
        r.append(mail(subject, text, to))
    if not any(x is not None for x in r):
        print("켜진 알림 채널이 없거나 미설정")
    return any(r)


# ---------------- 실행 ----------------
def run(daily=False, dry=False):
    st = load_settings()
    cfg, dl = st["config"], st["delivery"]
    req = label(cfg)
    seen = jload(SEEN, {})
    papers, total, skipped = select(cfg, cfg.get("lookback_days", 3))
    new = [p for p in papers if key(p["pmid"]) not in seen]
    now = datetime.now(KST)
    print(f"[{now:%Y-%m-%d %H:%M} KST] PubMed 검색 {total}건 → 비SCIE 제외 {skipped}건 → SCIE {len(papers)}건, 새 논문 {len(new)}건")
    link = f"\n\n🖥 대시보드: {E('DASHBOARD_URL')}" if E("DASHBOARD_URL") else ""
    day = f"{now:%m/%d}({WEEK[now.weekday()]})"
    if not new:
        if not (daily and dl["send_empty"]):
            return True
        head = f"📅 {day} 논문 알림 — 새 SCI(E) 논문 없음"
        text = f"{head}\n{req} 관련 조건에 맞는 새 논문이 지난 알림 이후 없었습니다." + link
        if dry:
            print("\n" + text)
            return True
        return notify(dl, f"[biopaper] {head}", text)
    shown = pick(new, int(dl["max_items"])) if solo_mode(cfg) else new[: int(dl["max_items"])]
    head = f"📅 {day} 논문 알림 — 새 SCI(E) 논문 {len(new)}건" if daily else f"🔬 새 SCI(E) 논문 {len(new)}건 — {req}"
    text = head + "\n\n" + "\n\n".join(fmt(p, cfg, dl["abstract"]) for p in shown)
    if len(new) > len(shown):
        text += f"\n\n…외 {len(new) - len(shown)}건은 대시보드에서 확인하세요."
    text += link
    if dry:
        print("\n" + text)
        return True
    if notify(dl, f"[biopaper] {head}", text):
        for p in new:
            seen[key(p["pmid"])] = date.today().isoformat()
        cut = (date.today() - timedelta(days=180)).isoformat()
        jsave(SEEN, dict(sorted((k, v) for k, v in seen.items() if v >= cut)))
        return True
    sys.exit("발송 실패 — 다음 실행 때 다시 보냅니다")


def sample(n=3, dry=False):
    """받는 분 시험용: 이미 보낸 논문이어도 최근 n건으로 실제 모양의 알림 발송 (기록 안 남김)"""
    st = load_settings()
    cfg, dl = st["config"], st["delivery"]
    papers, _, _ = select(cfg, 30)
    if not papers:
        print("최근 30일 해당 논문 없음")
        return
    head = f"🧪 [예시] 논문 알림 — 최근 SCI(E) 논문 {min(n, len(papers))}건"
    text = (head + "\n(실제 알림이 이런 모양으로 옵니다. 이 메시지는 시험용입니다.)\n\n"
            + "\n\n".join(fmt(p, cfg, True) for p in papers[:n]))
    if E("DASHBOARD_URL"):
        text += f"\n\n🖥 대시보드: {E('DASHBOARD_URL')}"
    print(text) if dry else notify(dl, f"[biopaper] {head}", text)


def auto(dry=False):
    """1시간마다 호출 — 설정한 방식·시각·요일에 맞을 때만 발송"""
    dl = load_settings()["delivery"]
    now = datetime.now(KST)
    if dl["mode"] == "instant":
        print("방식: 새 논문 나오면 바로")
        return run(daily=False, dry=dry)
    state = jload(STATE, {})
    today = now.date().isoformat()
    why = ("오늘 이미 발송" if state.get("last_daily") == today else
           "발송 요일 아님" if now.weekday() not in dl["days"] else
           f"발송 시각({dl['hour']}시) 전" if now.hour < int(dl["hour"]) else "")
    if why:
        print(f"[{now:%Y-%m-%d %H:%M} KST] 대기 — {why}")
        return
    if run(daily=True, dry=dry) and not dry:
        state["last_daily"] = today
        jsave(STATE, state)


def show():
    s = load_settings()
    c, d = s["config"], s["delivery"]
    print("필수:", c["required"]["name"], c["required"]["terms"], "[단독]" if c["required"].get("solo") else "")
    for t in c["topics"]:
        print(" 주제:", t["name"], t["terms"], "[단독]" if t.get("solo") else "")
    print("방식:", "매일 1회" if d["mode"] == "daily" else "새 논문 즉시", f"{d['hour']}시", "요일:", "".join(WEEK[i] for i in d["days"]))
    print("메일:", d["email_on"], f"{len(d['mail_to'])}개 주소" if d["mail_to"] else "(기본 주소)", "/ 텔레그램:", d["telegram_on"],
          "/ 없음 안내:", d["send_empty"], "/ 초록:", d["abstract"])


def main():
    a = sys.argv[1:]
    cmd, dry = (a[0] if a else "-h"), "--dry" in a
    if cmd == "auto":
        auto(dry)
    elif cmd == "daily":
        run(daily=True, dry=dry)
    elif cmd == "run":
        run(daily=False, dry=dry)
    elif cmd == "search":
        st = load_settings()
        papers, total, skipped = select(st["config"], int(a[1]) if len(a) > 1 and a[1].isdigit() else 30)
        for p in papers:
            print(fmt(p, st["config"], True) + "\n")
        print(f"PubMed {total}건 중 SCIE {len(papers)}건 (비SCIE {skipped}건 제외)")
    elif cmd == "sample":
        sample(dry=dry)
    elif cmd == "test":
        notify(load_settings()["delivery"], "[biopaper] 연결 시험", "✅ biopaper 알림 연결 시험 메시지입니다.")
    elif cmd == "show":
        show()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
