# Implementation Plan: PictureLib 0.1.0

**Branch**: `001-picturelib` | **Date**: 2026-11-09 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-picturelib/spec.md`

## Summary

Kodi Picture Source의 사진과 비디오 클립을 자체 SQLite 라이브러리로 관리하고, 시스템·표준·스마트 앨범과 버전을 붙인
플러그인 조회 경로(v1)로 Kodi UI, 스킨, 다른 애드온에 제공하는 Kodi 애드온(`script.picturelib`)을 만든다.

기술 방향(근거는 [research.md](research.md)):

- 저장소: Python `sqlite3`, WAL. 쓰기 작업은 DB 안의 대기열 표로 직렬화한다. Kodi 애드온은 같은 프로세스의 하위
  인터프리터로 실행되므로 파일 잠금을 쓸 수 없다(R2, R3).
- 경로: Source 정의는 `sources.xml`에서 읽는다. 자격 증명 없는 동일성 키와 상대 경로만 저장하고, 실행 시 접근 경로를
  만든다(R4, R6).
- 슬라이드쇼: 내부 플러그인 목록과 번호 라벨(PoC로 확인). 셔플은 Kodi 설정을 따른다(R13).
- 메타데이터: EXIF, MP4 `creation_time`, 오프라인 역지오코딩은 표준 라이브러리만으로 직접 구현한다(R8–R10).

## Technical Context

**Language/Version**: Python, 문법 하한 3.8(Kodi 20 Nexus). 런타임은 플랫폼별 Kodi Python(3.8–3.11+)

**Primary Dependencies**: Kodi Python API(`xbmc`, `xbmcgui`, `xbmcvfs`, `xbmcaddon`, `xbmcplugin`), Python 표준
라이브러리. 서드파티 런타임 의존성 없음. 번들 데이터: GeoNames `cities15000`·`countryInfo`(CC BY 4.0)

**Storage**: SQLite 3.31 이상(`addon_data/script.picturelib/MyPictures.db`), WAL, `PRAGMA user_version`으로 스키마 버전

**Testing**: pytest + `tests/fakes/`의 Kodi fake(Tier 1), ruff, mypy `--strict`(`mypy_path = tests/fakes`).
Tier 2는 실제 Kodi에서 [quickstart.md](quickstart.md)

**Target Platform**: Kodi 20(Nexus) 이상의 모든 운영체제(지원 대상). 개발, 테스트, 성능 측정은 개발 PC(Gentoo Linux)의
Kodi 21.3에서만 하며 그 밖의 환경은 동작을 보증하지 않는다(PRD §9.1, research R19)

**Project Type**: Kodi 애드온(스크립트, 플러그인 소스, 서비스, 컨텍스트 메뉴를 가진 단일 패키지)

**Performance Goals**: 1단계 지표는 2026-11-15에 확정했다(앨범 첫 목록 로컬 2초·SMB 10초 이내 등, PRD §9.3, research R19). 2단계(중첩 표준 앨범) 지표는 2026-11-25에 확정했다(앨범 목록 로컬 10초, 첫 응답 2초, 전체 완료 5초 이내, PRD §9.3, research R19)

**Constraints**:
- 원본 파일 불변
- 자격 증명을 DB, 내보내기 파일, 로그, 외부 목록에 남기지 않음
- 리모컨만으로 조작 가능
- 대규모 스캔 중에도 UI가 응답함
- 오프라인 동작(온라인 역지오코딩 없음)

**Scale/Scope**: 라이브러리당 등록 사진 약 10,000개(하드 제한 아님). 사용자 스토리 7개, 기능 요구사항 65개,
관리 화면 4개

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 판정 | 근거(설계 위치) |
|---|---|---|
| I. 원본 파일 불변 | 통과 | 파일 쓰기는 `addon_data`(DB, 백업, 슬라이드쇼 토큰)와 사용자가 고른 내보내기 파일뿐. 제거·정리·삭제는 DB만 변경([data-model.md](data-model.md) §6.1) |
| II. 공개 계약 안정성 | 통과 | 외부 공개는 [external-lookup.md](contracts/external-lookup.md) v1뿐. `/internal/`은 계약 밖. 호환성 정책 §6. 저장소 계층 분리(`storage/`만 SQL) |
| III. 자격 증명 보호 | 통과 | 동일성 키·내보내기·외부 목록은 자격 증명 없음. 슬라이드쇼 내부 목록만 예외. 로그 가림 함수, 계약 테스트로 검증(external-lookup §7, export-format §6) |
| IV. 테스트 우선 | 통과 | fake 기반 Tier 1(unit/integration/contract), Tier 2 시나리오 Q1–Q28. tasks는 테스트 작업을 구현 작업보다 앞에 둔다 |
| V. Kodi 동작은 근거로 확인 | 통과 | research R3–R14에 소스 근거. 소스로만 확인한 항목은 "Tier 2 확인 필요"로 표시하고 quickstart §4에 절차 |
| VI. 데이터 무결성 | 통과 | FK + CASCADE, 트랜잭션 범위(R3, data-model §7), 마이그레이션·가져오기 전 백업(R16), 접근 실패와 삭제 구분(FR-018) |
| VII. 리모컨 조작과 현지화 | 통과 | [album-manager-ui.md](contracts/album-manager-ui.md) 키 동작, 모든 문자열 `strings.po`(`en_gb`, `ko_kr`) |
| VIII. 코드 품질 | 통과 | 타입 주석은 `mypy --strict`, Google docstring은 ruff `D`(google), 복잡도 10은 ruff `C901`로 검사(tasks T001). 런타임 의존성 없음(R1). CI는 원격 저장소를 정할 때 추가(현재 범위 밖) |
| 기술 제약 | 통과 | Python 3.8 문법(ruff `target-version = "py38"`), SQLite 3.31 하한 검사, 검증 환경은 개발 PC의 Kodi 21.3(PRD §9.1) |

Phase 1 설계 후 다시 확인했으며 위반은 없다. Complexity Tracking은 비워 둔다.

## Project Structure

### Documentation (this feature)

```text
specs/001-picturelib/
├── spec.md
├── plan.md              # 이 문서
├── research.md          # Phase 0: 결정과 Kodi 소스 근거
├── data-model.md        # Phase 1: 논리 모델, SQLite 스키마(현재 버전 5), 상태 전이
├── quickstart.md        # Phase 1: Tier 1·Tier 2 검증 절차
├── contracts/
│   ├── external-lookup.md     # 외부 조회 계약 v1(공개)
│   ├── smart-album-query.md   # 스마트 앨범 정의 v1
│   ├── export-format.md       # 내보내기 파일 형식 v1
│   └── album-manager-ui.md    # 관리 화면 명세(내부)
├── checklists/
│   ├── requirements.md
│   ├── release.md       # 수용 기준 대조(T147)
│   └── tier2-final.md   # 전체 Tier 2 결과(T146)
└── tasks.md             # Phase 2: /speckit-tasks가 만든다
```

PRD §11.1 산출물과의 대응:

| PRD §11.1 | 위치 |
|---|---|
| 논리 데이터 모델과 엔터티 관계 | data-model.md §1 |
| SQLite 물리 스키마, 인덱스, 외래 키, 트리거 | data-model.md §3 |
| 스키마 버전과 마이그레이션 정책 | data-model.md §7, research R16 |
| 시스템·스마트 앨범 조회 정의 스키마 | contracts/smart-album-query.md, data-model.md §1(시스템 정의는 코드) |
| 경로 정규화의 VFS 프로토콜별 규칙 | research R6(일부 프로토콜은 Tier 2 확인) |
| 쓰기 작업 대기열의 프로세스 간 조정 | research R3, data-model.md `write_job`, §6.2 |
| 외부 조회 계약 | contracts/external-lookup.md(2026-11-09 승인) |
| 앨범 관리자 화면 명세 | contracts/album-manager-ui.md |
| 가져오기·내보내기 파일 형식 | contracts/export-format.md |

### Source Code (repository root)

저장소 루트가 애드온 루트다. 배포 ZIP에서는 `tests/`, `specs/`, `docs/`, `poc/`, `tools/`, 개발 설정 파일을 `.gitattributes`의
`export-ignore`로 뺀다.

```text
addon.xml                     # 확장점: xbmc.python.script, xbmc.python.pluginsource, xbmc.service, kodi.context.item
default.py                    # 스크립트·플러그인 진입점(sys.argv로 분기)
service.py                    # 시작 시 자동 업데이트, 세션 ID, 메뉴 표시 속성
context_library.py            # "PictureLib…" 컨텍스트 메뉴
context_slideshow.py          # "재귀 슬라이드쇼" 컨텍스트 메뉴
resources/
├── settings.xml
├── language/resource.language.{en_gb,ko_kr}/strings.po
├── skins/Default/1080i/script-picturelib-*.xml   # albums, standard, poster, smart, check, date, folder, exclusions 창
├── skins/Default/media/      # 아이콘·흰색 텍스처와 LICENSE-icons.txt
├── data/                     # GeoNames 전처리 데이터
└── lib/picturelib/
    ├── entry.py              # 진입점 분기(플러그인·스크립트 동작·서비스·컨텍스트 메뉴)
    ├── kodi/                 # xbmc* 모듈을 직접 import하는 유일한 계층: log(자격 증명 가림), settings, vfs, jsonrpc,
    │                         #   session(세션 ID·LibraryVersion), ui(다이얼로그·진행 창), plugin(xbmcplugin·builtin),
    │                         #   context(컨텍스트 메뉴가 연 항목), monitor(xbmc.Monitor 대기), window(자체 스킨 창 기반), perf(측정 로그)
    ├── domain/               # 순수 로직: paths(정규화·자연 정렬), names(표시 폭), albums(펼침·순환), smart(식 파싱·검증),
    │                         #   redact(자격 증명 가림), times(시각 형식·변환)
    ├── storage/              # SQLite: db(연결·PRAGMA), schema, migrations, backup, jobs(쓰기 대기열),
    │                         #   리포지토리 pictures, exclusions, albums, smart, system_albums, readmodels, browse,
    │                         #   representative(파일당 대표 레코드)
    ├── media/                # exif, mp4, geocode
    ├── library/              # writer(쓰기 작업 실행기), sources(sources.xml), scan, exclusions, remove,
    │                         #   deletion(삭제 요약·후처리), albums(앨범 해석·저장), album_nodes(앨범 노드), clean,
    │                         #   autoupdate, first_run(처음 시작의 라이브러리 생성 질문), validity
    ├── lookup/               # 플러그인 라우터 router, v1(외부 계약), items(ListItem 생성), internal(슬라이드쇼)
    ├── slideshow/            # playlist(재생 목록·토큰), launch(실행)
    ├── transfer/             # export, importer
    └── ui/                   # common, album_list, standard_manager, poster_picker, smart_manager, smart_edit,
                              #   smart_controls, check_window, date_window, date_entry, date_format, number_entry,
                              #   folder_picker, context_library, exclusions, transfer
tests/
├── fakes/                    # xbmc, xbmcgui, xbmcvfs, xbmcaddon, xbmcplugin fake(타입 스텁 겸용)
├── unit/
├── integration/
└── contract/
tools/                        # 개발 도구(패키징 제외): build_geonames, gen_smart_skin,
                              #   perf/(make_library, make_albums, measure, prepare_profile)
pyproject.toml                # ruff(py38), mypy(strict, mypy_path), pytest, dev 의존성
```

**Structure Decision**: 단일 프로젝트이며 저장소 루트를 애드온 루트로 쓴다. 계층 규칙은 다음과 같다.

- `kodi/`만 Kodi 모듈을 import한다.
- `storage/`만 SQL을 만든다(PRD §7.1).
- `domain/`은 Kodi와 DB 모두에 의존하지 않는다.
- `ui/`와 `lookup/`은 `storage/`의 리포지토리와 `library/`의 서비스를 통해서만 데이터에 접근한다.

이렇게 나누면 DB 교체 시 UI와 조회 계약을 바꾸지 않아도 되고(PRD §3.1 목표 6), fake로 단위 테스트를 할 수 있다.

## 구현 순서와 게이트

tasks.md에서 자세히 나누되, 다음 순서와 게이트를 지킨다.

1. **기반**:
   - 도구 설정, Kodi fake, `domain/`
   - `storage/`: 스키마 v1, 마이그레이션, 쓰기 대기열
   - `kodi/` 어댑터
2. **US1(스캔·등록)과 US2(외부 조회 v1)**: 외부 조회 계약 v1은 2026-11-09에 승인됐다(PRD §11.1). 이후 변경은 계약 §6 호환성 정책을 따른다.
   - 2026-11-12: 사진 레코드를 (소속 Source, 파일) 단위로 바꾼 결정(PRD §4.1, research R6)을 이미 구현한 US1·US2에 반영한다(tasks Phase 4a).
3. **성능 PoC 1단계(릴리스 차단 게이트)**: 실제 Kodi(개발 PC의 Kodi 21.3, 2026-11-13 변경)에서 측정해 PRD §9.3의 1단계 목표를 확정한다(research R19). 목표를
   충족하지 못하면 설계를 고친 뒤 진행한다.
4. **US3(표준 앨범)**
5. **성능 PoC 2단계(릴리스 차단 게이트)**: 중첩 표준 앨범 지표를 확정한다(2026-11-25 통과).
6. **US4(슬라이드쇼)**: 앨범 슬라이드쇼에 표준 앨범이 필요하다.
7. **US5(스마트 앨범)**, 이어서 **US6(정리·자동 업데이트)**: 정리 요약에 스마트 앨범의 빈 앨범 삭제가 들어간다.
8. **US7(가져오기·내보내기)**
9. **마무리**: 현지화 검토, quickstart Tier 2 전체 실행, 배포(별도 패키지 도구 없이 GitHub Release의 소스 ZIP. `.gitattributes`의
   `export-ignore`가 개발 파일을 뺀다. 패키지 도구는 2026-12-04에 지웠다, research R14 addendum 후속(2026-11-19), T247)

## Complexity Tracking

위반 없음.
