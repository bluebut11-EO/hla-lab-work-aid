# HLA Lab Work Aid

HLA 랩에서 주문한 아이템과 재고를 함께 관리하는 Windows 프로그램입니다. 공유 폴더의 파일 하나를 여러 PC에서 같이 씁니다.

*English summary below.*

![홈 화면](docs/images/home.png)

**[설치 파일 받기 (Releases)](https://github.com/bluebut11-EO/hla-lab-work-aid/releases/latest)** · Windows 10/11 64비트

> 환자 정보를 입력하지 마세요. 재고 관리를 돕는 도구이며 검증된 임상 시스템이 아닙니다.

## 설치
1. Releases에서 `HLA-Lab-Work-Aid-Setup-버전.exe`를 받아 실행합니다. 관리자 권한은 필요 없습니다.
2. **기본 파일 폴더**(이 PC의 보고서와 라벨)와 **공유 폴더**(함께 쓰는 데이터)를 고릅니다. 다른 PC에서도 같은 공유 폴더를 고릅니다.
3. 처음 실행하면 이름을 등록합니다. 시작 메뉴의 **데모**로 가상 데이터를 먼저 볼 수 있습니다.

서명이 없는 설치 파일이라 Windows 경고가 나올 수 있습니다. 병원 PC에서는 IT 부서에 먼저 문의하세요. 공유 폴더는 Windows 공유 드라이브여야 합니다. OneDrive나 Google Drive처럼 나중에 동기화하는 폴더에서는 동시 편집을 막지 못합니다.

IT 부서의 일괄 설치: `Setup.exe /VERYSILENT /LOCALDIR="C:\Documents\HLA" /SHAREDDIR="\\server\HLA\LabAid"`

## 하는 일
| 메뉴 | 내용 |
|---|---|
| 홈 | 미수령 주문, 재고 부족, 만료 임박, QC 대기 |
| 주문 | 새 주문, 수령 처리, 파트·상태별 보기 |
| 받은 아이템 | Lot, 유효기간, 개봉일, QC 결과, 바코드 인쇄 |
| 재고 | 파트별 현재 수량, 사용·조정·폐기 |
| QC | QC할 Lot, Lot별 벤더 문서, QC 양식 만들기와 작성, PDF·Word |
| 아이템 · 벤더 · 파트 | 아이템, 벤더, 파트, 보관 장소를 더하고 고치고 빼기 |
| 사용자 | 주문·수령·QC를 기록할 사람 |
| 보고서 | 그래프와 표 10가지. Excel, PDF, 인쇄 |
| 데이터 관리 | Excel·XML·Access 내보내기/가져오기, 백업, 변경 기록 |
| 설정 | 폴더, 언어, 자동 편집 종료 |

**한 번에 한 명만 편집합니다.** 누가 편집 중이면 이름과 PC를 알려 주고 읽기 전용으로 볼 수 있습니다. 편집을 마치거나 15분 동안 쓰지 않으면 다음 사람이 편집할 수 있습니다.

**바코드.** 아이템마다, 받은 Lot마다 고유 번호가 생깁니다. 라벨에는 스캐너용 Code 128과, Lot·유효기간·주문 번호를 담은 QR이 함께 인쇄됩니다. 스캔하면 바로 그 Lot이 열립니다.

**QC 문서와 양식.** 성적서와 설명서를 Lot별로 저장합니다. GenDx/CareDx(Olerup) 문서는 Lot 번호로 바로 받고, 다른 벤더는 알맞은 페이지를 열어 줍니다. 양식 만들기에서 검사 항목, 패스 조건, 적을 내용을 정하면 QC 문서가 만들어지고, 결과를 적으면 합격 여부를 판정해 PDF로 그 Lot에 저장합니다. 기준 숫자는 랩에서 정한 값을 넣어야 합니다.

| QC 양식 만들기 | QC 기록 |
|---|---|
| ![QC 양식](docs/images/dialog_qc_form.png) | ![QC 기록](docs/images/dialog_qc_record.png) |

| 바코드 라벨 | 보고서 |
|---|---|
| ![라벨](docs/images/dialog_labels.png) | ![보고서](docs/images/report.png) |

| 받은 아이템 | 재고 |
|---|---|
| ![받은 아이템](docs/images/received.png) | ![재고](docs/images/stock.png) |

## English
A Windows program for ordering, receiving, labelling and tracking reagents in an HLA lab. Several PCs share one database file in a shared folder; one person edits at a time and others are warned and can view. It prints Code 128 and QR labels for each received lot, tracks expiration, opened dates, QC and which lots went into which run, and draws ten reports. It files vendor certificates per lot, and a form generator turns your own checks and pass criteria into QC forms (PDF or Word) that are judged as you fill them in. Data moves in and out as Excel, XML or Microsoft Access. Switch to English in Settings. Do not enter patient information; this is not a validated clinical system.

## 개발
Linux Mint에서 `sudo apt install libxcb-cursor0`(창을 여는 데 필요, 한 번만), `./setup.sh`, 그다음 `.venv/bin/python main.py --demo`. Access 파일은 Windows에서만 됩니다. 구조는 [docs/DESIGN.md](docs/DESIGN.md), 보안은 [docs/SECURITY.md](docs/SECURITY.md), 규칙은 [CLAUDE.md](CLAUDE.md)에 있습니다.

MIT License. 함께 들어가는 소프트웨어는 [NOTICE.md](NOTICE.md) 참고.
