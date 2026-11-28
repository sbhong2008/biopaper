# biopaper — SCI/SCIE 논문 키워드 알림

PubMed에 새로 올라온 논문 중 지정한 키워드 조건에 맞는 **SCIE 저널 논문**을 매일 오전 8시(한국시간)에 모아 텔레그램·이메일로 보냅니다. 새 논문이 없는 날은 "없음" 안내가 갑니다.
PC를 켜 둘 필요 없이 GitHub Actions에서 자동으로 돕니다.

- **대시보드**: https://sbhong2008.github.io/biopaper/ — 보안코드 입력 후 사용. 휴대폰·노트북 모두 가능, 최근 N일 또는 날짜 구간(직접 지정·연도 버튼)으로 조회.
- **알림 조건**: 저장소에는 암호화본(`docs/config.enc`)만 있고, 알림 실행은 Secret `CONFIG_JSON`을 씁니다.
- **SCIE 판정**: `docs/scie_issn.txt` (Clarivate SCIE 2025년 목록, 약 9,100종 ISSN/eISSN)
- 프리프린트·정오표·코멘트 제외, 한 번 보낸 논문은 다시 보내지 않음 (`data/seen.json`, 해시 기록)

## 알림 받기 설정 (Settings → Secrets and variables → Actions)
쓰지 않는 채널은 등록하지 않으면 건너뜁니다. **이메일만 쓰려면 SMTP 3개만** 등록하세요.

| 이름 | 내용 |
|---|---|
| `SMTP_USER` / `SMTP_PASS` | 보내는 Gmail 주소 / 그 계정의 앱 비밀번호 16자 |
| `MAIL_TO` | 받는 주소 (쉼표로 여러 명) |
| `TG_TOKEN` / `TG_CHAT_ID` | 텔레그램 봇 토큰 / 받는 채팅 ID (쉼표로 여러 명) |
| `CONFIG_JSON` | 알림 조건 (config.json 내용) |
| `NCBI_API_KEY` | (선택) PubMed 호출 한도 상향 |

Actions → paper-alert → Run workflow 에서 mode=daily(지금 바로 일일 알림), run(새 논문 있을 때만), test(연결 시험)를 골라 실행할 수 있습니다.

## 조건(키워드) 바꾸기 — 관리자 PC에서
```
# config.json 수정 후
node encrypt.mjs                          # 대시보드용 암호화본 갱신 (.env 의 BIOPAPER_CODE)
python3 -c "import json;print(json.dumps(json.load(open('config.json')),ensure_ascii=False))" | gh secret set CONFIG_JSON  # 알림용 조건 갱신(한 줄로)
git add docs/config.enc && git commit -m "조건 갱신" && git push
```
보안코드를 바꿀 때는 `.env`의 `BIOPAPER_CODE`를 고친 뒤 `node encrypt.mjs`를 다시 실행해 올리면 됩니다.
