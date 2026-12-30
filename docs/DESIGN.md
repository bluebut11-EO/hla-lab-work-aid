# 설계

```
main.py               시작점 (--demo, --selfcheck DIR)
hlalab/
  config.py           PC별 설정 (%APPDATA%\HLALabWorkAid\config.json)
  lock.py             한 명만 편집하게 하는 잠금 파일
  db.py               표 구조와 모든 쓰기 (화면은 여기 함수만 부른다)
  barcodes.py         번호, Code 128, QR 내용, 스캐너 입력 해석
  exchange.py         Excel / XML / Access 내보내기와 가져오기
  docs.py             벤더 사이트에서 Lot 문서 찾기, 파일 검사, 알려진 벤더 주소 (SITES)
  qcform.py           QC 양식: 패스 조건 판정, 문서 내용, 시작 틀
  reports.py          보고서: 표와 그래프를 같은 자료에서 만든다
  demo.py             가상 데이터
  selfcheck.py        프로그램 전체를 스스로 돌려 보는 검사
  ui/                 화면 (main 창·잠금, pages 메뉴, qc 양식 생성기·기록, qcfile PDF·Word, lotdocs Lot 문서, dialogs 입력창, labels 인쇄, charts, widgets, theme)
```

## 공유 폴더
```
HLA_Lab_Aid.db        데이터 (SQLite)
HLA_Lab_Aid.lock      지금 편집 중인 사람. 편집하는 동안에만 있다
backups/              하루 1번 자동 백업, 최근 30개
documents/            QC 문서. 아이템/Lot 폴더별
exports/              편집을 마칠 때 만드는 Excel/XML/Access 사본
```

## 결정과 이유
- **SQLite 파일 + 별도 잠금 파일.** SQLite 문서는 네트워크 폴더에서 파일 잠금이 믿을 수 없을 때가 있다고 하고, 쓴다면 한 번에 한 명만 접근하는 방식을 허용 가능한 예로 든다 (sqlite.org/useovernet.html). 그래서 편집자는 한 명뿐이고, 보는 사람은 메모리에 복사해 본다. WAL은 네트워크에서 쓸 수 없어 DELETE 저널을 쓴다.
- **멈춘 잠금은 120초 뒤 넘겨받을 수 있다.** 시간은 파일 서버 시계로만 잰다. 넘겨받은 뒤 원래 PC가 깨어나도 저장할 때 잠금을 다시 확인하므로 덮어쓰지 못한다.
- **15분 동안 쓰지 않으면 편집을 자동으로 마친다.** 켜 둔 PC 한 대가 모두를 막지 않게 한다.
- **Access는 저장 방식이 아니라 교환 형식이다.** Windows에 기본으로 있는 32비트 엔진으로 .mdb를 만들어 Office가 없어도 된다.
- **바코드는 짧은 번호, QR은 자세한 정보.** 1차원 스캐너는 번호만 읽어도 되고, QR은 Lot·유효기간·주문 번호까지 담는다.
- **문서는 아이템 + Lot 번호에 묶는다.** 같은 Lot을 나눠 받아도 함께 보인다. 파일은 공유 폴더에, 위치와 SHA-256은 데이터에 둔다.
- **QC 문서는 한 가지 내용(블록)에서 나온다.** 미리보기, PDF, Word가 모두 `qcform.document()`를 쓴다. Word는 표준 라이브러리만으로 만든다.
- **벤더 로그인은 저장하지 않는다.** 로그인 없이 Lot별 주소가 있는 곳만 프로그램이 직접 받고, 나머지는 브라우저를 연다.
- **가져오기는 먼저 전부 해 보고 되돌린다.** 미리보기와 실제 결과가 같은 코드에서 나온다.

## 표 구조를 바꿀 때
`db.py`의 `SCHEMA_VERSION`을 올리고, 이전 번호에서 올리는 SQL을 `UPGRADES`에 넣고, 이전 버전 파일로 테스트한다. 이미 배포된 구조(1번은 1.0.0, 2번은 1.1.0)를 그냥 고치면 안 된다.
