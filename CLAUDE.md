# HLA Lab Work Aid

HLA 랩의 주문·재고·바코드·QC Windows 프로그램 (Python 3.12, PySide6, SQLite 파일 공유). 공개 저장소. 사용자와는 한국어로 이야기한다.

방향·구조·보안에 닿는 일 전에 `docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`를 읽는다.

## 명령
```bash
./setup.sh                                          # .venv 만들기 + 전체 테스트
.venv/bin/python main.py --demo                     # 가상 데이터로 실행
.venv/bin/python -m pytest -q                       # 테스트
QT_QPA_PLATFORM=offscreen .venv/bin/python tools/screenshots.py /tmp/shots ko   # 모든 화면 그림
```

## 반드시
- 환자·기증자 정보, 실제 랩 자료, 직원 이름, 서버 경로를 넣지 않는다. 예시는 `demo.py`의 가상 데이터만 쓴다.
- 데이터를 바꾸는 코드는 `Store`(db.py) 안에만 둔다. `with self.write()` 안에서 쓰고 `self.log()`를 남긴다.
- 수량을 바꾸면 `moves`에 같은 양을 기록한다. 현재 수량 = moves 합.
- 화면 글자는 `T("한국어", "English")`로 둘 다 넣는다.
- 배포된 표 구조는 `SCHEMA_VERSION`을 올리고 이전 파일을 옮기는 코드와 함께만 바꾼다.
- 열을 더하면 db 뷰 → exchange.TABLES와 가져오기 → 화면 표 → 테스트까지 같이 고친다.
- QC 기준 숫자를 코드에 넣지 않는다 (데모의 가상 값만 예외). 벤더 주소를 더할 때는 그 사이트를 직접 열어 확인한다.
- 화면을 바꾸면 그림을 만들어 눈으로 본다.

## 릴리스
1. `hlalab/__init__.py` 버전, `CHANGELOG.md`, `docs/RELEASE_NOTES.md`의 파일 이름을 고친다.
2. main에 올리고 Actions **Build**가 통과하는지 본다. 설치 → 설치된 프로그램 자가 검사 → 제거까지 실제 Windows에서 돈다.
3. 사용자가 릴리스하라고 하면 `git tag v버전 && git push origin v버전`. Actions가 릴리스를 만든다.
