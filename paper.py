#!/usr/bin/env python3
"""biopaper — SCI/SCIE 논문 키워드 알림 (표준 라이브러리만 사용)

PubMed에 새로 등록된 논문 중
  [필수 키워드] AND [주제 키워드 1개 이상]  이고  SCIE 저널(ISSN 목록)인 것만
텔레그램·이메일로 보냅니다. 조건은 config.json 에서 바꿉니다.

사용:
  python3 paper.py run            새 논문 확인 → 알림 발송 (GitHub Actions가 1시간마다 실행)
  python3 paper.py run --dry      발송·기록 없이 미리보기
  python3 paper.py daily          하루 1회 알림 (새 논문 없으면 '없음' 안내도 발송)
  python3 paper.py init           현재까지 나온 논문은 '본 것'으로 처리 (첫 설치 때 폭탄 알림 방지)
  python3 paper.py search 30      최근 30일 검색 결과를 화면에 표시 (발송 없음)
  python3 paper.py test           알림 채널 연결 시험 메시지 발송

환경변수(.env 또는 GitHub Secrets) — 없는 채널은 건너뜀:
  TG_TOKEN, TG_CHAT_ID            텔레그램 (TG_CHAT_ID는 쉼표로 여러 명 가능)
  SMTP_USER, SMTP_PASS, MAIL_TO   Gmail 앱 비밀번호, MAIL_TO는 쉼표로 여러 명 가능
  NCBI_API_KEY                    (선택) PubMed 호출 한도 상향
  CONFIG_JSON                     (GitHub) 알림 조건 — config.json 내용 그대로
"""
import hashlib, json, os, re, smtplib, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from email.mime.text import MIMEText

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
SEEN = os.path.join(HERE, "data", "seen.json")
ISSN = os.path.join(HERE, "docs", "scie_issn.txt")
EU = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
KST = timezone(timedelta(hours=9))


def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


load_env()
E = lambda k: (os.environ.get(k) or "").strip()


# ---------------- PubMed ----------------
def eutils(path, params):
    params = dict(params, tool="biopaper")
    if E("NCBI_API_KEY"):
        params["api_key"] = E("NCBI_API_KEY")
    data = urllib.parse.urlencode(params).encode()
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(EU + path, data, {"User-Agent": "biopaper/1.0"}), timeout=60) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            if i == 3:
                raise
            time.sleep(2 * (i + 1))
        finally:
            time.sleep(0.4)


def group_query(terms):
    return "(" + " OR ".join(f'"{t}"[tiab]' for t in terms) + ")"


def build_query(cfg):
    req = cfg["required"]["terms"]
    q_req = group_query(req)
    if cfg["required"].get("mesh"):  # MeSH 색인도 포함
        q_req = q_req[:-1] + f' OR "{cfg["required"]["mesh"]}"[mh])'
    q_topic = "(" + " OR ".join(group_query(t["terms"]) for t in cfg["topics"]) + ")"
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
        for pmid in ids[i:i + 200]:
            if pmid in s:
                out.append(s[pmid])
    return out


def abstracts(pmids):
    """제목·초록 텍스트(주제 키워드 판정용). efetch XML에서 추출."""
    res = {}
    for i in range(0, len(pmids), 100):
        params = {"db": "pubmed", "id": ",".join(pmids[i:i + 100]), "rettype": "abstract", "retmode": "xml"}
        if E("NCBI_API_KEY"):
            params["api_key"] = E("NCBI_API_KEY")
        data = urllib.parse.urlencode(dict(params, tool="biopaper")).encode()
        with urllib.request.urlopen(urllib.request.Request(EU + "efetch.fcgi", data, {"User-Agent": "biopaper/1.0"}), timeout=60) as r:
            xml = r.read().decode("utf-8", "replace")
        time.sleep(0.4)
        for art in re.findall(r"<PubmedArticle>.*?</PubmedArticle>", xml, re.S):
            m = re.search(r'<PMID[^>]*>(\d+)</PMID>', art)
            if not m:
                continue
            parts = re.findall(r"<(?:ArticleTitle|AbstractText)[^>]*>(.*?)</(?:ArticleTitle|AbstractText)>", art, re.S)
            res[m.group(1)] = re.sub(r"<[^>]+>", "", " ".join(parts))
    return res


# ---------------- 판정 ----------------
def load_issn():
    return {l.strip().upper() for l in open(ISSN, encoding="utf-8") if l.strip() and not l.startswith("#")}


def matched_topics(cfg, text):
    t = text.lower()
    return [tp["name"] for tp in cfg["topics"] if any(term.lower() in t for term in tp["terms"])]


def select(cfg, days):
    scie = load_issn()
    docs = fetch(cfg, days)
    texts = abstracts([d["uid"] for d in docs]) if docs else {}
    out, skipped = [], 0
    for d in docs:
        types = d.get("pubtype", [])
        if any(x in cfg.get("exclude_types", []) for x in types):
            continue
        issns = {x.upper() for x in (d.get("issn"), d.get("essn")) if x}
        sci = bool(issns & scie)
        if cfg.get("sci_only", True) and not sci:
            skipped += 1
            continue
        topics = matched_topics(cfg, texts.get(d["uid"], d.get("title", "")))
        doi = next((a["value"] for a in d.get("articleids", []) if a.get("idtype") == "doi"), "")
        au = [a["name"] for a in d.get("authors", [])]
        out.append({
            "pmid": d["uid"], "doi": doi,
            "title": re.sub(r"<[^>]+>", "", d.get("title", "")).strip(),
            "journal": d.get("fulljournalname") or d.get("source", ""),
            "authors": ", ".join(au[:3]) + (" et al." if len(au) > 3 else ""),
            "date": d.get("pubdate", ""), "topics": topics or ["(MeSH 색인)"],
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{d['uid']}/",
        })
    return out, len(docs), skipped


# ---------------- 발송 ----------------
def fmt(p):
    return (f"📄 {p['title']}\n"
            f"🏷 {cfg_req_name} + {', '.join(p['topics'])}\n"
            f"📰 {p['journal']} ({p['date']})\n"
            f"👥 {p['authors']}\n"
            f"🔗 {p['url']}" + (f"\nDOI: {p['doi']}" if p["doi"] else ""))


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


def mail(subject, text):
    user, pw = E("SMTP_USER"), E("SMTP_PASS").replace(" ", "")
    to = [x.strip() for x in E("MAIL_TO").split(",") if x.strip()]
    if not (user and pw and to):
        return None
    m = MIMEText(text, _charset="utf-8")
    m["Subject"], m["From"], m["To"] = subject, user, ", ".join(to)
    try:
        with smtplib.SMTP(E("SMTP_HOST") or "smtp.gmail.com", 587, timeout=30) as s:
            s.starttls()
            s.login(user, pw)
            s.send_message(m, to_addrs=to)
        print("메일 발송 완료")
        return True
    except smtplib.SMTPAuthenticationError:
        print("메일 실패: 로그인 거부 → Gmail 앱 비밀번호(16자) 확인")
    except Exception as e:
        print("메일 실패:", type(e).__name__)
    return False


def notify(subject, text):
    r = [telegram(text), mail(subject, text)]
    if r == [None, None]:
        print("알림 채널 미설정 (TG_TOKEN/TG_CHAT_ID 또는 SMTP_USER/SMTP_PASS/MAIL_TO 필요)")
    return any(r)


# ---------------- 실행 ----------------
def load_cfg():
    # GitHub에서는 Secret CONFIG_JSON, 로컬에서는 config.json(저장소에 올리지 않음)
    if E("CONFIG_JSON"):
        return json.loads(E("CONFIG_JSON"))
    return json.load(open(CONFIG, encoding="utf-8"))


def key(pmid):
    # 공개 저장소에 논문 번호가 그대로 남지 않도록 해시로 기록
    return hashlib.sha256(("biopaper:" + pmid).encode()).hexdigest()[:16]


def load_seen():
    return json.load(open(SEEN, encoding="utf-8")) if os.path.exists(SEEN) else {}


def save_seen(seen):
    cut = (date.today() - timedelta(days=180)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= cut}
    with open(SEEN, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(seen.items())), f, indent=0)


def run(dry=False, init=False, daily=False):
    cfg = load_cfg()
    global cfg_req_name
    cfg_req_name = cfg["required"]["name"]
    seen = load_seen()
    papers, total, skipped = select(cfg, 30 if init else cfg.get("lookback_days", 3))
    new = [p for p in papers if key(p["pmid"]) not in seen]
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    print(f"[{now}] PubMed 검색 {total}건 → 비SCIE 제외 {skipped}건 → SCIE {len(papers)}건, 새 논문 {len(new)}건")
    if init:
        for p in papers:
            seen[key(p["pmid"])] = date.today().isoformat()
        save_seen(seen)
        print(f"초기화: {len(papers)}건을 본 것으로 기록")
        return
    link = f"\n\n🖥 대시보드: {E('DASHBOARD_URL')}" if E("DASHBOARD_URL") else ""
    today = datetime.now(KST).strftime("%m/%d")
    if not new:
        if not daily:
            return
        head = f"📅 {today} 논문 알림 — 새 SCI(E) 논문 없음"
        text = f"{head}\n{cfg_req_name} 관련 조건에 맞는 새 논문이 지난 알림 이후 없었습니다." + link
        if dry:
            print("\n" + text)
        else:
            notify(f"[biopaper] {head}", text)
        return
    head = (f"📅 {today} 논문 알림 — 새 SCI(E) 논문 {len(new)}건" if daily
            else f"🔬 새 SCI(E) 논문 {len(new)}건 — {cfg_req_name}")
    text = head + "\n\n" + "\n\n".join(fmt(p) for p in new) + link
    if dry:
        print("\n" + text)
        return
    if notify(f"[biopaper] {head}", text):
        for p in new:
            seen[key(p["pmid"])] = date.today().isoformat()
        save_seen(seen)
    else:
        sys.exit("발송 실패 — 다음 실행 때 다시 보냅니다")


cfg_req_name = ""


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else "-h"
    if cmd == "run":
        run(dry="--dry" in a, daily="--daily" in a)
    elif cmd == "daily":
        run(dry="--dry" in a, daily=True)
    elif cmd == "init":
        run(init=True)
    elif cmd == "search":
        global cfg_req_name
        cfg = load_cfg()
        cfg_req_name = cfg["required"]["name"]
        papers, total, skipped = select(cfg, int(a[1]) if len(a) > 1 else 30)
        for p in papers:
            print(fmt(p) + "\n")
        print(f"PubMed {total}건 중 SCIE {len(papers)}건 (비SCIE {skipped}건 제외)")
    elif cmd == "test":
        notify("[biopaper] 연결 시험", "✅ biopaper 알림 연결 시험 메시지입니다.")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
