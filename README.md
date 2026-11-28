# biopaper — SCI/SCIE 논문 키워드 알림

PubMed에 새로 올라온 논문 중 지정한 키워드 조건에 맞는 **SCIE 저널 논문**을 텔레그램·이메일로 보냅니다.
PC를 켜 둘 필요 없이 GitHub Actions가 1시간마다 확인하고, **대시보드 설정**에 맞춰 발송합니다.

## 대시보드 — https://sbhong2008.github.io/biopaper/
보안코드를 넣으면 열립니다 (휴대폰·노트북).
- **새 논문 / 검색**: 최근 N일 또는 날짜 구간(직접 지정·연도 버튼)으로 조회, 초록 보기
- **⚙️ 설정**: 받는 이메일 주소, 텔레그램 켜기/끄기, 매일 발송 시각·요일 또는 '나오면 바로', 없음 안내, 초록 포함,
  SCI(E)만, 최대 건수, **키워드 편집**(최근 30일 확인 버튼), 보안코드 변경, 시험 메시지 보내기
- 설정은 `docs/settings.enc`에 암호화 저장 (해독 키는 Secret `SETTINGS_KEY`, 보안코드는 이 키를 감싸는 데만 사용)
- 설정을 저장하려면 **저장 권한 토큰**이 한 번 필요합니다 (설정 → 🔒 보안 → 토큰 만드는 법)

## 처음 설치 (관리자 PC, 한 번만)
```
# .env 에 BIOPAPER_CODE=보안코드, config.json 에 초기 키워드
node setup_settings.mjs        # settings.enc 생성 + Secret SETTINGS_KEY 등록
```

## GitHub Secrets (Settings → Secrets and variables → Actions)
| 이름 | 내용 |
|---|---|
| `SETTINGS_KEY` | 설정 해독 키 (setup_settings.mjs가 등록) |
| `SMTP_USER` / `SMTP_PASS` | 보내는 Gmail 주소 / 앱 비밀번호 16자 |
| `MAIL_TO` | 설정에 받는 주소가 비어 있을 때의 기본 주소 |
| `TG_TOKEN` / `TG_CHAT_ID` | 텔레그램 봇 토큰 / 받는 채팅 ID |
| `CONFIG_JSON` | (예비) settings.enc가 없을 때의 키워드 조건 |

## 기타
- SCIE 판정: `docs/scie_issn.txt` (Clarivate SCIE 2025년 목록, 약 9,100종) — 매년 6월 JCR 발표 후 갱신 권장
- 프리프린트·정오표·코멘트 제외, 보낸 논문은 `data/seen.json`(해시)에 기록해 중복 발송 안 함
- Actions → paper-alert → Run workflow: auto(설정대로) / daily(지금 일일 알림) / run / test
- 로컬: `python3 paper.py show | search 30 | daily --dry`
