---

description: "PictureLib 0.1.0 구현 작업 목록"
---

# Tasks: PictureLib 0.1.0

**Input**: `specs/001-picturelib/`의 설계 문서([plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md))

**Tests**: 헌법 원칙 IV(1.3.0)와 AGENTS.md에 따라 모든 구현은 TDD다.
- 구현 작업은 tdd 스킬을 따르고 tdd-agent로 실행한다.
- 각 단계의 테스트 작업을 먼저 하고, 테스트가 **실패하는 것을 확인한 뒤** 구현 작업을 한다.
- 이 프로젝트에서 테스트 작업은 선택 사항이 아니다. 모든 단계에 있으며 `/speckit-implement`는 건너뛰지 않는다.
- 테스트는 `tests/fakes/`의 Kodi fake로 돈다(Tier 1). 실기기 확인(Tier 2)은
  [quickstart.md](quickstart.md)의 시나리오 번호(Q*n*)로 적는다.

**Organization**: 사용자 스토리별 단계로 나눈다. 단계 순서는 plan.md "구현 순서와 게이트"를 따른다. 성능 PoC는
두 단계의 릴리스 차단 게이트다. 1단계(US2 다음) 통과 전에는 US3 이후를, 2단계(US3 다음) 통과 전에는 US4 이후를 시작하지
않는다(PRD §9.3, research R19).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 병렬 가능(다른 파일, 끝나지 않은 작업에 의존하지 않음)
- **[Story]**: 해당 사용자 스토리(US1–US7)
- 경로는 저장소 루트 기준이다. 저장소 루트가 애드온 루트이고 패키지는 `resources/lib/picturelib/`다(plan.md).

## 모든 작업에 공통으로 적용하는 규칙

- 코드 문법은 Python 3.8 하한이다. `dict |`, 런타임 내장 제네릭(`list[int]`를 주석 밖에서 사용), `match`를 쓰지 않는다.
  주석에는 `from __future__ import annotations`를 쓴다.
- 계층 규칙(plan.md Structure Decision):
  - `kodi/`만 `xbmc*`를 import한다.
  - `storage/`만 SQL을 만든다.
  - `domain/`은 Kodi와 DB에 의존하지 않는다.
  - `ui/`와 `lookup/`은 `storage/` 리포지토리와 `library/` 서비스를 거친다.
- 사용자에게 보이는 문자열은 모두 `strings.po`에 넣는다. 각 구현 작업은 자기가 쓰는 문자열을 **그 작업 안에서**
  `en_gb`와 `ko_kr`에 함께 추가한다(fake `getLocalizedString`은 없는 ID에서 테스트를 실패시킨다). 스토리마다 있는 문자열
  작업(T064 등)은 남은 문구의 검토와 정리다. ID는
  30000–30999를 쓰며, 범위를 다음과 같이 나눈다.
  - 30000번대: 공통
  - 30100번대: 라이브러리
  - 30200번대: 앨범
  - 30300번대: 스마트
  - 30400번대: 슬라이드쇼
  - 30500번대: 가져오기·내보내기
  - 30600번대: 설정
- 로그에는 반드시 `kodi/log.py`를 쓴다. 이 함수가 자격 증명을 가린다(T022).
- 작업의 완료 조건은 종류에 따라 다르다(specs-review H-04).
  - **테스트 작업(RED)**: 새 테스트가 **예상한 이유로** 실패하고(없는 모듈·함수, 기대값 불일치), 기존 테스트는 그대로
    통과한다. `ruff check`, `ruff format --check`, `mypy --strict`는 테스트 파일에 대해 통과해야 한다.
  - **구현 작업(GREEN → REFACTOR)**: 대응하는 테스트가 통과한다. 리팩터링 뒤에도 통과해야 한다.
  - **커밋 전**: `ruff check .`, `ruff format --check .`, `mypy --strict .`, `pytest` 네 가지가 경고 없이 모두 통과해야
    한다(헌법, AGENTS.md). RED 상태의 테스트만 있는 중간 상태는 커밋하지 않는다.

---

## Phase 1: Setup (공통 기반)

**Purpose**: 도구 설정, 애드온 골격, 정적 리소스

- [X] T001 다음 설정을 담은 `pyproject.toml`을 만든다.
  - 프로젝트 이름 `script.picturelib`, 버전 `0.1.0`
  - `[project.optional-dependencies] dev = ["pytest>=8.3,<9", "ruff>=0.17,<0.18", "mypy>=1.13,<1.17", "tomli>=2.0,<3"]`.
    각 도구에 버전 범위를 적는다(specs-review M-09). 범위는 각 도구의 변경 기록과 실제 실행으로 확인했다(2026-11-10).
    - mypy `<1.17`: 1.17부터 `python_version = "3.8"`을 거부한다("must be 3.9 or higher").
    - pytest `<9`: mypy는 테스트가 import하는 pytest 소스도 읽는데, pytest 9는 `match` 문을 써서 3.8 대상 검사가 구문
      오류로 멈춘다.
    - ruff `>=0.17,<0.18`: `target-version = "py38"`을 지원하는 범위. 마이너 버전이 바뀌면 규칙과 형식이 바뀔 수 있다.
    - 개발 도구를 실행할 Python 버전(애드온 문법 하한 3.8과 별개)은 `requires-python = ">=3.11,<3.14"`다. 상한은
      mypy 1.16이 지원하는 3.13까지이고, 기준은 3.13이다. 이유는 quickstart §1에 적었다.
  - ruff: `target-version = "py38"`, `line-length = 100`, 규칙 `E,F,W,I,UP,B,SIM,D,C90`(헌법 원칙 VIII)
    - `[tool.ruff.lint.pydocstyle] convention = "google"`: 모든 함수·메서드·모듈에 Google 스타일 docstring
    - `[tool.ruff.lint.mccabe] max-complexity = 10`: 넘으면 분해하거나 `# noqa: C901`과 이유 주석, 커밋 메시지에
      예외 노트
  - `[tool.mypy]`: `strict = true`, `python_version = "3.8"`, `mypy_path = "tests/fakes:resources/lib"`. `files`는
    `resources/lib`, `tests`, 진입점 4개. `exclude = ["^poc/"]`: 게이트 `mypy --strict .`는 `files`를 무시하고 트리
    전체를 훑으므로, git에서 제외된 일회용 PoC 애드온 `poc/`를 mypy에서도 뺀다(ruff는 `.gitignore`로 건너뛴다).
  - pytest: `testpaths = ["tests"]`, `pythonpath = ["resources/lib", "tests/fakes", "."]`
  - dev 의존성의 `tomli`는 조건 없이 설치한다(아래 테스트용). 실행 Python에는 `tomllib`이 있지만, mypy는 3.8 기준으로
    `tomli` 분기를 검사하므로 항상 필요하다.
  - 테스트는 `tests/unit/test_project_config.py`에 먼저 쓴다(헌법 원칙 IV).
    - `pyproject.toml`을 `tomllib`(3.11 미만은 `tomli`)로 읽는다. 단, 테스트 코드는 3.11 미만 분기도 유지한다.
    - ruff `target-version`, 규칙 목록(`D`, `C90` 포함), `convention = "google"`, `max-complexity = 10`을 확인한다.
    - mypy `strict`, `python_version`, `mypy_path`와 pytest `pythonpath`를 확인한다.
- [X] T002 [P] `addon.xml`을 만든다.
  - id `script.picturelib`, 버전 `0.1.0`, `xbmc.python` 3.0.1(Kodi 20 Nexus, research R20)
  - 확장점(이 순서로 둔다. 첫 확장점이 Kodi의 주 타입이다):
    - `xbmc.service`: `service.py`. 맨 위여야 한다. 주 타입이 스크립트나 플러그인이면 정보창의 Run이 켜지는데, `provides`가 없는 플러그인 소스에서 Run은 아무것도 시작하지 못한다(Tier 2 2026-12-20, research R20 addendum). 대가로 정보창 Type이 "Services"로 보이고 My add-ons의 Services·Context menus에도 나온다
    - `xbmc.python.script`: `default.py`, `<provides>image</provides>`
    - `xbmc.python.pluginsource`: `default.py`, `<provides>`는 두지 않는다(Tier 2 2026-11-16: 두 확장점이 모두 `image`를 선언하면 Picture add-ons에 PictureLib이 두 번 나온다. 사용자 결정)
    - `kodi.context.item`: 메뉴 항목은 US1(T062)과 US4(T109)에서 채운다
    - `xbmc.addon.metadata`: 요약·설명(en_gb, ko_kr). 설명에는 출처를 적지 않는다. GeoNames CC BY 4.0과 Ionicons MIT 출처 표시는 `LICENSE.txt`·README와 `<license>` 한 줄에 둔다(research R10 addendum 2026-12-20, 사용자 결정)
  - 테스트는 `tests/unit/test_resources_xml.py`에 먼저 쓴다(헌법 원칙 IV).
    - id, 버전, `xbmc.python` 3.0.1 import를 확인한다.
    - 확장점 4개의 존재와 `library` 값, 스크립트의 `<provides>image</provides>`와 플러그인 소스에 `<provides>`가 없음을 확인한다.
    - 주 타입(첫 확장점)이 스크립트나 플러그인 소스인데 플러그인 소스에 `<provides>`가 없는 조합이 아님을 확인한다(Run 버튼, Tier 2 2026-12-20).
    - 메타데이터의 두 언어 요약과 GeoNames 출처 문구를 확인한다.
    - 진입점 파일이 실제로 있는지는 T006 이후 T042에서 확인한다.
- [X] T003 [P] plan.md 구조대로 패키지 골격을 만든다.
  - `resources/lib/picturelib/__init__.py`
  - 하위 패키지 `kodi/`, `domain/`, `storage/`, `media/`, `library/`, `lookup/`, `slideshow/`, `transfer/`, `ui/` 각각의
    `__init__.py`
  - `tests/unit/`, `tests/integration/`, `tests/contract/` 각각의 `__init__.py`
  - 테스트는 `tests/unit/test_package_layout.py`에 먼저 쓴다(헌법 원칙 IV). plan.md의 하위 패키지 9개가 모두 import되는지
    확인한다.
- [X] T004 [P] `resources/language/resource.language.en_gb/strings.po`와
  `resources/language/resource.language.ko_kr/strings.po`를 만든다. 내용은 Kodi `.po` 헤더와 30000번대 공통 문자열이다.
  - 애드온 이름
  - 확인, 취소, 오류
  - "대기 중" 작업 창 제목과 본문
  - 재시도 안내 형식 `"{작업} 실패: {이유}. {조치}"`(FR-052)
  - US3 전까지 인자 없는 실행에서 보일 "준비 중" 알림(T042)
  - 테스트는 `tests/unit/test_strings.py`에 먼저 쓴다(헌법 원칙 IV).
    - 두 파일이 `.po` 형식으로 읽히는지 확인한다.
    - 두 파일의 ID 집합이 같고, 모든 ID가 30000–30999 범위인지 확인한다.
    - 이 파일은 T140에서 검사를 더한다.
- [X] T005 [P] `resources/settings.xml`에 Kodi 20 설정 형식(`version="1"`)으로 PRD §7.14 표의 모든 항목과 기본값을
  만든다.
  - 범주: Library, Album, Tools
  - 2026-11-16 Tier 2 변경(사용자 결정, 구현 완료): `system_album_count`는 Library 범주로 옮기고 이름을 "표시할 최근·무작위 항목 수"(en "Number of recent and random items to show", #30615)로 바꿨다. Album 범주에는 `action_albums` 버튼만 남는다(Kodi 설정에는 범주를 열 때 동작을 실행하는 기능이 없다). (2026-11-17에 아래 항목으로 다시 바뀌었다.)
  - 2026-11-17 Tier 2 변경(사용자 결정, 구현은 아래 "설정 화면 재구성" 항목): 구역·들여쓰기·제외 glob 분리·개수 분리·`delete_empty_albums` 이동.
  - 키: `autoupdate`, `autoupdate_confirm_delete`, `scan_exclude_videos`, `exclude_case_sensitive`(2026-12-06, T257), `exclude_file_globs`, `exclude_path_globs`,
    `location_enabled`, `location_geocode`, `recent_album_count`·`random_album_count`(각 50/100/200/500, 기본 100),
    `delete_empty_albums`(Album 범주), `menu_slideshow`(2026-11-26 폴더용 `menu_folder_slideshow`와 앨범용 `menu_album_slideshow`를 하나로 합쳤다, T206), `slideshow_exclude_videos`
    (제목 줄 `exclude_heading`·`count_heading`은 값을 저장하지 않는다)
  - 하위 항목(`└`)은 부모가 켜졌을 때만 활성
  - 실행 항목은 `RunScript(script.picturelib,action=<이름>)`을 호출한다. 이름: `manage_exclusions`, `clean`, `export`,
    `import`, `albums`
  - 문자열은 30600번대
  - 테스트는 `tests/unit/test_settings_xml.py`에 먼저 쓴다(헌법 원칙 IV).
    - XML을 파싱해 키, 형식, 기본값이 PRD §7.14 표와 같은지 확인한다.
    - 하위 항목의 활성 조건, 실행 항목의 `action` 이름을 확인한다.
    - 모든 라벨 ID가 `strings.po`에 있는지 확인한다.
- [X] T006 [P] 진입점 4개를 만든다: `default.py`, `service.py`, `context_library.py`, `context_slideshow.py`.
  - 각 파일은 `resources/lib`를 `sys.path`에 넣고 `picturelib.entry`의 해당 함수(`run_default`, `run_service`,
    `run_context_library`, `run_context_slideshow`)를 부른다.
  - 로직은 넣지 않는다.
  - 테스트는 `tests/unit/test_entry_stubs.py`에 먼저 쓴다(헌법 원칙 IV).
    - 각 진입점을 AST로 검사한다. `resources/lib`를 `sys.path`에 넣는지, 대응하는 `picturelib.entry` 함수 하나만
      부르는지, 다른 로직이 없는지 확인한다.

---

## Phase 2: Foundational (모든 스토리의 선행 조건)

**Purpose**: Kodi fake, 순수 도메인 로직, 저장소(스키마 v1·마이그레이션·백업·쓰기 대기열), Kodi 어댑터, 진입점 분기

**⚠️ CRITICAL**: 이 단계가 끝나기 전에는 어떤 사용자 스토리도 시작하지 않는다.

### Kodi fake (research R18)

- [X] T007 `tests/fakes/fakekodi.py`에 모든 fake가 공유하는 상태를 두고, `reset()`으로 초기화한다. 상태는 다음과 같다.
  - 특수 경로 매핑: `special://profile`, `special://masterprofile`, `special://home`, `special://temp`를 임시 디렉토리로
  - 가짜 SMB 트리: `smb://host/share` → 로컬 디렉토리. 접근 규칙(테스트가 지정):
    - 경로에 자격 증명이 있으면 열림
    - 비밀번호 저장소에 등록된 서버면 열림
    - 그 밖에는 실패
  - 끊긴 Source 목록
  - 애드온 설정 값
  - 홈 창(10000) 속성
  - 다이얼로그 응답 대본(호출 순서대로 반환할 값의 큐)과 호출 기록
  - 실행한 builtin 기록
  - 플러그인 디렉토리 출력 기록
  - 현재 시각과 시간대를 바꿀 수 있는 훅
- [X] T008 [P] `tests/fakes/xbmc.py`를 만든다.
  - `log`와 `LOG*` 상수
  - `executebuiltin`(기록만)
  - `executeJSONRPC`: `Files.GetDirectory`를 fakekodi의 가짜 VFS로 구현한다(research R5 응답 형식).
    - SMB 항목의 `file`은 자격 증명을 지운 경로
    - 접근 불가면 오류 응답
  - `getInfoLabel`
  - `Monitor`(`abortRequested`, `waitForAbort`, `onSettingsChanged` 호출 훅)
  - `getLanguage`
  - 타입 주석 포함
- [X] T009 [P] `tests/fakes/xbmcgui.py`를 만든다.
  - `Window(10000)` 속성 get/set/clear
  - `Dialog`: `ok`, `yesno`(`autoclose` 포함), `select`, `multiselect`, `input`, `numeric`, `browse`(폴더 선택 type 0과
    파일 선택 type 1, 마스크), `notification`, `contextmenu`. 응답은 fakekodi 대본에서 꺼낸다.
  - `DialogProgress`(`create`, `update(percent, message)`, `iscanceled`(대본), `close`)와
    `DialogProgressBG`(`create`, `update(percent, heading, message)`, `isFinished`, `close`)
    - `update` 호출을 모두 `(percent, heading, message)` 기록으로 남긴다.
    - Kodi처럼 0–100 밖의 percent는 막대 숨김으로 기록한다(research R15).
  - `ListItem`: label, path, art, property, `select`/`isSelected`, `getPictureInfoTag()`가 돌려주는 `InfoTagPicture`
    (`setResolution`, `setDateTimeTaken`)
  - `WindowXMLDialog`: `doModal`, `close`, `getControl`, `setFocusId`, `getFocusId`, `onInit`/`onAction`/`onClick`
    - XML은 파싱하지 않는다. 테스트가 control ID별 fake control을 등록한다.
  - fake control: `ControlList`(addItem/reset/getSelectedItem/getSelectedPosition/size/getListItem),
    `ControlButton`(setLabel/setEnabled), `ControlRadioButton`, `ControlLabel`, `ControlImage`
  - `Action` 객체와 `ACTION_*` 상수(R14와 album-manager-ui.md §1의 동작 전부)
- [X] T010 [P] `tests/fakes/xbmcvfs.py`를 만든다.
  - `translatePath`(fakekodi 매핑)
  - `exists`, `listdir`, `mkdirs`, `delete`, `rename`, `Stat`
  - `File`(read, readBytes, seek, size, 쓰기 모드의 `write`, `close`): 가짜 SMB 규칙 적용. 내보내기·가져오기 테스트에
    쓴다(specs-review M-04).
- [X] T011 [P] `tests/fakes/xbmcaddon.py`를 만든다.
  - `Addon`: `getSetting`, `getSettingBool`, `getSettingInt`, `setSetting*`, `getAddonInfo`(`id`, `version`, `path`,
    `profile`), `getLocalizedString`
  - `getLocalizedString`는 저장소의 `en_gb/strings.po`를 읽어 ID를 찾는다. 없는 ID는 예외로 테스트를 실패시킨다.
  - `openSettings`
- [X] T012 [P] `tests/fakes/xbmcplugin.py`를 만든다.
  - `addDirectoryItem`, `addDirectoryItems`, `endOfDirectory(succeeded=...)`, `setContent`,
    `setPluginCategory`, `addSortMethod`
  - 모든 호출을 fakekodi에 기록한다.
- [X] T013 `tests/conftest.py`를 만든다.
  - 모든 테스트 전에 `fakekodi.reset()`을 부른다.
  - 제공 fixture:
    - `kodi`: 상태 조작 헬퍼
    - `library_db`: 임시 `addon_data`에 스키마 v1 DB를 연 연결
    - `make_source(tree, kind="local"|"smb", credentials="inline"|"store")`: `sources.xml`을 쓰고 파일 트리를 만든다
    - `jpeg_bytes(...)`: 테스트용 JPEG 바이트를 만든다(EXIF 날짜, 방향, 크기, GPS 지정)
    - `mp4_bytes(creation_time, moov_at_end)`: 테스트용 MP4 바이트를 만든다
- [X] T014 [P] `tests/unit/test_layering.py`를 만든다.
  - `resources/lib/picturelib/**`의 import를 AST로 검사한다.
    - `xbmc*`는 `kodi/`에서만 import
    - `sqlite3`는 `storage/`에서만 import
    - `domain/`은 `kodi`, `storage`, `library`, `lookup`, `ui`를 import하지 않음
  - `ui/`와 `lookup/`에 SQL 키워드가 든 문자열 리터럴(`SELECT `, `INSERT `, `UPDATE `, `DELETE `)이 없는지 검사한다.

### 도메인 로직 (순수 함수, 테스트 먼저)

- [X] T015 [P] `tests/unit/test_paths.py`를 작성한다(research R6, PRD §4.1, §4.3).
  - 동일성 키 정규화:
    - NFC·NFD
    - 스킴·호스트 소문자, 포트 유지
    - `user:pass@` 제거
    - 후행 구분자 제거
    - Windows `c:\a\b` → `C:/a/b`
    - 퍼센트 인코딩 유지
    - 경로 대소문자 유지
  - 세그먼트 단위 포함 관계: `/Photos` ⊅ `/Photos2`
  - 파일을 포함하는 모든 Source 선택(`containing_roots`). 2026-11-12 변경(PRD §4.1, research R6): 앞서 "가장 긴 기준 Source 선택"이었으나 레코드를 Source마다 두므로
    바뀌었다. 코드 반영은 T148·T151
  - 상대 경로 분리(Source마다)
  - 폴더 단계: PRD §4.3 예, 루트 바로 아래 파일, 6단계 이상
  - 실행 시 접근 경로 결합: 루트 구분자 유지, 자격 증명 루트
  - 폴더 범위 조건 경계값(data-model §3 `picture` 아래 설명)
- [X] T016 [P] `tests/unit/test_natural_sort.py`를 작성한다(research R7, FR-053).
  - `IMG_9` < `IMG_10`
  - `a.jpg` < `B.jpg`
  - 앞의 0(`img007`)
  - 세그먼트 우선: `a/z` < `a b/c`
  - 짧은 경로가 먼저
  - 대소문자만 다른 두 경로는 NFC 코드포인트 순
  - 키를 바이트 비교한 결과가 위 순서와 같음
  - 숫자 길이 경계: 99자리 < 100자리, 255자리 숫자 이름도 순서가 맞음(R7의 3자리 길이)
- [X] T017 [P] `tests/unit/test_names.py`를 작성한다(PRD §7.5, data-model §5).
  - 앞뒤 공백 제거 후 저장값
  - 빈 값 거부
  - 표시 폭: CJK 20자 = 40, 21자 거부, 영문 40자, 결합 문자 0
  - 비교 키는 NFC + casefold
  - 가져오기용 접미사: `" (2)"`를 붙이며 폭 40을 넘으면 이름 부분을 자름
  - 사용자 공개 ID(소문자 UUID)와 시스템 ID 정규식
- [X] T018 [P] `tests/unit/test_redact.py`를 작성한다.
  - 임의 문자열 안의 `스킴://user:pass@host` 형태를 `스킴://<CRED>@host`로 가림
  - 여러 개, 사용자 이름만 있는 경우, 퍼센트 인코딩된 비밀번호
  - 자격 증명이 없는 문자열은 그대로
- [X] T019 [P] `tests/unit/test_times.py`를 작성한다(research R8).
  - `YYYY-MM-DD HH:MM:SS` 형식 지정
  - EXIF `2024:05:03 11:58:21` 파싱, 잘못된 값은 None
  - MP4 1904 기준 초 → 현지 시각: fakekodi 시간대 훅으로 `TZ` 변경. 0은 None.
  - `within_days N`의 시작 날짜 계산
- [X] T020 T015·T016을 통과시키는 `resources/lib/picturelib/domain/paths.py`를 구현한다.
  - `identity_key(path)`
  - `strip_credentials(path)`
  - `is_under(root, path)`
  - `pick_source_root(roots, path)`: 2026-11-12 변경(PRD §4.1, research R6): `containing_roots(roots, path)`(포함하는 모든 루트)로 바꾼다(T151)
  - `relative_path(root, path)`
  - `folder_levels(root, rel_path)` → `(f1..f5, last)`
  - `access_path(source_access_root, rel_path)`
  - `path_sort_key(path)`
  - `name_sort_key(name, path)`
  - `folder_range(folder_key)`
- [X] T021 [P] T017을 통과시키는 `resources/lib/picturelib/domain/names.py`를 구현한다.
  - `normalize_name`, `display_width`, `validate_album_name`(오류 코드 반환), `cmp_key`, `with_suffix`,
    `new_public_id`, `is_system_id`, `is_user_id`
- [X] T022 [P] T018을 통과시키는 `resources/lib/picturelib/domain/redact.py`를 구현한다(`redact(text)`).
  - 2026-11-12(사용자 수용): scheme은 최대 32자(`[A-Za-z][A-Za-z0-9+.\-]{0,31}`)로 제한한다. 적대적인 플러그인 쿼리 값처럼 영문자가
    길게 이어지는 입력에서 정규식이 제곱 시간으로 느려져 로그가 수십 초 멈추는 것을 막으려는 것이다. 실제 scheme은 이보다 짧다.
- [X] T023 [P] T019를 통과시키는 `resources/lib/picturelib/domain/times.py`를 구현한다.
  - `format_local`, `now_local`, `parse_exif_datetime`, `mp4_epoch_to_local`, `days_ago_date`
  - `time.localtime`을 써서 Kodi 시간대를 따른다(R8).

### 저장소 (테스트 먼저)

- [X] T024 [P] `tests/integration/test_db.py`를 작성한다(research R2, data-model §7).
  - 연결 PRAGMA: `foreign_keys=1`, `journal_mode=wal`, `busy_timeout=5000`
  - `sqlite3.sqlite_version`이 3.31 미만으로 보이게 패치하면 `UnsupportedSqliteError`
  - DB 경로가 `special://profile/addon_data/script.picturelib/MyPictures.db`를 번역한 값
  - `user_version`이 최신보다 크면 `DowngradeError`를 내고 파일을 바꾸지 않음
  - 새 DB는 v1로 생성
  - 부트스트랩 동시성(research R16): 두 연결이 동시에 새 DB 또는 옛 버전 DB를 열면 한쪽만 생성·백업·마이그레이션하고,
    다른 쪽은 기다린 뒤 새 버전을 읽음. 백업 파일은 1개. `write_job` 표 없이 동작함.
  - 쓰기 잠금을 60초 동안 얻지 못하면 "DB 사용 중" 오류(시각 훅)
- [X] T025 [P] `tests/integration/test_schema_v1.py`를 작성한다(data-model §3, §4).
  - 모든 표·인덱스 존재
  - `picture.rep_date` 생성 열
  - CHECK 제약: `media_type`, `location_state`, 앨범 이름과 유형, 구성원 정확히 하나, `limit_count` 1–10000,
    괄호 0–4
  - 트리거:
    - `album_member.album_id`는 standard만
    - `member_album_id`는 standard·smart만이고 자기 자신 불가
    - `smart_album`은 smart만
  - FK 동작:
    - 사진 삭제 → 사진 구성원 CASCADE, 포스터 SET NULL
    - 앨범 삭제 → 구성원·참조 구성원·참조 조건 CASCADE
  - `name_key` 부분 UNIQUE, 사용자 앨범의 `name_key` 필수 `CHECK`
  - `smart_category.position`이 범주별 고정값이 아니면 `CHECK` 위반
  - `picture_view` 존재
  - 시스템 앨범 5개가 PRD §7.6 공개 ID와 `system_def_version`으로 생성됨
- [X] T026 [P] `tests/integration/test_migrations.py`를 작성한다(research R16, data-model §7).
  - 마이그레이션 전 백업 파일 생성: 이름 형식 `MyPictures-<YYYYMMDD-HHMMSS>-<이유>.db`, 최근 3개만 유지
  - 백업 실패 시 마이그레이션을 시작하지 않음
  - 가짜 v2 마이그레이션이 중간에 실패하면 롤백되고 `user_version`이 그대로
  - 백업 파일을 열면 원래 데이터가 있음(AC 12)
- [X] T027 [P] `tests/integration/test_write_jobs.py`를 작성한다(research R3, data-model §6.2, AC 11).
  - 한 프로세스를 흉내 내는 두 연결로 검사한다.
    - 요청 순서대로 실행권을 얻음
    - `running`이 있으면 대기
    - 대기 작업 취소 → `cancelled`
    - 홈 창 하트비트(`PictureLib.Job.<id>.Alive`)가 30초 넘게 갱신되지 않으면 다음 확인자가 `failed`로 바꾸고 다음
      작업 진행. 시간은 fakekodi 시각 훅으로 조작
    - 실행 중인 작업이 30초 넘게 쓰기 트랜잭션을 쥐고 있어도, 하트비트 속성이 갱신되는 동안에는 대기 중인 확인자가
      `failed`로 바꾸지 않음(specs-review H-02)
    - 확인자는 쓰기 잠금을 얻은 뒤 하트비트를 다시 읽어 판단함: 잠금을 기다리는 사이 작업이 끝나면 `failed`로 바꾸지 않음
    - 단일 트랜잭션 작업은 결과와 `succeeded`가 같은 트랜잭션에서 커밋됨
    - 세션 ID가 다른 `queued`·`running` → `discarded`
  - 끝난 행은 최근 100개만 유지
  - `error`에 자격 증명이 가려져 저장됨
  - 쓰기 작업 실행 중에도 다른 연결의 읽기가 막히지 않음(WAL)
- [X] T028 T024를 통과시키는 `resources/lib/picturelib/storage/db.py`를 구현한다.
  - `connect(path)`
  - `open_library()`: 경로 결정, 버전 검사, 필요 시 research R16 부트스트랩 절차로 생성·마이그레이션
  - `UnsupportedSqliteError`, `DowngradeError`
  - `transaction(conn, immediate=False)` 컨텍스트 매니저
- [X] T029 T025를 통과시키는 `resources/lib/picturelib/storage/schema.py`를 구현한다.
  - data-model §3의 DDL v1 전체, 인덱스, 트리거, `picture_view`
  - 시스템 앨범 5개 삽입(`SYSTEM_ALBUMS` 정의 버전 1)
- [X] T030 T026을 통과시키는 `resources/lib/picturelib/storage/backup.py`와
  `resources/lib/picturelib/storage/migrations.py`를 구현한다.
  - `backup(conn, reason)`: `Connection.backup`
  - `migrate(conn, target)`: 버전별 함수 목록. 호출자(`open_library`)가 쥔 `BEGIN IMMEDIATE` 트랜잭션 안에서 실행
  - 백업은 잠금을 쥔 연결이 아니라 별도 읽기 연결로 만든다(research R16)
- [X] T031 T027을 통과시키는 `resources/lib/picturelib/storage/jobs.py`를 구현한다.
  - `enqueue(kind, label, session)`
  - `try_acquire(job_id, session)`: `BEGIN IMMEDIATE`
  - `finish(status, error)`: 단일 트랜잭션 작업은 작업 트랜잭션 안에서 부를 수 있게 한다
  - `cancel`
  - `reap(session, now, alive_at)`: 쓰기 잠금을 얻은 뒤 `alive_at(job_id)`(홈 창 하트비트 시각, 호출자가 `kodi` 계층에서
    주입)를 다시 읽어 stale → failed, 다른 세션 → discarded. `storage`는 `kodi`를 import하지 않는다
  - `prune(100)`
  - `position_in_queue`

### Kodi 어댑터 (테스트 먼저)

- [X] T032 `tests/integration/test_kodi_adapters.py`를 작성한다.
  - 로그 함수가 메시지를 `redact`하고 `[script.picturelib]` 접두사를 붙임
  - 설정 접근자가 T005의 키와 형식을 돌려줌
  - VFS 래퍼: 경로 번역, 파일 앞부분 읽기 크기 제한
  - JSON-RPC 래퍼: `Files.GetDirectory` 응답을 `(파일명, lastmodified, size, is_dir)`로 바꾸고, 오류를
    `DirectoryUnavailable`로 변환
  - 세션 ID: 비어 있으면 UUID 생성, 있으면 재사용
  - `PictureLib.LibraryVersion` 갱신: 새 UUID. 같은 초 안에 두 번 갱신해도 값이 다름(research R12)
  - 작업 하트비트 속성 `PictureLib.Job.<id>.Alive` 쓰기·읽기·지우기
  - 알림·확인·진행 창 래퍼가 `strings.po` ID로 문자열을 가져옴
  - 진행률 래퍼(research R15):
    - 퍼센트는 `floor(처리 수 × 100 / 전체 수)`. 전체가 0이면 100. 100은 단계가 끝났을 때만.
    - 모달 창 문구 첫 줄 `<단계>`, 둘째 줄 `1,234 / 2,900`과 현재 폴더 이름
    - 백그라운드 창은 제목 `PictureLib: <단계>`, 문구는 건수만
    - 어느 창이든 문구에 숫자 퍼센트(`NN%`)가 없음(PRD §9.2)
    - 전체를 모르는 단계는 percent `-1`과 확인 건수
    - 퍼센트가 같으면 0.2초 안의 갱신을 건너뜀(시각 훅)
    - 문구에 자격 증명이 없음
- [X] T033 [P] `resources/lib/picturelib/kodi/log.py`를 구현한다(`debug`, `info`, `warning`, `error`. 항상 `redact` 적용).
- [X] T034 [P] `resources/lib/picturelib/kodi/settings.py`를 구현한다(T005 키별 형식 있는 접근자와 `glob_patterns()` 분리).
- [X] T035 [P] `resources/lib/picturelib/kodi/vfs.py`를 구현한다.
  - `translate`, `exists`, `read_head(path, max_bytes)`, `read_range`
  - `read_text(path)`: `sources.xml`용
  - `write_text_atomic(folder, final_name, chunks)`: 임시 파일에 쓰고 `rename`. 실패·취소 시 임시 파일 삭제. 같은 이름이
    있으면 `-2`, `-3` 접미사(export-format §1)
- [X] T036 [P] `resources/lib/picturelib/kodi/jsonrpc.py`를 구현한다.
  - `get_directory(access_path)`(research R5 매개변수)
  - `DirectoryUnavailable`
- [X] T037 [P] `resources/lib/picturelib/kodi/session.py`를 구현한다(`session_id()`, `bump_library_version()`,
  `set_home_property`/`get_home_property`).
- [X] T038 [P] `resources/lib/picturelib/kodi/ui.py`를 구현한다.
  - `tr(id)`
  - `notify`, `ok`, `yes_no`(`autoclose`), `select`, `multi_select`, `text_input`, `number_input`, `browse_folder`,
    `browse_file(mask)`(가져오기 파일 선택)
  - `progress()`와 `background_progress()`: 컨텍스트 매니저. 둘 다 같은 진행률 인터페이스를 돌려준다(T032 진행률 래퍼).
    - `stage(name_id, total=None)`
    - `advance(n=1, detail=None)`
    - `cancelled()`: 모달 창만 해당
  - `error_with_action(job_label, reason, action_id)`(FR-052)
- [X] T039 [P] `resources/lib/picturelib/kodi/plugin.py`를 구현한다.
  - `handle`, `add_items`, `end(succeeded)`, `set_content("images")`
  - `ListItem` 생성 헬퍼: `InfoTagPicture` 설정
  - `run_builtin(command)`

### 쓰기 작업 실행기와 진입점

- [X] T040 `tests/integration/test_writer.py`를 작성한다(PRD §7.1, research R3, R15).
  - `run_write_job`이 대기 중이면 "대기 중" 진행 창을 띄우고 1초마다 다시 확인
  - 대기 창에서 취소 → 작업 함수가 실행되지 않고 `cancelled`
  - 실행 중 2초마다 홈 창 하트비트 갱신(시각 훅). `finish`가 커밋된 뒤에 하트비트가 멈추고 속성이 지워짐
  - 예외 → `failed`와 FR-052 형식 오류 표시
  - 성공 시 `PictureLib.LibraryVersion` 변경
  - 같은 프로세스의 두 번째 요청은 첫 작업 뒤에 실행
- [X] T041 T040을 통과시키는 `resources/lib/picturelib/library/writer.py`를 구현한다.
  - `run_write_job(kind, label_id, fn, *, bump_version=True)`
  - 하트비트는 `threading.Timer`로 홈 창 속성 `PictureLib.Job.<id>.Alive`에 기록한다. DB에는 쓰지 않는다(research R3,
    SQLite 쓰기 잠금과 무관하게 하기 위함). `finish` 커밋 뒤에 타이머를 멈추고 속성을 지운다.
- [X] T042 `tests/integration/test_entry.py`를 작성한다.
  - `run_default`가 `sys.argv[0]`이 `plugin://`이면 `lookup.router`로 보냄
  - `action=<이름>`이면 해당 스크립트 동작으로 보냄
  - `addon.xml`을 파싱해 확장점 4개(`xbmc.python.script`, `xbmc.python.pluginsource`, `xbmc.service`,
    `kodi.context.item`)가 가리키는 진입점 파일이 저장소에 있는지 확인. 검사는 `tests/unit/test_resources_xml.py`에 둔다.
  - 인자가 없으면 앨범 목록을 엶. US3 전까지는 "준비 중" 알림.
  - DB를 열 수 없으면(`DowngradeError`, `UnsupportedSqliteError`) 알림을 1회 띄움. 플러그인 경로는
    `succeeded=False`(external-lookup §3).
  - `run_service`가 세션 ID를 초기화
- [X] T043 T042를 통과시키는 `resources/lib/picturelib/entry.py`를 구현한다.
  - 동작 표(action 이름 → 함수)를 두고, 각 스토리가 항목을 추가한다.
  - `run_service`: 세션 ID 초기화, `xbmc.Monitor` 루프

**Checkpoint**: fake 위에서 DB를 열고, 쓰기 작업을 직렬화하고, 진입점이 분기한다. 사용자 스토리를 시작할 수 있다.

---

## Phase 3: User Story 1 - 사진 라이브러리 만들기 (Priority: P1) 🎯 MVP

**Goal**: Picture Source나 하위 폴더를 재귀 스캔해 사진을 등록한다. 컨텍스트 메뉴로 추가·제거하고, glob 패턴·제외
경로·비디오 제외를 적용한다(PRD §7.2, §7.3).

**Independent Test**: 테스트 Source를 스캔한 뒤 다음을 확인한다.
- 등록 건수와 폴더 단계
- 반복 스캔과 경로 표기 차이에 중복이 없음
- 제외 규칙이 적용됨

### Tests for User Story 1 ⚠️ 먼저 작성하고 실패를 확인한다

- [X] T044 [P] [US1] `tests/unit/test_exif.py`를 작성한다(research R9).
  - JPEG 빅·리틀 엔디언: `DateTimeOriginal`, `Orientation`, `PixelX/YDimension`, 없으면 SOF 크기
  - GPS 위·경도: 남·서 반구 부호, (0,0)은 값 없음(data-model §5)
  - 잘린 IFD와 손상된 오프셋: 해당 필드만 None, 예외 없음
  - 128 KiB 밖의 APP1은 읽지 않음
  - PNG·GIF·BMP 헤더 크기
- [X] T045 [P] [US1] `tests/unit/test_mp4.py`를 작성한다(research R8).
  - `mvhd` v0(32비트)·v1(64비트)
  - `moov`가 파일 끝에 있음
  - 큰 `mdat` 건너뛰기(size=1 64비트 크기, size=0 끝까지)
  - `creation_time`=0 → None
  - 잘린 파일 → None
  - MOV 동일 처리
  - MKV는 읽지 않음
- [X] T046 [P] [US1] `tests/unit/test_exclusions.py`를 작성한다(PRD §7.3.3).
  - glob 문법: `*`는 `/`를 넘지 않음, `?`, `[...]`, `**`는 0개 이상 폴더
  - 대소문자 구분
  - `/` 없는 패턴은 파일명에, 있는 패턴은 기준 루트 기준 상대 경로에 대조
  - 맨 앞의 `/` 하나는 무시하고 경로 패턴으로 다룸(2026-11-11 추가): `/2024/*.jpg`는 `2024/a.jpg`만 제외하고
    `yerar/2024/a.jpg`·`2024/Seoul/a.jpg`는 제외하지 않음, `/a.jpg`는 루트의 `a.jpg`만, `//2024/*.jpg`는 아무것도
    제외하지 않음, `/**`는 루트 아래 전부
  - 기본값 `folder.jpg`(대소문자 구분 꺼짐)가 `folder.jpg`·`Folder.JPG`를 제외(2026-12-06 T257 전의 기본값은 `folder.[jJ][pP][gG]|...`)
  - 잘못된 패턴(`[abc`)은 오류 목록으로 돌려주고 나머지 패턴은 적용
  - 제외 경로: 동일성 키로 정확히 대조, 폴더면 하위 전체, `*`·`[` 문자를 패턴으로 해석하지 않음
- [X] T047 [P] [US1] `tests/integration/test_sources.py`를 작성한다(research R4).
  - 프로필에 `sources.xml`이 있으면 그것을, 없으면 마스터 프로필 것을 씀
  - `<pictures>`만 읽음
  - `multipath://`를 경로별로 분리(URL 인코딩 해제)
  - `special://` 번역
  - `plugin://`, `upnp://`, `addons://`, `*db://`는 건너뛰고 목록으로 반환
  - 루트마다 동일성 키와 접근 루트(자격 증명 포함)를 함께 제공
  - 중첩 Source에서 파일을 포함하는 모든 루트 선택(2026-11-12 변경, PRD §4.1·research R6. 앞서 "가장 긴 루트 선택", T148·T151)
- [X] T048 [P] [US1] `tests/unit/test_geocode.py`를 작성한다(research R10).
  - 테스트용 소형 데이터 파일로 검사한다.
    - 최근접 도시
    - 50 km 밖이면 국가·도시 None
    - 1° 격자 경계(경도 ±180 넘김, 극지방)
  - 국가명은 `countryInfo` 영문명
- [X] T049 [US1] `tests/integration/test_scan.py`를 작성한다(AC 1–4, FR-012, FR-013, FR-017, FR-055).
  - 로컬과 가짜 SMB Source(인라인 자격 증명, 저장소 자격 증명)를 재귀 스캔
    - 지원 확장자(대소문자 무시)만 등록
    - 추가·갱신·제외·실패 건수
  - 재스캔 시 추가 0
  - 같은 파일을 NFD·대문자 스킴·후행 `/` 경로로 스캔해도 한 Source에서 1레코드
  - `/Photos`와 `/Photos2`가 각자 루트
  - 폴더 단계와 `last_folder` 저장
  - 다시 처리하는 경우:
    - `lastmodified`가 바뀐 레코드만 다시 처리
    - 위치 설정이 바뀌어 `location_state`가 다른 레코드만 다시 처리. 0이면 위치 열을 비우고, 1이면 국가·도시를
      비움(data-model §6.1).
  - 2026-11-12 변경(PRD §4.1, research R6): 중첩 Source는 Source마다 레코드를 둔다(T149가 이 테스트들을 바꾼다).
    - `/Photos`와 `/Photos/Trip`에서 `/Photos`를 스캔하면 `Trip`의 파일이 두 Source의 레코드 하나씩으로 등록됨(폴더 단계는 레코드의
      소속 Source 루트부터)
    - 나중에 Source를 추가한 뒤 스캔하면 이미 레코드가 있는 파일에도 새 Source의 레코드가 만들어지고, 기존 레코드는 바뀌지 않음
    - Source를 제거해도 레코드는 그대로(소속이 바뀌지 않음). 같은 파일의 다른 Source 소속 레코드도 그대로(FR-012)
    - glob은 Source마다 그 루트 기준 상대 경로로 판정: 한 Source에서는 제외되고 다른 Source에서는 등록될 수 있음
  - 배치 커밋 후 취소(진행 창 `iscanceled`)해도 처리분 유지. 진행 중이던 배치는 롤백(research R15 취소 표)
  - 제외 적용:
    - "스캔 시 비디오 클립 제외"가 켜지면 비디오를 새로 등록하지 않고, 기존 비디오는 유지
    - glob·제외 경로 제외 건수
    - 잘못된 패턴 알림 1회
  - 메타데이터:
    - 비디오 `taken_at`이 fakekodi 시간대를 따름
    - 손상 EXIF는 실패 건수에 들어가지 않음
  - 자격 증명이 DB의 어떤 열에도 없음(`'@'` 검색)
  - 가상 경로 Source 건너뜀 알림
  - 성공 후 `LibraryVersion` 변경
  - 진행률(research R15):
    - 폴더 확인 단계는 percent `-1`과 확인 건수
    - 처리 단계의 percent는 줄지 않고 100으로 끝나며, 문구에 `NN%`가 없음
    - 폴더당 `Files.GetDirectory` 호출이 한 번뿐(두 단계가 나열 결과를 공유)
    - 폴더 확인 단계에서 취소하면 DB 변경 없음
- [X] T050 [US1] `tests/integration/test_remove.py`를 작성한다(AC 5, FR-014, FR-015, FR-021).
  - 사진 하나 제거
    - 레코드 삭제, 원본 파일 존재
    - 그 사진의 구성원 삭제, 포스터 해제
  - 폴더 제거
    - 경로 아래 레코드 일괄 삭제
    - 등록 사진이 남지 않은 폴더 구성원 삭제, 다른 폴더 구성원 유지
  - "앞으로도 추가하지 않음"
    - `exclusion_path`에 file·folder로 추가
    - 다음 스캔에서 제외 건수로 보고
  - 선택 없이 제거하면 다음 스캔에서 다시 등록
  - 제외 경로 관리에서 해제한 뒤 재스캔하면 등록
  - 원본 파일과 폴더의 목록·수정 시각이 전후로 같음(SC-004)
- [X] T051 [US1] `tests/integration/test_context_library.py`를 작성한다(PRD §7.3.2).
  - fake `sys.listitem`(research R20) 경로로 대상을 판별하고, 다이얼로그 대본으로 선택지 목록을 검증한다.
    - 미등록 사진: "PictureLib에 추가"만
    - 등록 사진: "PictureLib에서 제거"만
    - Source·폴더: "재귀 스캔", "PictureLib에서 제거"
    - 어떤 Source에도 속하지 않는 경로: 안내 후 종료
  - 제거 확인 창에 "앞으로도 추가하지 않음" 선택지
  - 제거 확인 창에 삭제 요약(삭제될 레코드 수, 구성원이 줄어드는 표준 앨범). 요약을 만들어도 DB가 바뀌지 않음.
  - 요약 계산, 확인 창, 삭제가 `remove` 쓰기 작업 하나 안에서 일어남. 확인 창이 열려 있는 동안 다른 쓰기 요청은
    대기함. 확인 창은 자동으로 닫지 않음(`autoclose` 없음, research R3 6번).
    함께 삭제될 앨범 항목은 US3(T087)·US5(T114)에서 검사한다.
  - 모든 쓰기는 `run_write_job` 경유

### Implementation for User Story 1

- [X] T052 [P] [US1] T044를 통과시키는 `resources/lib/picturelib/media/exif.py`를 구현한다.
  - `read_image_info(head_bytes, extension)` → `ImageInfo(taken_at, orientation, width, height, latitude, longitude)`
- [X] T053 [P] [US1] T045를 통과시키는 `resources/lib/picturelib/media/mp4.py`를 구현한다.
  - `read_creation_time(reader)`: reader는 `read_range(offset, size)`와 `size`를 가진 프로토콜이며 `kodi/vfs`가
    제공한다.
- [X] T054 [P] [US1] 개발 도구 `tools/build_geonames.py`와 데이터 파일 `resources/data/geonames-cities15000.tsv.gz`를 만든다.
  - 도구는 사용자가 내려받은 `cities15000.txt`와 `countryInfo.txt`를 인자로 받아 데이터 파일을 만든다.
    - 열: 이름, 국가 코드, 위도, 경도
    - 머리말에 국가 코드→영문 국가명 표와 CC BY 4.0 출처
  - 도구는 패키징에서 제외한다.
  - 결과 파일이 research R10의 크기 기준(압축 2 MB 이하)을 넘으면 도구가 경고한다.
  - 테스트는 `tests/unit/test_build_geonames.py`에 먼저 쓴다(헌법 원칙 IV).
    - 몇 줄짜리 입력 파일로 변환 결과의 열, 국가명 표, 출처 머리말을 확인한다.
    - `media/geocode.py`가 결과를 읽을 수 있는지 확인한다.
- [X] T055 [US1] T048을 통과시키는 `resources/lib/picturelib/media/geocode.py`를 구현한다.
  - `Geocoder.load(path)`: 지연 로드, 1° 격자 인덱스
  - `lookup(lat, lon)` → `(country, city) | None`. 하버사인 거리 50 km.
- [X] T056 [P] [US1] T046을 통과시키는 `resources/lib/picturelib/library/exclusions.py`를 구현한다.
  - `compile_globs(text)` → `(matchers, invalid)`
  - `is_excluded(rel_path, file_name, identity_key, globs, exclusion_keys)`
  - `fnmatch`를 쓰지 않고 PRD §7.3.3 문법을 정규식으로 변환한다.
- [X] T057 [P] [US1] T047을 통과시키는 `resources/lib/picturelib/library/sources.py`를 구현한다.
  - `load_sources()` → `list[SourceRoot(identity_root, access_root, label)]`과 건너뛴 가상 경로 목록
  - `root_for(identity_key)`: 2026-11-12 변경(PRD §4.1, research R6): `roots_for(identity_key)`(포함하는 모든 루트)로 바꾼다(T151)
- [X] T058 [US1] `resources/lib/picturelib/storage/pictures.py`를 구현한다.
  - `upsert_picture(record)`: `identity_key` 기준. 2026-11-12 변경(PRD §4.1, research R6): `(source_root, identity_key)` 기준(T148·T151)
  - `get_by_key`, `keys_under(folder_key)`, `iter_by_source(root)`: 2026-11-12 변경(PRD §4.1, research R6): 같은 키의 레코드가 여럿일 수 있어 `get_by_key`는
    레코드 목록을 돌려준다(T151)
  - `delete_pictures(ids)`: 같은 트랜잭션에서
    - FK가 사진 구성원 CASCADE, 포스터 SET NULL
    - 애플리케이션이 등록 사진이 남지 않은 `folder_path` 구성원 삭제
    - 삭제된 앨범 구성원 수를 앨범별로 반환
  - `update_source_root(...)`: 기준 Source가 바뀌면 다시 계산. 2026-11-12 변경(PRD §4.1, research R6): 소속이 바뀌는 일이 없으므로 없앤다(T151)
  - 모든 SQL을 매개변수화한다.
- [X] T059 [US1] `resources/lib/picturelib/storage/exclusions.py`를 구현한다(`add(identity_key, kind)`, `remove`,
  `list_all`, `all_keys`).
- [X] T060 [US1] T049를 통과시키는 `resources/lib/picturelib/library/scan.py`를 구현한다.
  - `scan(targets, progress)`는 두 단계로 진행한다(research R15).
    - 1단계 폴더 확인:
      - 폴더마다 `kodi.jsonrpc.get_directory`
      - 파일명을 루트와 다시 결합(research R5)
      - 제외 판정
      - 처리할 파일 목록(파일명, `lastmodified`, 크기)을 메모리에 만든다
    - 2단계 처리: 목록 순서대로 처리하고 파일마다 `progress.advance`
    - 신규·수정 시각 변경·`location_state` 불일치만 메타데이터 읽기: 이미지는 `read_head` 128 KiB, 비디오는
      `mp4`
    - 위치 설정에 따라 geocode
    - 배치(예: 200건) 커밋
    - Source 구성 변화 시 기준 Source 다시 계산. 2026-11-12 변경(PRD §4.1, research R6): 찾은 파일마다 그 파일을 포함하는 현재 Source 각각의 레코드를 만든다(제외 판정도
      Source마다). 기존 레코드의 소속은 바꾸지 않는다(T152)
  - 결과 `ScanResult(added, updated, excluded, failed, invalid_globs, skipped_sources)`. 2026-11-12 변경(PRD §7.3.1): 건수는 파일 단위이고 알림에서 숫자
    뒤에 단위를 붙인다(T155)
  - `run_write_job("scan", ...)`으로 실행한다.
- [X] T061 [US1] T050을 통과시키는 `resources/lib/picturelib/library/deletion.py`와 `resources/lib/picturelib/library/remove.py`를
  구현한다.
  - `deletion.py`는 제거·정리·자동 업데이트가 함께 쓰는 삭제 요약이다(PRD §7.3.2, §7.4.2).
    - `plan_deletion(picture_ids)` → `DeletionPlan(record_count, affected_albums, albums_to_delete)`
    - 계산 방법: 트랜잭션 안에서 실제 삭제 경로(`storage/pictures.delete_pictures`와 등록된 삭제 후처리)를 실행하고,
      결과를 모은 뒤 롤백한다. 그래서 요약과 실제 삭제 결과가 같다.
    - 삭제 후처리 등록 구조를 둔다. "빈 앨범 자동 삭제"는 US3(T093)에서 등록한다. 그 전까지 `albums_to_delete`는
      빈 목록이다.
    - `format_summary(plan)`: 확인 창 문구
  - `remove.py`:
    - `add_picture(path)`: `run_write_job("add", ...)`으로 실행한다.
    - 2026-11-12 변경(PRD §4.1, research R6): `add_picture(path)`는 그 파일을 포함하는 모든 Source의 레코드를 만들고, `remove_paths`는 경로 아래 모든 Source의 레코드를
      삭제한다(T152).
    - `remove_paths(keys)`: `run_write_job("remove", ...)` 하나 안에서 `plan_deletion` → 확인 창(자동으로
      닫지 않음) → 삭제 순서로 한다(research R3 6번). 확인 창은 3버튼(`yesnocustom`)이다: 제거 / 제거하고 다시 추가하지 않음
      / 취소. 확인 창이 작업 안에서 열려야 하므로 "다시 추가하지 않음"은 인자가 아니라 이 창의 선택으로 받고, 선택하면 삭제와 같은
      트랜잭션에서 제외 경로에 더한다(2026-11-12, 구현이 확정한 시그니처).
  - 결과 알림
- [X] T062 [US1] T051을 통과시키는 `resources/lib/picturelib/ui/context_library.py`와 `entry.run_context_library`를
  구현하고, `addon.xml`에 `kodi.context.item` "PictureLib…" 메뉴를 추가한다.
  - `visible`: `ListItem.IsFolder` 또는 그림 파일이며 Picture 창일 때(`Window.IsActive(pictures)`). infobool 근거는
    research R20.
- [X] T063 [US1] 설정 "제외 경로 관리"를 구현한다.
  - `resources/lib/picturelib/ui/exclusions.py`: 목록을 `multi_select`로 보이고 고른 항목 해제. 해제는
    `run_write_job("exclusion_edit", ...)`으로 한다.
  - `entry.py` 동작 표에 `manage_exclusions` 추가
  - 테스트는 `tests/integration/test_exclusions_ui.py`에 먼저 쓴다.
- [X] T064 [US1] US1 문자열(30100번대)을 `resources/language/resource.language.en_gb/strings.po`와
  `resources/language/resource.language.ko_kr/strings.po`에 추가한다.
  - 스캔 단계 이름("폴더 확인", "처리"), 진행 문구 형식(`{done} / {total}`, 확인 건수), 결과
  - 제외 건수, 잘못된 패턴
  - 메뉴 라벨, 제거 확인, 가상 Source 건너뜀
  - 삭제 요약(`library/deletion.format_summary`): 레코드 수, 구성원이 줄어드는 앨범, 함께 삭제될 앨범
- [X] T065 [US1] Tier 2: quickstart Q1–Q4와 §4의 R4·R5·R6·R8·R10(오프라인 역지오코딩)·R15(진행률 표시) 항목을 실기기에서 확인한다. R10은 research R10의 판정
  기준(크기, 성능, 정확도, 출처 표시)으로 판정하고, 미달이면 R10의 대응(데이터 교체 또는 제한사항 문서화)을 따른다. 결과를 `specs/001-picturelib/research.md`에
  날짜를 붙인 addendum으로 기록한다. 어긋나면 AGENTS.md Tier 2 워크플로를 따른다.
  - 진행(2026-11-24, 사용자, 개발 PC Kodi 21.3·Estuary): Q1(11-23), Q2, Q3 통과. Q3에서 제거 확인 창의 문구·단추 순서와 제외 경로 창(Enter·Space·0, 고정 안내) 수정 요청이 나와 T191, T192로 올렸다(확인은 quickstart Q3a). Q4 중 SMB Source의 스캔·등록과 시간은 성능 게이트(T162, research R19 addendum)에서 했다. 그때 자격 증명은 Kodi 비밀번호 저장소로 넣었고 경로에 자격 증명을 넣은 Source는 측정에서 뺐다(2026-11-14 결정). Q3a와 Q4(자격 증명, AC 10)는 11-24에 통과했다(research R4 addendum 2026-11-24). 정리(2026-11-24, 사용자 결정): R15는 스캔 모달 쪽을 Q1(11-23)로 닫고 백그라운드 쪽(자동 업데이트와 정리 삭제 단계의 스킨 퍼센트·문구가 겹치지 않음)은 T131(Q17~Q19)로 넘긴다. R6의 NFS·SFTP·WebDAV는 서버가 없어 미확인으로 둔다(검증 환경 밖, 릴리스 차단 아님). multipath만 한다. R4는 같은 날 했고 시험 3의 버그(T193)를 고쳐 재확인까지 통과했다: 시험 1(`own`: 프로필 자신의 Source 스캔)과 시험 2(`shared`: 마스터의 Source 스캔)는 예상대로였고(`own`에서는 별도 데이터베이스를 쓰는 프로필이라 PictureLib 애드온을 먼저 켜야 컨텍스트 메뉴가 나온다), 시험 3(`own`을 소스 공유로 바꾼 뒤)에서 "사진 Source에 속하지 않습니다"가 떠 버그 T193으로 올렸다. Tier 2 준비: 측정 프로필에 로컬 Source `t2-mtime`, `t2-video`, `t2-gps`와 multipath Source `mp`(`tier2/mp-a`, `mp-b`)를 `sources.xml`에 더했고(`tier2` 전체를 한 Source로 두면 `mp-a`·`mp-b`가 바깥 Source와 중첩되어 R6 확인이 흐려져 나눴다), 합성 파일(`mtime/m-1~3.jpg`, `video/clip-a.mp4`, 같은 `creation_time`의 `tier2-spare/clip-b.mp4`, `mp-a`·`mp-b` 사진, 프로필 시험용 `tier2-p1/p-1~2.jpg`)을 만들었다. R5(`lastmodified`)는 11-24에 통과했다(첫 스캔 추가 3파일, 다시 스캔 변경 없음, `touch`한 한 파일만 갱신 1파일). R8은 Kodi 시간대를 따르는 것(`clip-b` 01:30:00)은 확인했지만, 시간대를 바꾸자 이미 처리한 `clip-a`도 갱신으로 처리되어 FR-055와 어긋나 T194(수정 시각을 UTC로 비교)로 고쳤고 재시험에 통과했다(11-24). R10은 사용자에게 GPS가 든 실제 사진이 없어 실제 장소 61곳의 좌표를 넣은 합성 사진을 `tier2/gps/<국가코드>/`에 만들었다(2026-11-24; 사진 내용은 합성, 좌표와 정답 도시는 유명한 장소의 것, 정답은 결과를 보기 전에 정했다). Kodi 밖에서 같은 좌표를 번들 지오코더에 넣어 본 값: 국가 56/57(98.2%, 국경의 이구아수 폭포 하나가 아르헨티나), 도시를 정답 이름과 정확히 비교하면 42/57(73.7%)이고 빗나간 것은 대부분 구·동 이름(Minato City, Manhattan, Paris 16 Passy, Botafogo 등)이다. 도시 수긍 기준 90%는 사용자가 후속 규칙(T196)을 고르는 것으로 정했다. R6 multipath는 메뉴가 multipath Source 항목을 거부해 T195로 고쳤다. 재시험에서 "실패 2"가 난 것은 시험용 Source를 `<path>` 하나의 `multipath://` 주소로 적었기 때문이었고(Kodi는 부분마다 `<path>`를 쓴다; research R6 addendum), Kodi가 쓰는 형식(`<path>` 둘, Source `mp2`)으로 다시 하니 추가 5파일, 다시 스캔 추가 0파일, `tier2/mp-a` 3건과 `mp-b` 2건으로 기대대로였다(11-24). R10은 후속 규칙 T196을 반영하고 Kodi에서 다시 스캔한 결과 도시 정확 일치 50/57 = 87.7%였고, 사용자가 접미사만 다른 표기(Seongnam-si, Nara-shi) 둘을 같은 도시로 세어 52/57 = 91.2%(국가 98.2%)로 통과로 판정했다(11-24). 남은 것 없음.

**Checkpoint**: 스캔·등록·제거·제외가 단독으로 동작한다(MVP 1단계).

---

## Phase 4: User Story 2 - 스킨·애드온에서 사진 목록 보기 (Priority: P1) 🎯 MVP

**Goal**: 외부 조회 계약 v1(승인 2026-11-09)의 경로·항목·속성·오류·갱신 신호를 구현한다. 시스템 앨범과 읽기 모델,
최종 단계 유효성 검사를 포함한다(PRD §7.6, §7.9, §7.10).

**Independent Test**: 스캔 후 각 `/v1/` 경로와 시스템 앨범 공개 ID로 목록을 요청해 항목, 정렬, 개수, 속성을
확인한다.

### Tests for User Story 2 ⚠️

- [X] T066 [P] [US2] `tests/contract/test_external_lookup_v1.py`를 작성한다. 시나리오는 external-lookup.md 전체다.
  - §2 경로 표의 각 행: 항목 종류·정렬, 동점은 경로 자연 정렬
  - `/v1/`의 진입점 순서. 위치 설정이 꺼지면 `/v1/places`가 빠지고 빈 목록.
  - 페이징
    - `limit` 기본 10000, 1–10000 밖은 빈 목록과 경고
    - `offset`이 겹치지 않음
    - `/v1/folders?path=`는 폴더 항목이 `offset=0`에만 있고 `limit`은 사진에만 적용
  - 알 수 없는 매개변수와 `reload`는 무시
  - §3 오류 표
    - 없는 공개 ID, 없는 폴더 경로, 범위 밖 `year`는 성공한 빈 목록
    - 알 수 없는 경로, `/v2/`는 `succeeded=False`
  - §4 폴더 항목: `picturelib.kind`, `count`(folder는 하위 포함), `public_id`, `album_type`, `folder_path`, `thumb`
  - §1 폴더 항목의 유효성 검사 범위: 끊긴 Source의 폴더·연도·국가 항목도 보이고 `count`는 DB 기준이며, 열면 사진이 빠진
    목록이 됨. 폴더 `thumb`은 확인하지 않음. 앨범 포스터는 접근 불가면 첫 접근 가능 사진(PRD §7.5)
  - §4 사진 항목: 라벨, 경로, `InfoTagPicture`, `media_type`, `added_at`, `taken_at`(없으면 생략), `last_folder`,
    위치 속성 4개(설정별 표시·숨김, 소수 6자리)
  - 콘텐츠 유형 `images`
  - 모든 항목 경로와 속성에 `//...@`가 없음(§7)
  - 쓰기 성공 후 `PictureLib.LibraryVersion` 값이 바뀜(§5)
- [X] T067 [P] [US2] `tests/integration/test_validity.py`를 작성한다(AC 8, FR-032).
  - 폴더 단위 일괄 확인: 폴더당 `Files.GetDirectory` 1회
  - 접근 불가 파일과 끊긴 Source 항목을 결과에서 뺌, DB 변경 없음
  - `limit`은 통과한 건수에 적용
  - 파일이 같은 경로로 돌아오면 다시 포함
  - 자격 증명이 인라인인 Source도 확인 가능
- [X] T068 [P] [US2] `tests/integration/test_system_albums.py`를 작성한다(AC 13, PRD §7.6).
  - 앨범별 미디어 필터·정렬(PRD §7.6 표). 모두 정렬 값이 없는 항목은 뒤, 동점은 경로 자연 정렬:
    | 공개 ID | 미디어 | 정렬 |
    |---|---|---|
    | `system.all-pictures` | 이미지 | 대표 날짜 내림차순 |
    | `system.all-videos` | 비디오 | 등록 시각 내림차순 |
    | `system.all-media` | 둘 다 | 대표 날짜 내림차순 |
    | `system.recently-added` | 이미지 | 등록 시각 내림차순, 설정 개수 |
    | `system.random` | 이미지 | 무작위, 설정 개수 |
  - `recently-added`·`random` 개수가 설정(50/100/200/500)을 따름
  - `random`은 매번 다시 섞임: 시드 주입으로 검증
  - 결과가 현재 DB 상태를 반영
  - 시스템 앨범의 이름·정의 변경 API가 없음
- [X] T069 [P] [US2] `tests/integration/test_read_models.py`를 작성한다(AC 19, data-model §4).
  - `picture_view` 열
  - 위치 설정이 꺼지면 조회 계층이 위치 열을 None으로
  - `folder_view`: 등록 사진 수(하위 포함), 대표 사진(하위 포함 경로 자연 정렬 첫 이미지, 비디오 제외), 최근 사진
    (2026-11-12 변경(PRD §4.1, research R6): 개수는 파일 수, 대표 레코드만. T150이 바꾼다)
  - `album_view`: 공통 속성, 표시 이름(시스템은 `strings.po`), 포스터, DB 기준 결과 수
- [X] T070 [P] [US2] `tests/unit/test_router.py`를 작성한다.
  - `plugin://script.picturelib/v1/...?...` 파싱: UTF-8 퍼센트 디코딩, 중복 매개변수는 첫 값
  - 버전·경로 분기
  - `/internal/`은 별도 처리기로
  - SQL·파일 경로가 될 수 있는 입력이 저장소 함수 인자로만 전달됨: 저장소 fake로 호출 인자 확인(FR-035)

### Implementation for User Story 2

- [X] T071 [US2] `resources/lib/picturelib/storage/system_albums.py`를 구현한다.
  - PRD §7.6 정의를 논리 필드·정렬로 표현하고 정의 버전을 둔다.
  - `system_album_ids(public_id, count, rng)`: 정렬된 사진 ID 목록. 무작위는 SQL에서 ID를 뽑아 Python에서 섞는다.
- [X] T072 [US2] T069를 통과시키는 `resources/lib/picturelib/storage/readmodels.py`를 구현한다.
  - `picture_rows(ids, location_mode)`: 순서 보존
  - `folder_view(folder_key)`, `album_view(album)`
  - `album_view`는 결과 수 계산을 앨범 유형별 함수에 위임한다. 표준은 US3, 스마트는 US5에서 등록한다.
- [X] T073 [US2] `resources/lib/picturelib/storage/browse.py`를 구현한다.
  - `source_root_folders()`, `child_folders(folder_key)`, `pictures_in(folder_key, direct_only=True)`
  - 2026-11-12 변경(PRD §4.1, research R6): 폴더 탐색은 경로 기준을 유지하되 같은 파일은 대표 레코드 하나만 쓰고(현재 Source에 속한 레코드 중 `id` 최소), 루트 목록은
    레코드가 있는 현재 Source다. 시스템 앨범(T071)·`readmodels`(T072)·`validity`(T074)도 같다(T153)
  - `last_folders()`: `last_folder_cmp`로 묶고 이름 자연 정렬
  - `pictures_in_last_folder(name)`
  - `years()`: "날짜 없음" 포함, `pictures_in_year(year|None)`
  - `countries()`, `cities(country)`: "도시 없음" 포함, `pictures_in_city(country, city|None)`
  - 정렬 키 열을 쓴다.
- [X] T074 [US2] T067을 통과시키는 `resources/lib/picturelib/library/validity.py`를 구현한다.
  - `filter_accessible(rows, *, limit, offset)`: 사진 행에만 적용한다. 폴더 항목은 거르지 않는다(external-lookup §1)
  - 폴더별로 묶어 `get_directory` 한 번, 결과 캐시는 호출 1회 범위
  - 순서를 보존하고, 필요한 만큼만 다음 폴더를 확인한다(앞에서부터 `offset+limit`개를 채우면 멈춤).
- [X] T075 [US2] `resources/lib/picturelib/library/albums.py`에 앨범 해석 진입점을 구현한다.
  - `resolve_album(public_id)` → 순서 있는 사진 ID 목록(DB 기준, 유효성 검사 전)
  - 유형별 해석기 등록 구조. US2에서는 `system`만 등록한다.
  - `album_list()`: 시스템 앨범(PRD §7.6 순서) 다음 사용자 앨범(이름 자연 정렬)
- [X] T076 [US2] `resources/lib/picturelib/lookup/items.py`를 구현한다.
  - external-lookup §4대로 폴더 항목·사진 항목 `ListItem`을 만든다.
  - 사진 항목 경로는 `strip_credentials(access_path)`다.
  - 비디오는 `thumb`을 생략한다.
- [X] T077 [US2] T066·T070을 통과시키는 `resources/lib/picturelib/lookup/router.py`와 `resources/lib/picturelib/lookup/v1.py`를
  구현하고, `entry.run_default`의 플러그인 분기에 연결한다.
  - 경로별 처리기
  - 매개변수 검증
  - 오류 응답(§3)
  - 위치 설정 반영
  - `set_content("images")`
  - 2026-11-11 변경(research R19): 플러그인 루트(`plugin://script.picturelib/`, 쿼리 유무와 슬래시 유무 무관)는 조회가 아니다.
    라이브러리를 읽지 않고 `lookup.request` 로그도 남기지 않으며, 디렉토리를 `succeeded=False`로 먼저 끝낸 다음
    `kodi/settings.py`의 `open_dialog()`로 설정 화면을 연다(끝맺음이 먼저인 순서를 테스트로 고정). `/v1/` 진입점 목록은 그대로다.
- [X] T078 [US2] US2 문자열을 `strings.po` 두 언어에 추가한다.
  - 시스템 앨범 이름 5개
  - 진입점 폴더 이름 5개
  - "날짜 없음", "도시 없음"
  - DB를 열 수 없음 알림
- [X] T079 [US2] Tier 2: quickstart Q5–Q8과 §4의 R12(`InfoTagPicture` 표시)·R19(플러그인 루트: 사진 > 애드온 > PictureLib와 애드온 정보 화면의 실행 버튼이 설정 화면을 여는지, 대기 표시와 겹치지 않는지, 닫은 뒤 화면) 항목을 확인하고
  `specs/001-picturelib/research.md`에 기록한다. 중첩 Source(quickstart §4, R6)도 확인한다: 두 Source의 레코드, 목록에 한 번만 표시, `Trip`을
  `sources.xml`에서 지운 뒤 `/Photos` 소속 레코드의 사진이 그대로 보이는지.

  - 진행(2026-11-24, 사용자, 개발 PC Kodi 21.3·Estuary): ① Q5·Q6 통과. 읽기만 하는 점검 스크립트(scratchpad `us2/check_us2.py`, Kodi의 TCP JSON-RPC로 `plugin://script.picturelib/v1/…`를 읽어 계약과 DB에 견준다) 14개가 모두 통과했다: 진입점 5개의 순서, 시스템 앨범 5개 다음 사용자 앨범의 자연 정렬, 최근 추가 `limit=20`과 등록 시각 내림차순, "모든 사진"에 같은 파일이 한 번(9,570개), 폴더 목록의 폴더 우선과 자연 정렬, 연도 내림차순과 날짜 없음 마지막, 국가·도시의 자연 정렬과 도시 없음 마지막, 어떤 항목에도 자격 증명 없음. `tier2/mtime`에 `IMG_2`, `IMG_9`, `IMG_10`, `apple`, `Banana`, `Zebra`를 더해 스캔하니 `PictureLib.LibraryVersion`이 바뀌고(위젯의 `reload` 신호) "최근 추가" 맨 앞이 그 여섯 장이며 화면 목록이 `apple, Banana, IMG_2, IMG_9, IMG_10, m-1…, Zebra` 순서(`IMG_9`가 `IMG_10`보다 앞)였다. Estuary에는 플러그인 경로를 직접 쓰는 위젯 선택기가 없어(PRD §7.1 설계) 실제 위젯 화면은 보지 못했고 JSON-RPC로 같은 요청과 신호를 확인했다. ② R19 플러그인 루트: `open_plugin.py`로 `plugin://script.picturelib/`를 열자 설정 화면이 첫 범주로 열리고 "바쁨" 표시와 겹치지 않았으며 오류 알림이 없었다. 닫으니 열기 전 화면(사진 Source 목록)으로 돌아왔다. 애드온 > 사진 애드온 목록에 PictureLib이 하나만 보인다. kodi.log에는 `CGUIMediaWindow::GetDirectory(plugin://script.picturelib/) failed`가 error 수준으로 한 줄(설정 화면을 닫은 뒤) 찍히는데 디렉토리를 `succeeded=False`로 끝내는 설계의 결과다. ③ 중첩 Source 통과: Source `n-photos`(`tier2-nest/Photos`)와 `n-trip`(`Photos/Trip`)을 등록하고 `n-photos`를 스캔하니 "추가 5파일", DB에 `Photos` 5건과 `Photos/Trip` 3건(같은 파일 c, d, e가 두 Source의 레코드), 폴더 루트에 `Photos`와 `Trip`이 모두 나오고 `Photos` 아래에도 `Trip`이 나오며 "모든 사진"에는 각 파일이 한 번(+11개 = 새 여섯 장 + 다섯 장). `n-trip`을 Kodi UI에서 제거하자(처음 한 번은 반영되지 않아 다시 했다) 루트에서 `Trip`이 사라지고 `Photos`를 통해 5장이 모두 그대로 보였다. 라이브러리 정리는 `Trip` 소속 3레코드만 삭제했고 `Photos` 5건과 사진 5장은 그대로였다. ④ Q8 통과(로컬 폴더로 흉내): Source `mp2`의 한 부분 `tier2/mp-b`의 이름을 `mp-b.off`로 바꿔 접근 불가를 만들자 "모든 사진"이 9,581 → 9,579, `mp-b` 폴더는 비어 보이고 DB 레코드는 그대로(`mp-b` 2건, 목록은 DB를 바꾸지 않아 `LibraryVersion`도 그대로, 로그에 `validity: cannot list …/mp-b/`), 이름을 되돌리자 9,581과 `b-1`, `b-2`가 다시 나타났다. 폴더 목록이 비어도 알림은 뜨지 않았다(알림은 앨범을 열었을 때와 네트워크 Source 용이다, PRD §7.11.1·FR-057; SMB 서버를 실제로 끄는 확인은 T131 Q19a와 함께). ⑤ R12: 2026-11-23에 사진 정보가 해상도와 촬영 시각만 보이는 것을 알려진 한계로 확인했다(research R20 addendum). ⑥ Q7은 사용자 결정(2026-11-24)으로 PoC C2·C4와 Q4 점검으로 갈음하고, 목록에서 열어 보는 확인은 US4 Tier 2(T111, Q13·Q14의 SMB 재생)와 함께 한다. T079 완료.

**Checkpoint**: US1 + US2로 스캔한 라이브러리를 스킨 위젯과 다른 애드온에서 쓸 수 있다(MVP).

---

## Phase 4a: 중첩 Source 모델 변경 반영 (2026-11-12 결정, 성능 PoC 1단계 전에 완료)

**Purpose**: 사진 레코드를 (소속 Source, 파일) 단위로 바꾼 결정(PRD §4.1·§7.2·§7.3·§7.4.1, research R6)을 US1·US2에서 이미 구현한
코드에 반영한다. 바뀌는 것: 같은 파일이 여러 Source 아래에 있으면 Source마다 레코드를 두고, 사용자에게 보이는 목록과 개수는 대표 레코드
(현재 Source에 속한 것 중 `id` 최소) 하나만 쓰며, Source를 지우면 그 `source_root`의 레코드만 삭제 대상이다. 구현은 tdd 스킬과
tdd-agent로 하고 테스트가 먼저다. 성능 측정(T084)이 이 구현으로 이루어지도록 Phase 5 전에 끝낸다. 스키마는 릴리스 전이라 버전 1을 그대로 고친다
(마이그레이션 없음).

**이 변경으로 기대가 바뀌는 기존 테스트**(바꾸거나 없앤 이유를 커밋 메시지에 적는다): `tests/unit/test_paths.py`
`test_pick_source_root_takes_longest_containing_root`, `tests/integration/test_sources.py`
`test_root_for_picks_the_longest_containing_root`, `tests/integration/test_pictures_repo.py`
`test_iter_by_source_lists_only_records_of_that_base_source`·`test_update_source_root_derives_folders_from_the_new_root`,
`tests/integration/test_scan.py` `test_adding_a_nested_source_moves_records_to_it_on_rescan`·
`test_removing_the_nested_source_moves_records_back_to_the_outer_source`·
`test_nested_source_pictures_are_read_through_the_nested_source_access_root`·
`test_glob_patterns_match_relative_to_the_nested_base_source`, `tests/integration/test_browse.py`
`test_nested_source_is_a_root_and_counts_in_its_parent`, `tests/integration/test_validity.py`
`test_nested_sources_list_each_row_below_its_own_root`.

### Tests for Phase 4a ⚠️

- [x] T148 [P] 도메인·저장소 테스트를 바꾼다(PRD §4.1, §7.2, research R6, data-model §3).
  - `tests/unit/test_paths.py`: `containing_roots(roots, path)`는 경로를 포함하는 모든 루트를 돌려줌(세그먼트 단위, `/Photos` ⊅ `/Photos2`,
    루트 자신 포함). 포함하는 루트가 없으면 빈 목록
  - `tests/integration/test_sources.py`: `roots_for(identity_key)`가 포함하는 모든 현재 루트를 돌려줌
  - `tests/integration/test_schema_v1.py`·`test_pictures_repo.py`: `UNIQUE (source_root, identity_key)`. 같은 `identity_key`를 다른
    `source_root`로 넣을 수 있고 같은 쌍은 갱신. `get_by_key`는 레코드 목록. `iter_by_source`는 그 `source_root`의 레코드만. 폴더 단계와
    `rel_path`는 레코드의 `source_root`부터 계산. 현재 Source 집합을 받아 소속이 그 밖인 레코드를 찾는 함수(정리용 `orphaned`)
    - 같은 파일의 다른 Source 소속 레코드는 건드리지 않음
    - 앨범 구성원(FK CASCADE)은 지워진 레코드 것만 삭제, 같은 파일의 남은 레코드로 옮기지 않음
- [x] T149 [P] `tests/integration/test_scan.py`와 `test_remove.py`를 바꾼다(AC 2, 7, FR-009, FR-012, FR-056).
  - `/Photos`와 `/Photos/Trip`에서 `/Photos`를 스캔하면 `Trip`의 파일이 두 레코드(`source_root`별)로 등록됨. 폴더 단계는 소속 Source 루트부터.
    재스캔은 추가 0
  - 안쪽 Source를 나중에 추가한 뒤 스캔하면 이미 있는 파일에도 그 Source의 레코드가 생기고 기존 레코드는 그대로. 안쪽 Source를 지우고
    스캔해도 기존 레코드의 소속이 바뀌지 않음
  - glob·제외는 Source마다 판정(루트 기준 상대 경로): 한 Source에서는 제외, 다른 Source에서는 등록. 제외 경로 목록과 비디오 제외는 Source와 무관
  - 컨텍스트 메뉴 `add_picture`: 그 파일을 포함하는 모든 Source의 레코드. 어떤 Source에도 없으면 "Source가 아님" 알림. 이미 모든 레코드가 있으면
    "이미 있음". `remove_paths`: 경로 아래 모든 Source의 레코드를 삭제하고 요약의 레코드 수는 레코드 단위
- [x] T150 [P] 조회 테스트를 바꾼다(AC 19, FR-033, FR-056, external-lookup §1–§2·§4).
  - `test_browse.py`·`test_read_models.py`·`test_system_albums.py`·`test_validity.py`·`tests/contract/test_external_lookup_v1.py`
  - 같은 파일의 레코드가 둘이면 모든 목록(시스템 앨범 5개, 폴더·last 폴더·연도·장소, 외부 조회)에 한 번만 나오고 개수(`picturelib.count`, 앨범 결과 수,
    `folder_view`)도 파일 수. 페이지 나누기(`limit`·`offset`)에서 같은 파일이 겹치거나 빠지지 않음
  - 대표 레코드는 현재 Source에 속한 레코드 중 `id` 최소. 소속 Source가 현재 목록에 없는 레코드는 목록에서 빠지고 대표 후보도 아님: 안쪽 Source를 지워도
    바깥 Source 소속 레코드로 같은 파일이 계속 보임
  - 폴더 탐색은 경로 기준: `Photos` 아래에 `Trip`, 루트 목록에 `Photos`와 `Trip` 둘 다. `/Photos/Trip`의 사진은 어느 쪽에서 열어도 같다

### Implementation for Phase 4a

- [x] T151 [US1] T148을 통과시키는 `domain/paths.py`, `library/sources.py`, 스키마(`storage/`의 `picture` 표), `storage/pictures.py`를 바꾼다.
  - `pick_source_root`를 `containing_roots`로, `root_for`를 `roots_for`로 바꾼다.
  - `picture`: `identity_key`의 단독 UNIQUE를 `UNIQUE (source_root, identity_key)`로 바꾸고 `identity_key` 인덱스를 더한다(data-model §3).
  - `upsert_picture`는 `(source_root, identity_key)` 기준, `get_by_key`는 목록, `update_source_root`는 없앤다. 정리용 `orphaned` 조회
    (`source_root`가 현재 집합에 없는 레코드)를 추가한다.
  - 코드와 docstring의 "base Source"·"기준 Source" 표현을 소속 Source로 바꾼다.
- [x] T152 [US1] T149를 통과시키는 `library/scan.py`와 `library/remove.py`를 바꾼다.
  - 파일마다 `roots_for`로 포함하는 현재 Source를 구하고 각각 제외 판정과 등록을 한다(Source 루트 기준 상대 경로). 이미 있는 레코드의 소속은 바꾸지 않는다.
  - 폴더 나열은 한 번만 하고 그 결과를 포함하는 Source들에 나눠 쓴다. 이미 있는 레코드 조회는 `(source_root, identity_key)` 기준이다.
  - `add_picture`, `remove_paths`(`_targets`가 모든 Source의 레코드를 모음)를 바꾼다.
- [x] T153 [US2] T150을 통과시키는 `storage/browse.py`, `storage/readmodels.py`, `storage/system_albums.py`, `library/validity.py`, `lookup/v1.py`를 바꾼다.
  - 현재 Source 루트 집합을 받아 한 파일을 대표 레코드 한 행으로 줄인다. 페이지 나누기와 정렬 전에 SQL에서 한다(data-model §4). 구현 방식은 성능 PoC 1단계
    측정으로 확인한다.
  - 폴더 개수와 `picturelib.count`는 파일 수다. 루트 목록은 레코드가 있는 현재 Source다. `lookup/v1.py`의 `_known_folder`는 `containing_roots`를 쓴다.
- [x] T154 Phase 4a를 마무리한다.
  - `ruff check .`, `ruff format --check .`, `mypy --strict .`, `pytest -W error`가 경고 없이 통과.
  - quickstart §4 "중첩 Source" 항목과 T079에 중첩 Source 확인(두 Source의 레코드, 목록의 한 번 표시, Source 삭제 뒤 남는 레코드)을 포함해 기록한다.
  - research R6 addendum에 구현 중 알게 된 것을 적는다(대표 레코드 구현 방식과 성능 영향 포함).
- [x] T155 [US1] 스캔 결과 건수를 파일 단위로 세고 알림에서 숫자 뒤에 단위를 붙인다(사용자 결정 2026-11-12, PRD §7.3.1, spec FR-013).
  - `ScanResult`의 추가·갱신·제외·실패와 `scan.total` 로그 건수는 파일 단위다. 파일마다 결과 하나(추가 > 갱신 > 실패 > 변경 없음 > 제외 순 우선).
    실패에는 나열하지 못한 폴더와 어떤 Source에도 없는 대상도 한 건씩 들어간다.
  - 알림(#30103, #30104, 영어와 한국어 `strings.po`): 추가·갱신·제외는 "파일", 실패는 "건"(영어 "files", "items")을 숫자 뒤에 붙인다. 복수형 처리는 없다.
  - 제거·정리 요약(레코드 단위)과 컨텍스트 메뉴 알림은 이 작업에서 바꾸지 않는다(제거·정리 요약의 단위는 T156).
- [x] T156 [US1] 삭제 요약과 제거 결과의 건수에 단위 "레코드"(영어 "records")를 붙인다(사용자 결정 2026-11-12, PRD §7.4.2, spec FR-019).
  - `strings.po` #30119(삭제될 레코드 수)와 #30124(제거 결과). 영어는 "To remove: {count} records", "Removed from PictureLib: {count} records", 한국어는
    "삭제 대상: {count}레코드", "PictureLib에서 {count}레코드를 제거했습니다."로 한다. 이후 다른 언어 번역은 영어 "records"에 해당하는 단어를 쓴다.
  - #30127(해제한 제외 경로 수)은 경로 수라 바꾸지 않는다.
- [x] T157 [US2] `lookup/items.py`의 `picture_path`에서 `roots.get(row.source_root, row.source_root)`의 대체값을 없애고 `roots[row.source_root]`로 한다.
  Phase 4a 이후 모든 조회가 현재 Source 루트 집합으로 걸러져 대체값에 닿는 행이 없다(사용자 결정 2026-11-12).

**Checkpoint**: 중첩 Source에서 파일이 Source마다 레코드를 가지고 목록에는 한 번만 나온다. 성능 PoC 1단계를 시작할 수 있다.

---

## Phase 5: 성능 PoC 1단계 게이트 (릴리스 차단, research R19, PRD §9.3)

**Purpose**: US1·US2와 Phase 4a 코드로 개발 PC의 Kodi 21.3에서 성능을 실측해 PRD §9.3의 1단계 목표(중첩 표준 앨범 제외)를
확정한다. 측정은 검증 환경(개발 PC의 Kodi 21.3, PRD §9.1)에서만 하며 확정한 목표는 다른 환경에서 보증하지 않는다.

**⚠️ GATE**: 목표가 확정되기 전에는 Phase 6 이후를 시작하지 않는다. **통과(2026-11-15, T085)**.

- [X] T080 1단계 측정 조건을 `specs/001-picturelib/research.md` R19에 기록한다. 중첩 표준 앨범은 2단계(T099–T102)에서
  측정한다.
  - 메모리, 저장 장치. 판정 환경은 개발 PC의 Kodi 21.3(PRD §9.1)
  - 로컬/SMB 구성
  - 콜드/웜 캐시 절차
  - 사진 수 10,000개의 폴더 분포
  - 결과 수
  - 반복 횟수
- [X] T081 [P] 개발 도구 `tools/perf/make_library.py`를 만든다. T080 분포대로 합성 사진 트리를 생성하며, EXIF·GPS가
  있는 JPEG, PNG, MP4를 섞는다. 패키징에서 제외한다.
  - 테스트는 `tests/unit/test_perf_tools.py`에 먼저 쓴다(헌법 원칙 IV). 작은 분포로 만든 트리의 파일 수와 폴더 깊이가
    지정값과 같고, 생성한 파일을 `media/exif.py`·`media/mp4.py`가 읽을 수 있는지 확인한다.
- [X] T082 [P] 측정 지점에 디버그 로그를 넣는다.
  - 테스트는 `tests/integration/test_perf_logging.py`에 먼저 쓴다(헌법 원칙 IV).
    - 스캔, `/v1/` 요청, 유효성 검사를 fake로 실행한다.
    - 아래 측정 로그가 정해진 형식(T083이 파싱하는 형식)으로 디버그 수준에 남는지 확인한다.
    - 인라인 자격 증명 Source에서도 로그에 자격 증명이 없는지 확인한다.
  - `resources/lib/picturelib/library/scan.py`: 폴더당·배치당 소요 시간, 진행 창 갱신 간격
  - `resources/lib/picturelib/lookup/v1.py`: 요청 수신부터 `endOfDirectory`까지
  - `resources/lib/picturelib/library/validity.py`: 폴더 확인 시간
- [X] T083 개발 도구 `tools/perf/measure.py`를 만든다.
  - Kodi JSON-RPC(HTTP, 또는 T159의 TCP)로 측정 대상을 실행한다.
    - `Files.GetDirectory`로 플러그인 경로 실행
    - `Addons.ExecuteAddon`으로 스캔 실행(research R20)
  - `kodi.log`의 T082 로그를 모아 PRD §9.3 지표별 중앙값·최댓값을 표로 출력한다.
  - "스캔 중 UI 응답 불가 최대 구간"은 진행 창 갱신 간격이 아니라 직접 잰다(specs-review M-03).
    - 스캔하는 동안 JSON-RPC 탐침 요청을 100 ms 간격으로 보내 왕복 지연을 기록하고, 최댓값과 99번째 백분위를 낸다.
      표본은 스캔 전 구간(`scan.start`~`scan.total`)이며 개수 하한은 없다. 기준선(`probe`)만 최소 600개다(2026-11-14 사용자 결정).
    - 탐침 메서드는 Kodi GUI 스레드(또는 GUI 잠금)를 거치는 것으로 Kodi 소스에서 확인해 고르고, 근거를 research R19에
      남긴다(헌법 원칙 V). 확인 전에는 이 지표를 확정하지 않는다.
  - 자격 증명은 인자나 환경 변수로만 받고 출력하지 않는다.
  - 로그 파싱과 지표 계산 함수의 테스트를 `tests/unit/test_perf_tools.py`에 먼저 쓴다(헌법 원칙 IV). HTTP 호출 부분은
    얇게 두고 테스트하지 않는다.
- [X] T158 [P] 개발 도구 `tools/perf/prepare_profile.py`를 만든다(2026-11-13). 측정용 Kodi 프로필을 폴더 하나에 만든다. 패키징에서
  제외한다.
  - 사용자의 `~/.kodi`를 건드리지 않도록 `HOME=<폴더>/home`으로 Kodi를 띄우는 `run-kodi.sh`와, 프로필의 `guisettings.xml`
    (디버그 로깅, 애드온 자동 업데이트·알림 끔, 화면 보호기 끔), `sources.xml`(사진 Source 하나), 애드온 심볼릭 링크,
    `measure.py`가 읽는 `KODI_*` 환경 변수의 `env.sh`(0600)를 만든다.
  - 처음에는 웹 서버(8080)와 무작위 비밀번호도 설정했으나 이 PC의 Kodi 빌드에 웹 서버가 없어(T159) 2026-11-14에 걷어냈다. `env.sh`는
    `KODI_HOST=localhost`, `KODI_PORT=9090`, `KODI_TRANSPORT=tcp`뿐이다.
  - 테스트는 `tests/unit/test_perf_prepare.py`에 먼저 썼다(헌법 원칙 IV). 설정 값(`services.*` 없음), 파일 권한, 거부·`--force`
    규칙, `run-kodi.sh`의 `HOME`·`XAUTHORITY`, `env.sh`가 `measure.py`의 TCP 접속으로 이어지는지를 확인한다.
- [X] T159 [P] `tools/perf/measure.py`에 TCP JSON-RPC 전송을 추가한다(2026-11-14, 사용자 결정). 이 PC의 Kodi 21.3 빌드(Gentoo,
  `webserver` USE 꺼짐)에는 웹 서버가 없어 T083의 HTTP 접속이 불가능했다. PictureLib 자체는 웹 서버를 쓰지 않는다(애드온은 `xbmc.executeJSONRPC`로
  Kodi 안에서 직접 호출한다).
  - `--transport {http,tcp}`(환경 변수 `KODI_TRANSPORT`, 기본 `http`), 기본 포트는 http 8080, tcp 9090. TCP는 연결 하나를 유지하고
    인증이 없다. 답과 알림이 섞인 JSON 스트림에서 요청 `id`의 답을 찾고, 큰 답(10,000개 항목)을 여러 조각으로 받아도 조각마다 다시
    파싱하지 않는다. 근거는 research R19(Kodi 20.5·21.3 `TCPServer.cpp`).
  - 테스트는 `tests/unit/test_perf_tcp.py`에 먼저 썼다(헌법 원칙 IV). 스트림 파서의 단위 테스트와 로컬 TCP 서버를 쓴 접속 테스트(알림
    섞임, 오류 답, 연결 끊김, 거부, 한글이 조각 사이에서 잘림)다.
  - `prepare_profile.py`(T158)가 웹 서버 설정과 비밀번호를 만들지 않도록 함께 바꿨다.
- [X] T084 개발 PC의 Kodi 21.3에서 1단계 지표를 측정해 결과와 확정 목표를 기록한다.
  - `specs/001-picturelib/research.md` R19 addendum(목표 옆에 근거 환경(개발 PC, Kodi 21.3)을 적는다)
  - `docs/prd.md` §9.3 표의 1단계 지표 "PoC 실측 후 확정" 칸
  - `specs/001-picturelib/spec.md` SC-002
  - 상태(2026-11-15 완료): 로컬 Source 3회전과 SMB Source 3회전(T162)을 끝내 결과를 R19 addendum에 적었다. 로컬 목표와 SMB 목표를 모두 확정해 PRD §9.3·spec SC-002에 적었다
    (research R19 addendum "1단계 목표", "SMB 목표 확정"). 사용자가 SMB 집계 첫 응답을 10초, 유효성 검사를 3초로 정했다.
- [X] T085 목표를 충족하지 못한 지표가 있으면 원인과 설계 수정안을 research.md에 적는다. 수정 작업은 이 파일의 이 단계
  끝에 새 작업 ID로 추가하고 끝낸 뒤 다시 측정한다. 모두 충족하면 "1단계 게이트 통과"와 날짜를 적는다.
  - 상태(2026-11-15): SMB의 앨범 첫 목록(콜드 3.5초)과 `all-media` 전체(83초)가 초안 목표를 넘는다. 원인(파일마다 stat을 전역 잠금 안에서 직렬로 함)과
    수정안 조사 결과를 R19 addendum "원인 확정과 수정안 조사"에 적었다. 사용자가 SMB 목표값을 낮추기로 했다(2026-11-15). 수정 작업은 T160~T162.
  - **1단계 게이트 통과(2026-11-15)**: 수정 작업(T160~T164)을 끝내고 로컬 3회전, SMB 3회전의 모든 1단계 지표가 확정 목표 안이다(R19 addendum "SMB 3회전 재측정", "SMB 목표 확정").
    목표는 합성 세트 기준이고 실제 카메라 JPEG의 처음 스캔은 약 32초라 로컬 목표 20초를 넘는다(참고, R19 "알려진 한계"). 이제 Phase 6(US3)을 시작할 수 있다.
- [X] T160 로컬이 아닌 Source(SMB 등)의 느린 목록에 대한 설계를 정한다(T085). 사용자가 고른다.
  - 결정(2026-11-15, 사용자): 후보 (b). SMB 목표값을 낮춰 PRD §9.3·spec SC-002에 적었다(잠정, T162에서 확정). (a) 자체 나열 캐시는 만들지 않는다. 사용자 안내는 T161.
  - 조사 결과(research R19 addendum): Kodi SMB 잠금 때문에 병렬화는 불가능. Kodi 디렉토리 캐시와 stat 끄기는 애드온에서 닿지 않음. PictureLib 자체 나열 캐시는 가능하나 반복해서 열 때만
    빨라지고 FR-032의 뜻이 바뀐다.
  - 후보: (a) 자체 나열 캐시(보관 기간, 보관 위치, FR-032 문구), (b) 로컬이 아닌 Source의 목표값 완화. 고른 뒤 PRD §7.10·§9.3, spec FR-032·SC-002, research R5를 맞추고,
    (a)를 고르면 구현 작업(tdd-agent, 테스트 먼저)을 새 ID로 추가한다. 둘 다 고르지 않는 경우도 사용자가 정한다.
- [X] T161 로컬이 아닌 연결(SMB 등)의 Source는 스캔과 목록이 오래 걸릴 수 있다고 사용자에게 알린다(사용자 결정 2026-11-15, **반드시 구현**. T160의 결과와 관계없이 한다. PRD §9.2, spec FR-057).
  - 요구는 PRD §9.2와 FR-057에 적었다(2026-11-15). 사용자가 제안한 기본값을 그대로 확정했다: 로컬이 아닌 연결은 `smb://`·`nfs://`·`sftp://`·`http(s)://` 같은 URL 형태의
    Source 경로다(`special://`와 일반 경로는 로컬. OS가 마운트한 네트워크 드라이브는 Kodi에게 로컬 경로여서 알아보지 못한다).
  - Kodi 알림 두 가지, 종류마다 Kodi 세션당 한 번(홈 창 속성, `kodi/session.py`): ① 스캔 대상에 그런 Source가 있으면 스캔을 시작할 때. ② 그런 Source의 레코드가 있으면 외부 조회(`plugin://`)로 처음 여는 목록. 활성 창이 미디어 창(`Window.IsMedia`, Pictures 창 등)일 때만 알리고 스킨 위젯이 홈 창에서 불러오는 목록에는 알리지 않는다(사용자 결정 2026-11-15, Kodi 20.5·21.3 소스로 확인). 그때는 알릴 기회가 남아 미디어 창에서 처음 여는 목록에서 알린다.
  - 문구(영어는 `strings.po`, 한국어는 `ko_kr`): ① "네트워크 Source를 스캔하면 시간이 오래 걸릴 수 있습니다." ② "네트워크 Source의 사진이 든 목록은 여는 데 시간이 오래 걸릴 수 있습니다."
  - 테스트가 먼저다(`tests/fakes`, tdd-agent). T162의 재측정은 이 구현이 끝난 뒤에 한다(사용자 결정 2026-11-15).
  - 구현 완료(2026-11-15, tdd-agent, 게이트는 ruff·포맷·`mypy --strict`·`pytest -W error` 2170개 통과): `domain/paths.py`의 `is_network`, `kodi/session.py`의 `notice_shown`·`claim_notice`(홈 창 속성
    `PictureLib.NetworkNotice.<종류>`), `kodi/plugin.py`의 `opened_in_media_window`(`Window.IsMedia`), `storage/pictures.py`의 `has_records`, `library/scan.py`의 스캔 안내,
    `lookup/v1.py`의 목록 안내, 문자열 30134·30135(en_gb, ko_kr). 목록 안내를 `router`가 아니라 `v1.handle`에 둔 것은 거기서 Source를 이미 읽어 요청마다 `sources.xml`을 한 번 더 읽지 않기 위해서다. 새 테스트 59개.
  - 알아 둘 점: `scan_file`(파일 하나 추가)은 안내하지 않는다. 자동 업데이트가 `scan()`을 부르게 되면 스캔 안내도 보이게 되므로 그때 정한다. `file://`·`zip://`처럼 `special`이 아닌 스킴은 모두 비로컬로 본다(`upnp://`·`plugin://` Source는
    루트가 되지 않아 안내하지 않는다). 알 수 없는 `v1` 경로는 목록이 실패하고 안내하지 않는다.
  - 2026-11-25 변경(사용자 결정, T201): ①의 스캔 안내는 Kodi 알림이 아니라 스캔 진행 창의 첫 줄로 보인다. 문구와 조건(비로컬 Source, 세션당 한 번)은 그대로이고 ②의 목록 안내도 그대로다.
- [X] T162 T161과 T164가 끝난 뒤 SMB Source를 3회전 다시 잰다(T084의 SMB 부분).
  - **끝남(2026-11-15)**: 3회전 모두 잠정 목표 안이었다(처음 스캔 최대 196.6초, 다시 85.9초, UI 탐침 41.0 ms, 앨범 첫 목록 3.52초, 집계 전체 86.0초). 사용자가 SMB 집계 첫 응답을 10초, 유효성 검사를 3초로 확정했다. 값과 근거는 research R19 addendum "SMB 3회전 재측정"과 "SMB 목표 확정".
  - 3회전 웜 조회 끝부분에서 모니터가 꺼져 요청이 약 0.78초 느려진 구간이 있어 그 82줄을 빼고 합산했다(같은 addendum). 훅이 요청마다 GUI 잠금을 기다리는 한계(안내가 뜨기 전까지, 화면이 꺼진 동안의 위젯 새로고침)는 사용자가 그대로 두기로 했다(2026-11-15).
  - 서버 환경(Windows 10.0.22631, SMB 3.1.1, SATA SSD)과 서버 캐시 비움을 R19 절차대로 한다. 결과로 SMB 목표를 확정하고 T085를 닫는다.
  - 측정 Kodi에서 T161의 안내 두 가지가 실제로 보이는지 사용자에게 확인한다(Tier 2). 스캔 안내는 세션당 한 번이라 회전마다 첫 스캔에서 보인다. 목록 안내는 Pictures 창에서 목록을 열어야 보인다(`measure.py lookup`의 `Files.GetDirectory`는 홈 창에서 불러 알리지 않는다).
- [X] T163 [P] `scan.total`의 `pictures=`를 파일 수로 센다(사용자 결정 2026-11-15, 같은 날 완료). 지금까지는 (Source, 파일)별 레코드 수여서 중첩 Source에서 같은 파일이 여러 번 세어졌다.
  - 테스트: `tests/integration/test_perf_logging.py::test_scan_total_pictures_counts_files_not_records_below_nested_sources`. 코드: `library/scan.py`(`_Scan.run`, `_log_total`), 문서: `kodi/perf.py`, research R19 측정 로그 표.
  - `scan.folder`의 `pictures=`는 폴더 하나의 레코드 수 그대로다(중첩 Source가 없으면 파일 수와 같다).
- [X] T164 T161 뒤 로컬 점검(사용자 결정 2026-11-15, **통과 2026-11-15**): 로컬 Source의 조회를 한 회전(콜드 1회 + 웜 10회) 다시 재서 T161의 영향이 없는지 확인한다. 목록 요청마다 속성 읽기와 `getCondVisibility`가 늘고, 미디어 창에서는 Source 읽기와 레코드 확인이 늘어난다.
  - R19 절차대로 한다(Kodi 종료, `drop_caches`, 시작, 홈 화면 61초, `measure.py lookup`).
  - 판정: 이전 로컬 3회전의 웜 중앙값(앨범 목록 365 ms, `all-media` 994 ms)보다 서버 쪽 값이 10%를 넘게 늘지 않고 로컬 목표 안이면 통과한다. 넘으면 원인을 본다. 결과는 research R19 addendum에 적는다.
  - 결과: A회전(첫 구현)은 작은 경로가 8~19 ms 늘어 원인을 찾았다(`getCondVisibility`의 GUI 잠금 대기를 로컬만 쓰는 사용자도 요청마다 치름). 훅의 순서를 바꿔(창 조건을 마지막에, 네트워크 레코드가 있을 때만) 고친 뒤 B회전은 모든 경로가 앞선 값과 같거나 낮았다. 자세한 값은 research R19 addendum "T161 뒤 로컬 점검".
  - 계획에서 뺀 것: "Pictures 창을 연 채 웜 10회(훅의 최악 경로)". 로컬 Source만 있으면 훅이 창 조건 앞에서 끝나므로 로컬 프로필로는 그 경로를 지나지 않는다. 그 경로는 T162의 SMB 프로필에서 지난다.
- [X] T165 스캔 진행 창의 건수에 단위를 붙인다(사용자 요청 2026-11-15, T162 SMB 1회전 중). 지금은 `1,234 - set-001`(처리 단계는 `1,234 / 2,900 - set-001`)이라 무엇의 건수인지 보이지 않는다.
  - 목표: 영어 `1,234 files - set-001`, 한국어 `파일 1,234개 - set-001`처럼 건수 뒤(한국어는 앞뒤)에 단위를 붙인다. 총량이 있으면 `1,234 / 2,900 files`. 스캔의 두 단계(`폴더 확인`, `처리`) 모두 파일 수다(비디오 포함이라 "사진"이 아니라 "파일", `scan.total pictures=`의 단위와 같다, T163).
  - 설계 메모: 단위는 `Progress.stage()`가 단계마다 받는다(`ui.py`의 공통 `_counts()`에 "파일"을 박으면 뒤에 올 작업, 예컨대 정리의 레코드 수 단위와 어긋난다). 단위를 주지 않은 단계는 지금처럼 숫자만 보인다. 문자열은 `{count}` 자리표시자를 쓰는 새 항목(#30136, en_gb·ko_kr). 알림 창(`DialogProgressBG`)의 건수 줄에도 붙인다. 영어의 `1 files`는 Kodi가 복수형을 지원하지 않아 그대로 둔다.
  - **T162 3회전을 같은 코드로 재려고 T162가 끝난 뒤에 한다**(사용자가 먼저 하라고 하면 앞당긴다. 이 변경은 스캔 진행 문구만 바꾸고 측정 대상 경로와 무관하다). 테스트가 먼저다(tdd-agent, `tests/unit` 진행 창 테스트와 `tests/fakes`의 `DialogProgress`).
  - 구현 완료(2026-11-15, T162 뒤, tdd-agent, 게이트는 ruff·포맷·`mypy --strict`·`pytest -W error` 2182개 통과): `kodi/ui.py`의 `Progress.stage(name_id, total=None, unit_id=None)`가 단계의 단위를 받고
    `_counts()`가 `{count}` 자리표시자에 건수(`1,234` 또는 `1,234 / 2,900`)를 넣는다(단위가 없는 단계는 숫자만, 앞 단계의 단위를 이어받지 않는다). `library/scan.py`가 두 단계에 `_FILES = 30136`을 준다.
    문자열 #30136은 en_gb `{count} files`, ko_kr `파일 {count}개`. 모달 창과 알림 창이 모두 `_counts()`를 거친다. 테스트: `tests/integration/test_kodi_adapters.py`(모달·알림 창, 단위 없는 단계, 앞 단계 단위 미승계), `tests/unit/test_strings.py`(한국어 문구), `tests/integration/test_scan.py`(스캔의 진행 문구).

**Checkpoint**: 1단계 성능 목표 확정. US3을 시작할 수 있다.

---

## Phase 6: User Story 3 - 표준 앨범 만들기 (Priority: P2)

**Goal**: 앨범 목록 화면과 표준 앨범 관리자로 사진·폴더·사용자 앨범을 구성원으로 갖는 표준 앨범을 만들고 수정·
삭제한다(PRD §7.5, §7.7, §7.11.1, §7.11.2).

**Independent Test**: 리모컨 동작(fake 액션)만으로 표준 앨범을 만들고 구성원을 추가한 뒤 순서·중복 제거·순환 차단·
이름 검증을 확인한다.

### Tests for User Story 3 ⚠️

- [X] T086 [P] [US3] `tests/unit/test_album_expand.py`를 작성한다(FR-026, FR-028, research R17).
  - `domain/albums`의 펼침
    - 구성원 추가 순서대로
    - 폴더는 경로 자연 정렬 재귀
    - 중첩 앨범은 깊이 우선
    - 같은 사진은 처음 위치에만(같은 파일의 서로 다른 레코드도 같은 사진이다: 동일성 키로 비교, 2026-11-12)
  - 순환 검사
    - 표준 구성원 그래프와 "앨범" 조건 간선(입력으로 받음)을 합쳐 저장 후 상태로 DFS
    - 직접·간접 순환이면 원인 앨범 경로 반환
- [X] T087 [P] [US3] `tests/integration/test_standard_albums.py`를 작성한다(AC 14, 17, 18, FR-021–FR-025, FR-054, PRD §8).
  - 생성
    - UUID 공개 ID
    - 이름: `"  Trip"` → `"Trip"`. `trip` 중복 거부, CJK 21자 거부, 빈 값 거부.
  - 구성원
    - 사진·폴더·사용자 앨범 추가, 순서가 편집 후에도 유지
    - 시스템 앨범 거부
    - 미등록 폴더 거부
  - 포스터 지정·해제. 지정 사진이 삭제되면 해제, 접근 불가면 첫 사진(DB 불변).
  - 이름을 바꿔도 공개 ID 유지
  - 삭제
    - 앨범과 그 구성원, 다른 앨범의 참조 구성원 삭제
    - 사진 레코드와 파일은 유지
    - 삭제 전 영향받는 앨범 목록 제공
  - FR-054: 편집 시작 뒤 삭제된 사진·폴더·앨범을 가리키는 구성원을 빼고 저장, 뺀 건수 반환
  - 손상 DB(data-model §5 경계): 형식이 틀린 공개 ID의 사용자 앨범 행이 있으면 앨범 목록과 해석에서 그 앨범만 건너뛰고
    경고 로그를 남김(예외 없음)
  - "빈 앨범 자동 삭제"가 켜졌을 때 사진 삭제로 결과 사진 수(DB 기준)가 0이 된 표준 앨범과, 그 때문에 결과가 0이 된
    상위 앨범을 연쇄 삭제. 꺼지면 유지(FR-021). 스마트 앨범 사례는 T110에서 검사한다.
  - 설정이 켜졌을 때 `library/deletion.plan_deletion` 요약의 `albums_to_delete`에 위 앨범이 연쇄 포함까지 나오고,
    실제 삭제 결과와 같음
- [X] T088 [P] [US3] `tests/contract/test_external_lookup_v1.py`에 사용자 앨범 사례를 추가한다(AC 20).
  - `/v1/albums` 목록 순서: 시스템 다음 사용자 앨범 이름 자연 정렬
  - `album_type=standard`
  - 표준 앨범 `id` 조회가 최종 목록 순서
  - `count`는 DB 기준
- [X] T089 [P] [US3] `tests/integration/test_ui_album_list.py`를 작성한다(album-manager-ui.md §2, FR-037).
  - fake `WindowXMLDialog`에 control을 등록하고 액션을 보낸다.
    - 항목 표시: 유형 아이콘, 이름, 결과 수(2026-11-17에 포스터 열을 뺐다, T169)
    - 선택 토글: `ACTION_HIGHLIGHT_ITEM`, `ACTION_PAUSE`, `REMOTE_0`, 컨텍스트 메뉴 "선택/해제"
  - `New`: 유형 선택. 표준만 연결하고 스마트는 US5.
  - `Edit`: 시스템 앨범이면 알림
  - `Delete`
    - 시스템 앨범이 섞이면 나머지만 삭제할지 확인
    - 확인 창에 영향받는 앨범 표시
  - OK로 앨범을 열면 `/v1/albums?id=`로 이동(builtin 기록 확인)
  - 결과가 빈 앨범 안내
  - `tests/unit/test_resources_xml.py`에 앨범 목록 창 사례 추가: `ui/album_list.py`가 쓰는 control ID(`ui/common.py`
    상수)가 모두 `script-picturelib-albums.xml`에 있고 control 종류가 맞음
- [X] T090 [P] [US3] `tests/integration/test_ui_standard_manager.py`를 작성한다(album-manager-ui.md §3, FR-038).
  - 기본 이름 `New Album`(현지화)
  - 소스 패널 `Folders/Files`
    - 등록 항목만 계층 표시
    - 폴더 사진 수는 하위 포함
    - 뒤로 가기는 상위 폴더, 최상위에서는 Cancel
  - `Albums` 탭: 편집 중인 앨범 제외
  - `→`: 선택 순서대로 끝에 추가. 이미 있는 구성원은 건너뛰고 건수 알림. (2026-11-19 T174: 소스 패널이 왼쪽, 앨범 패널이 오른쪽, `→`는 큰 화살표 이미지)
  - 구성원 빼기: `Delete`, 컨텍스트 메뉴 "빼기"
  - 포스터: `변경` 후보는 현재 구성원 펼침 결과와 "자동(첫 사진)" (2026-11-19 T174: `변경` 단추는 없어지고 썸네일이 단추, 자동이면 자동 포스터 아이콘)
  - OK: 이름 검증 → 순환 검증(원인 앨범 이름 알림) → 저장
  - 변경 후 Cancel이면 "변경 내용을 버릴까요?"
  - 저장은 `run_write_job`, 대기 중이면 대기 창
  - `tests/unit/test_resources_xml.py`에 표준 관리자 사례 추가: 쓰는 control ID가 모두
    `script-picturelib-standard.xml`에 있음

### Implementation for User Story 3

- [X] T091 [P] [US3] T086을 통과시키는 `resources/lib/picturelib/domain/albums.py`를 구현한다.
  - `expand(album_id, members_of, folder_pictures, ...)`: 순서 보존, 첫 등장만(동일성 키 기준)
  - `find_cycle(graph, edited_album, new_edges)`
  - 구현 완료(2026-11-15, tdd-agent, 게이트 4종 통과, 2214개, `domain/albums.py` 100%): `expand(album_id, members_of, folder_pictures)`는 `Picture(picture_id, identity_key)`·`Folder(path)`·`MemberAlbum(album_id)` 구성원을
    펼치고(명시적 스택, 앨범은 한 번만 펼침, 폴더 사진은 `(path_sort_key, picture_id)` 순), `find_cycle(graph, edited_album, new_edges)`는 `[a, b, c, a]` 모양으로 순환을 돌려준다(저장 후 상태의 DFS, 손상 DB의 기존 순환도 보고).
    알 수 없는 구성원 앨범은 `members_of`가 None을 주면 아무것도 더하지 않는다. 스마트 앨범 구성원은 `members_of`가 결과를 `Picture`로 주어 지원한다.
  - T092·T093이 알아 둘 점: ① 같은 파일이 여러 레코드면 `expand`는 처음 위치의 레코드 ID를 돌려주므로, 저장소는 현재 Source의 레코드만(대표 레코드 규칙)
    넘기고 대표가 아닌 레코드를 가리키는 사진 구성원은 서비스가 대표 레코드로 바꿀지 정한다. ② 폴더 사진은 `expand`가 다시 정렬하므로 `folder_pictures`는 순서가 없어도 된다(성능이 문제되면 "이미 정렬해서 돌려준다"로 계약을 바꾼다).
    ③ `find_cycle`의 `graph`는 구성원 간선과 스마트 "앨범" 조건 간선을 이미 합친 것(`dependency_edges()`)이어야 한다.
- [X] T092 [US3] `resources/lib/picturelib/storage/albums.py`를 구현한다.
  - 앨범 CRUD: `name_key` 고유 위반을 `DuplicateNameError`로 변환
  - 구성원: 추가 시 `position = max+1`, 다시 매기지 않음
  - 포스터
  - `dependency_edges()`: 구성원 + 스마트 "앨범" 조건
  - `delete_albums(ids)` → 영향받는 앨범 목록
  - `replace_standard(album, name, poster, members)`: FR-054 덮어쓰기, 사라진 대상 제외 건수 반환
  - `delete_empty_user_albums_cascade()`
- [X] T093 [US3] T087을 통과시키는 표준 앨범 서비스를 `resources/lib/picturelib/library/albums.py`에 구현한다.
  - `save_standard(...)`: 검증 순서는 이름 → 순환
  - `delete_albums`, `poster_candidates`
  - `standard` 해석기를 등록한다. `resolve_album`과 `album_view` 결과 수에 쓰인다.
  - "빈 앨범 자동 삭제"를 `library/deletion.py`의 삭제 후처리로 등록한다. 설정이 켜졌을 때만 동작하며, 결과 사진 수
    (DB 기준)가 0인 앨범을 연쇄 삭제한다.
  - 구현 완료(2026-11-15, tdd-agent, 게이트 4종 통과, 2295개, 변경 모듈 100%, 변이 39개 모두 검출): `storage/albums.py`(저장소), `library/albums.py`(서비스, `standard` 해석기, 손상 행 건너뛰기, 삭제 후처리 훅), `library/deletion.py`(훅은 레코드가 하나 이상 지워졌을 때만 돈다).
    테스트: `tests/integration/test_standard_albums.py`(78개), `tests/contract/test_external_lookup_v1.py`(3개). `delete_empty_albums` 설정과 `settings.delete_empty_albums()`는 이미 있었다.
  - UI가 부르는 서비스(`library/albums.py`): `save_standard(conn, public_id|None, name, poster_id, members) -> SaveResult(public_id, dropped)`(이름 → 순환 → 시스템 앨범 구성원 순으로 검사하고 자체 트랜잭션; 오류
    `AlbumNameError.reason`(`names.NAME_EMPTY`·`NAME_TOO_WIDE`), `DuplicateNameError`, `AlbumCycleError.names`(예: `["Sea","A","B","Sea"]`), `InvalidMemberError.members`, `UnknownAlbumError`), `check_members(conn, members)`(구성원을 편집에 추가할 때),
    `poster_candidates(conn, roots, public_id|None, members)`, `plan_album_deletion`·`delete_albums(conn, public_ids) -> list[Album]`(시스템 앨범과 모르는 ID는 무시). 구성원 타입은 `domain.albums`의 `Picture`·`Folder`·`MemberAlbum`, 편집용 읽기는 `storage.albums.members(conn, album_id)`.
  - 결정·알아 둘 점: ① 사진 구성원은 자기 레코드가 현재 Source에 있을 때만 보이고 그 파일의 대표 레코드로 보인다(PRD §7.2). ② "등록되지 않은 폴더 거부"는 편집에 구성원을 추가할 때(`check_members`) 하고, 저장(`save_standard`)은 사라진 구성원을 빼고 `dropped`로 센다(FR-054, 중복 입력과 지워진 포스터는 세지 않는다).
    ③ "빈 앨범 자동 삭제"는 PRD §7.4.1대로 삭제 뒤 결과가 0인 표준 앨범을 모두 지운다(이미 비어 있던 앨범 포함, 연쇄 한 번에 계산). 스마트 앨범은 T119. ④ 이름 비교는 NFC·대소문자 무시이고 전각/반각은 접지 않는다(FR-023).
    ⑤ `album.id`가 `AUTOINCREMENT`가 아니라 ID가 재사용된다: 사진 구성원은 식별 키로, 편집 중 지워진 앨범의 ID를 새 앨범이 받는 경우는 처리했다. 남은 경우(편집 중 다른 새 앨범이 지워진 앨범의 ID를 받음)는 모달 편집 창에서는 일어나지 않아 그대로 둔다.
    ⑥ 훅은 `library.albums`를 import할 때 등록된다(네 진입 스크립트 모두 `entry` → `lookup.router` → `v1`로 import함을 하위 프로세스로 확인했으나 테스트는 없다). ⑦ 삭제 요약(`affected_albums`)에는 자식이 연쇄로 지워져 구성원을 잃는 부모 앨범이 나오지 않는다.
- [X] T094 [US3] `resources/lib/picturelib/ui/common.py`를 구현한다.
  - 선택 토글 액션 판별(R14)
  - 선택 목록 관리(`ListItem.select`)
  - "변경 내용을 버릴까요?" 확인
  - 저장 결과·FR-054 건수 알림
  - control ID 상수
- [X] T095 [US3] T089를 통과시키는 `resources/lib/picturelib/ui/album_list.py`와
  `resources/skins/Default/1080i/script-picturelib-albums.xml`을 구현한다.
  - Estuary와 어울리는 기본 레이아웃
  - 목록 control, 버튼 `New`, `Edit`, `Delete`, `Close`
  - `ListItem.IsSelected` 표시
  - `entry.py` 동작 표에 `albums`를 추가하고 인자 없는 스크립트 실행도 이 화면으로 연결한다(→ 2026-11-16 사용자 결정으로 인자 없는 실행은 설정을 연다, `settings` 동작, 아래 구현 메모).
  - 구현 완료(2026-11-15, tdd-agent, 게이트 4종 통과, 2388개, 변이 59개 검출·동등 1개): `ui/common.py`(선택 토글 `is_toggle`, `Selection`(위치 기준, 선택 순서 유지, `targets`는 선택이 없으면 포커스 항목), `confirm_discard`, `notify_saved(dropped)`, 목록 control ID),
    `ui/album_list.py`(`run()`, `AlbumListWindow`), `resources/skins/Default/1080i/script-picturelib-albums.xml`, `entry.py`의 `albums` 동작(2026-11-16 사용자 결정으로 인자 없는 실행은 이 창이 아니라 설정을 연다; 앨범 목록은 설정의 Album 범주 버튼 `action=albums`로 연다). 레이어 테스트가 `xbmc*` import를 `kodi/`에만 허용해서 창 기반 클래스·액션 상수·ListItem 생성기는
    새 모듈 `kodi/window.py`(`Dialog`, `show(window_class, xml_file)`, `list_item`)에 두었다. 다음 슬라이스(T090/T096)도 이를 쓴다. `kodi/ui.py`에 `context_menu(entry_ids)`를 더했다. 목록이 관리자를 부르는 곳은 `ui/standard_manager.edit_album(public_id|None) -> bool`
    하나뿐이고 지금은 `NotImplementedError("tasks T096")`다(T096이 채운다). 문자열 30206–30221(버튼, 유형 선택, 시스템 앨범 알림, 삭제 확인과 영향 앨범, 빈 앨범, 변경 폐기 확인, 저장 결과와 FR-054 건수).
  - 결정·알아 둘 점: ① 앨범 열기(OK)는 목록 창을 닫은 뒤 `ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id=<id>,return)`을 실행한다(모달 목록이 사진 창을 가리지 않도록). ② 편집은 선택한 사용자 앨범 중 첫 번째, 스마트 앨범의 New·Edit는 "곧 제공" 알림(US5).
    ③ 삭제 확인은 `album_delete` 쓰기 작업 안에서 해서 요약과 실제 삭제가 같다. ④ 포스터는 지정 이미지(Source가 현재일 때) 아니면 결과의 첫 이미지, 유효성 검사 없이 DB에서 읽고 자격 증명은 가린다. ⑤ 관리자 창의 control ID는 T096이 XML과 함께 `ui/common.py`에 추가한다.
    ⑥ **빈 결과 안내는 반쪽이다**: 목록은 DB 결과 수가 0인 앨범을 열려 할 때만 알린다. PRD §7.11.1·album-manager-ui §2의 "앨범을 열었는데 결과가 비면 Source에 접근할 수 없을 수 있음을 알린다"(유효성 검사 뒤 비는 경우)는 목록이 알 수 없어 T166에서 한다.
    ⑦ 스킨 XML은 테스트(control ID·종류)로만 확인했다. 실제 렌더링, 포커스 이동, Estuary 전용 텍스처(`colors/white.png`)는 Tier 2(T098)에서 본다.
  - **Tier 2 수정(2026-11-16, 사용자 관찰, tdd-agent, 게이트 4종 통과, 2580개, 변이 30개 중 29개 검출·남은 1개는 테스트 추가)**: ① 두 창의 모양: 화면 전체 반투명 검정(`B0000000`) 위에 진한 패널(`FF1B1F24`, 2 px 테두리 `FF3C4450`), 제목/머리 영역(`FF2A313B`), 안쪽 패널(`FF232830`), 버튼 `FF2E353F`, 초점 `FF12B2E7`.
    모든 텍스처는 애드온이 싣는 `resources/skins/Default/media/white.png`(8x8 흰색)를 `colordiffuse`로 칠한 것이다(Kodi가 이 폴더를 창의 텍스처 검색 경로에 넣는 것을 21.3 소스 `WindowXML.cpp`로 확인). 컨트롤 ID와 종류는 그대로. 관리자 창에는 제목 문자열이 없다.
    ② (2026-11-17 T169로 삭제·대체됨: 아이콘 6개와 포스터 열이 없어졌다) 시스템 앨범 아이콘: `system.all-media`→`DefaultPicture_AllPicsVideos.png`, `all-pictures`→`DefaultPicture_AllPictures_v13.png`, `all-videos`→`DefaultPicture_AllVideos.png`, `random`→`DefaultPicture_Random.png`, `recently-added`→`DefaultPicture_Recent.png`(모르는 시스템 ID는 `DefaultPicture.png`),
    유형 아이콘(시스템)은 번들 `DefaultPicture.png`. ListItem 아트는 애드온 안의 절대 경로다. 사용자 앨범의 포스터 대체도 번들 `DefaultPicture.png`로 바꿨다. **아이콘 출처·라이선스(미확정)**: `DefaultPicture.png`는 Arctic Fuse 3(CC BY-NC-SA 4.0, 저장소의 파일과는 바이트가 다름),
    나머지 5개는 사용자가 그 아이콘을 바탕으로 크기와 위치를 바꿔 합성한 것(사용자 확인 2026-11-16). 6개 모두 CC BY-NC-SA 4.0이라 아이콘 폴더의 `LICENSE-icons.txt`와 `addon.xml` 설명(en_GB, ko_KR)에 출처·라이선스·변경을 적고 테스트로 지킨다. 영리 배포는 하지 않기로 했다(공식 Kodi 저장소 규정은 미확인; research R14 addendum).
    ③ Back 복귀: `album_list.run()`이 반복한다. 앨범을 OK로 열면 목록을 닫고 `getCurrentWindowId()`를 기억한 뒤 `ActivateWindow(Pictures,<url>,return)`을 실행하고 0.25초마다(`monitor.wait`) 앨범이 보일 때까지(최대 8초) 기다린 뒤 보이지 않을 때까지 무기한 기다린다.
    그때 현재 창이 기억한 창이면 목록을 다시 열고 다르면(Home 등) 스크립트를 끝낸다. Kodi 종료는 즉시 끝낸다. "앨범이 보임"은 `pictures`, `slideshow`, `fullscreenvideo` 중 하나가 활성인 것이다(사진을 전체 화면으로 보면 slideshow 창이 되기 때문; 세 이름과 ID는 21.3 `WindowTranslator.cpp`·`WindowIDs.h`로 확인: 10002, 12007, 12005).
    알아 둘 점: 목록이 Home에서 열렸다면 Pictures에서 Home으로 가는 것도 "돌아옴"으로 보아 목록이 다시 열린다. 앨범 열기가 실패해 바로 돌아오면 최대 8초 동안 아래 화면이 보인 뒤 목록이 다시 열린다.
    fakes: `fakekodi.WINDOW_IDS`·`state.window_id`, `xbmc.getCondVisibility("Window.IsActive(<name>)")`, `xbmcgui.getCurrentWindowId`; 어댑터: `kodi/window.py`의 `current_window_id`·`is_active`·`media_path`, `kodi/monitor.py`의 `aborted`.
- [X] T096 [US3] T090을 통과시키는 `resources/lib/picturelib/ui/standard_manager.py`와
  `resources/skins/Default/1080i/script-picturelib-standard.xml`을 구현한다(album-manager-ui.md §3 시안 배치).
  - 구현 완료(2026-11-15, tdd-agent, 게이트 4종 통과, 2488개, 변이 65개 중 동등 4개 외 검출): `ui/standard_manager.py`(`edit_album(public_id|None) -> bool`, `_Edit`(편집 중 앨범과 변경 감지), `_SourcePanel`(탭과 폴더 경로)로 나눠 `noqa` 없이 복잡도 한도 안),
    `resources/skins/Default/1080i/script-picturelib-standard.xml`, `ui/common.py`의 `STANDARD_*` control ID, `kodi/window.py`(뒤로 가기 액션 두 개, `show()`가 창 클래스에 키워드 인자를 넘기고 닫힌 창을 돌려줌). 테스트: `tests/integration/test_ui_standard_manager.py`(76개),
    `tests/unit/test_resources_xml.py`(관리자 XML 24개). 문자열 30222–30237(New Album, 변경, Folders/Files, 앨범 이름, 포스터, 구성원, 자동(첫 사진), 빼기, 이름 오류 3종, 순환(`{albums}`를 ` > `로 이음), 이미 있는 구성원 수, 라이브러리에 없는 수, 저장 작업 이름, 사라진 앨범). 재사용: OK 30001, Cancel 30002, 앨범 탭 30205, Delete 30208, 선택/해제 30213.
  - 결정·알아 둘 점: ① OK는 DB가 필요 없는 이름 규칙(빈 값, 너무 넓음)을 작업 대기열에 넣기 전에 먼저 검사하고, 중복 이름과 순환은 `album_edit` 작업 안의 `save_standard`가 검사한다(거부된 저장도 작업 기록은 `succeeded`이고, 위젯 새로고침 신호는 실제 저장일 때만).
    ② 편집 중 앨범이 지워졌으면 OK·변경 때 "앨범이 더는 없다"를 알리고 False로 닫는다. ③ "이미 있음"은 같은 파일(식별 키) 기준. ④ 뒤로 가기는 들어온 경로를 되짚고, 앨범 탭·최상위·소스 패널 밖 포커스에서는 Cancel. ⑤ 소스 선택은 목록마다 지운다.
    ⑥ 변경 감지는 열 때와 이름·포스터·구성원을 비교한다(넣었다 뺀 것은 변경 없음). ⑦ 포스터 후보는 이미지만. 자동(첫 사진)이면 포스터 이미지는 비고 스킨의 대체 아이콘이 보인다.
    ⑧ **포스터 규칙(사용자 결정 2026-11-15, 같은 날 구현, 게이트 4종 통과, 2542개, 변이 23개 중 22개 검출·남은 1개는 분기를 지움)**: 지정한 포스터가 앨범의 결과(구성원을 현재 Source 루트로 펼친 것)에 들지 않으면 "자동(첫 사진)"으로 되돌린다(저장값 NULL).
    `library/albums.py`의 `save_standard`가 구성원 검증과 FR-054 정리 뒤 같은 트랜잭션에서 검사하고(`_reset_unreached_poster`, `_reaches`; 포스터가 있을 때만 `sources.xml` 읽기 1회와 펼침 1회), 관리자 창은 구성원을 뺄 때 `poster_reached`로 같은 규칙을 적용해 포스터를 즉시 자동으로 바꾼다.
    포스터 레코드가 현재 Source에 있어야 하고 그 파일의 대표 레코드가 앨범에 들어 있어야 도달로 본다(PRD §7.2). 되돌려진 포스터는 FR-054 건수에 세지 않는다. 앨범 목록의 표시 대체(접근 불가면 첫 사진, DB 불변)는 그대로다.
    알아 둘 점: `save_standard`가 `sources.xml`을 직접 읽으므로(삭제 훅과 같음) 형식이 잘못된 `sources.xml`이면 포스터가 있는 앨범의 저장이 FR-052 오류로 실패한다. 이미 도달 불가였던 포스터(Source를 뺀 뒤 등)는 이후 구성원을 하나라도 빼면 자동으로 바뀌고 그 경우 넣었다 뺀 것도 "변경 폐기"를 묻는다.
    ⑨ Tier 2(T098)에서 볼 것: 라디오 버튼 탭 모양(`colors/white.png`만 사용), font13의 "→" 글리프, 포커스 이동. (`WindowXMLDialog` 하위 클래스에 키워드 인자를 넘기는 방식은 Kodi 소스로 안전함을 확인했다: research R20 addendum 2026-11-16.)
    ⑩ **Tier 2 버그(2026-11-16)**: 실제 Kodi 첫 실행에서 `xbmcgui.ACTION_REMOTE_0`이 없어(실제 이름 `REMOTE_0`) 서비스가 import에서 죽었다. 가짜가 틀린 이름을 정의하고 있었다. 수정·점검은 research R20 addendum 2026-11-16, 게이트 4종 통과(2543개).
- [X] T097 [US3] US3 문자열(30200번대)을 `strings.po` 두 언어에 추가한다.
  - `New Album`
  - 버튼: New, Edit, Delete, Close, OK, Cancel, 변경
  - 탭 이름
  - 오류: 이름 빈 값, 중복, 길이, 순환(원인 앨범)
  - 시스템 앨범 편집·삭제 불가
  - 삭제 확인과 영향 앨범
  - FR-054 알림
  - 빈 결과 안내
- [X] T166 [US3] 앨범을 열었는데 유효성 검사 뒤 결과가 비면 "Source에 접근할 수 없을 수 있습니다"를 알린다(PRD §7.11.1, album-manager-ui §2, T095 결정 ⑥). 테스트가 먼저다(tdd-agent).
  - 위치: `lookup/v1.py`의 앨범 목록 경로(`/v1/albums?id=`). 결과가 비고 그 앨범의 DB 결과 수가 0보다 크며 Pictures 같은 미디어 창에서 열렸을 때만(T161 목록 안내와 같은 조건: `plugin.opened_in_media_window()`를 마지막에 묻는다) `ui.notify`한다. 스킨 위젯과 외부 호출에서는 알리지 않는다.
  - 문자열 1개(en_gb·ko_kr). 알림은 요청마다 뜨므로 세션당 한 번 제한이 맞는지는 구현 전에 spec FR을 확인한다(없으면 매번 알림).
  - 구현 완료(2026-11-15, tdd-agent, 게이트 4종 통과, 2510개, 변이 13개 모두 검출): `lookup/v1.py`의 `_album(request, public_id)`가 첫 페이지(`offset == 0`)가 비었고 그 앨범의 결과가 있을 때(`found`가 비어 있지 않음)만, 마지막에 `opened_in_media_window()`를 물어 `ui.notify(30238)`을 한다.
    추가 DB·파일 작업이 없고(수는 이미 푼 `len(found)`), 사진이 나오는 요청과 수 0인 앨범과 모르는 ID와 뒤 페이지는 창 조건을 묻지 않는다(`State.condition_queries`로 검사). 문자열 30238: "No pictures to show. A source may be unreachable." / "보여 줄 사진이 없습니다. Source에 접근할 수 없을 수 있습니다."
    (#30218은 "앨범이 비었거나"가 들어 있어 수가 0보다 클 때 맞지 않아 따로 두었다). 테스트: `tests/integration/test_empty_album_notice.py`(22개).
  - 알아 둘 점: ① `offset > 0`인 모두 접근 불가 앨범 요청은 알리지 않는다(끝을 넘은 빈 페이지와 구분하려면 검사를 한 번 더 해야 함; 미디어 창은 offset 없이 연다). ② 네트워크 Source에 레코드가 있고 T161 목록 안내를 아직 못 띄운 채 앨범이 비면 한 요청이
    `Window.IsMedia`를 두 번 묻는다(드물고 목록 안내가 뜨면 끝나, 캐시는 두지 않았다). ③ 실제 Kodi 확인은 Tier 2(T098).
- [X] T167 [P] Tier 1 가짜가 실제 Kodi API에 없는 이름·메서드·인자를 제공하지 못하게 지키는 검사를 만든다(2026-11-16 Tier 2 버그 `xbmcgui.REMOTE_0`의 재발 방지, 사용자 결정 2026-11-19: 아래 방법 두 가지를 모두 한다). 테스트가 먼저다(tdd-agent).
  - 방법: `tests/fakes/xbmc*.py`가 제공하는 공개 이름(상수, 클래스, 메서드, 키워드 인자 이름)을 Kodi 20.5-Nexus와 21.3-Omega 소스(`xbmc/input/actions/ActionIDs.h`, `xbmc/interfaces/swig/*.i`, `xbmc/interfaces/legacy/*.h`)에서 뽑은 목록과 대조하는 테스트 한 개와, 그 목록(출처 태그와 파일을 적은 데이터 파일)
  - 가짜가 실제보다 관대한 곳(실제에 없는 이름 허용, 인자 이름 무시)을 엄격하게 바꾸고, 운영 코드가 쓰는 `xbmc*` 이름이 모두 이 목록에 있는지도 검사한다. 목록을 늘리는 것은 소스를 확인한 뒤에만 한다.
  - 구현 완료(2026-11-19, tdd-agent, 게이트 4종 통과, 2985개): 데이터 파일 `tests/fakes/kodi_api.json`(두 태그 `20.5-Nexus`·`21.3-Omega`에서 확인한 이름만)과 `tests/unit/test_kodi_api.py`(가짜의 이름·매개변수 대조, 가짜 전용 보조는 `fakekodi`에만, 운영 코드 `ast` 스캔). 가짜를 Kodi 바인딩에 맞게 조였다(`Control()`·`Action()` 인자, 컨트롤 생성자 위치 인자, `Window`·`WindowXMLDialog` 위치 전용, `ControlRadioButton.getLabel` 삭제). 운영 코드에서 `isMedia`(`WindowXMLDialog`에 없는 인자)를 `AlbumListWindow`·`StandardManagerWindow`가 넘기던 것이 드러나 지웠다(Kodi는 무시해서 동작 영향은 없었다). 근거와 한계는 research R20 addendum(`T167 완료`).
- [X] T168 [US3] 설정 화면 재구성(사용자 요청 2026-11-17, 앨범 화면 Tier 2 확인 전). 테스트가 먼저다(tdd-agent). PRD §7.3.3·§7.14에 반영했다.
  - 구역: 옵션과 실행이 섞인 범주(Library, Album)는 "Options"를 위에 "Actions"를 아래에 두고 각 제목 밑에 선을 긋는다(`<group label>` + `<control type="title">`의 `separatorposition` `bottom`). `clean`·`export`·`import`·`manage_exclusions`·`albums` 같은 실행 버튼은 모두 Actions. 옵션만 있는 Tools에는 구역 제목이 없다.
  - 하위 항목은 라벨에 공백 두 칸과 `- `를 직접 넣어 들여쓴다(2026-11-17 두 번째 요청으로 `- ` 추가; `parent` 속성은 쓰지 않는다. Kodi가 "- "만 붙이고 첫 단계를 들여쓰지 않으며, 비활성 제목 줄 아래의 하위 항목까지 비활성으로 만든다). 켜짐 조건은 `<dependencies>`로 둔다.
  - "스캔 제외 glob 패턴"(`exclude_globs`)은 "스캔에서 제외"(제목 줄)와 하위 `exclude_file_globs`(File (glob), 기본값은 기존과 같음; 2026-12-06 T257에서 `folder.jpg`로 바꿨다)·`exclude_path_globs`(Path (glob), 기본값 비어 있음)로 나눈다. 파일 glob은 파일을, 경로 glob은 맞는 폴더 아래 사진 전부를 제외한다. 경로 glob 패턴 끝의 `/` 하나는 떼고 비교한다(`raw/` = `raw`, 사용자 결정). 스캔·`add_file` 공통, `library/exclusions.py`·`library/scan.py`.
  - `delete_empty_albums`는 Album 범주(Options)로 옮긴다. `system_album_count`는 "표시할 항목 수"(제목 줄)와 하위 `recent_album_count`·`random_album_count`로 나눈다(`library/albums.py` 등이 각각 읽는다).
  - 제목 줄은 애드온 설정 XML에 글자만 있는 컨트롤이 없어서(`CAddonSettings`가 `label` 컨트롤을 등록하지 않음) 실행 설정(`exclude_heading`, `count_heading`, `<data>` 없음)으로 만든다. 처음에는 비활성(`<enable>false</enable>`)으로 만들었으나 스킨의 회색 글자라서 같은 날 사용자 요청으로 활성 상태로 바꿨다(OK를 눌러도 아무 일도 하지 않고 커서는 멈춘다). 모양은 Tier 2에서 확인한다.
  - 같은 날 추가 요청: 모든 범주에 "Options" 구역 제목(Tools 포함). 구분선을 30% 가늘게 하는 요청은 구분선 두께를 스킨이 정하므로(Estuary 컨트롤 11, 높이 3) 애드온 설정으로는 할 수 없다고 답했다(research R20 addendum).
  - 구현 완료(2026-11-17, tdd-agent 둘, 게이트 4종 통과, 2692개): ① 설정 XML·문자열·접근 함수·앨범 개수 분리(2605개, 변이 17개 모두 검출). `settings.exclude_file_globs()`·`exclude_path_globs()`·`recent_album_count()`·`random_album_count()`; `library/albums.py`의 `_COUNT_SETTINGS`가 `system.recently-added`·`system.random`에만 각자의 개수를 주고 나머지 앨범은 개수 제한이 없다. 호출하는 곳이 없던 `settings.glob_patterns()`와 그 테스트를 지웠다(이름을 바꾼 설정만 읽던 함수).
    ② Path (glob): `exclusions.compile_path_globs`(끝의 `/` 하나를 떼고 컴파일, 비는 패턴은 건너뜀)와 `_excluded_by_folder`(Source 루트 아래 모든 상위 폴더를 이름 또는 루트 기준 경로로 대조, 루트 자체는 제외)를 더하고 `is_excluded`에 `folder_globs` 인자를 필수로 추가했다(2692개, 변이 15개 중 13개 검출, 놓친 2개는 동작이 같은 변이: 빈 패턴 건너뛰기 검사 제거, 경로 glob 없음 조기 반환 제거). 잘못된 패턴은 파일 패턴 뒤에 경로 패턴 순서로 기존 알림 하나와 `ScanResult.invalid_globs`에 실린다. 새 문자열은 없다.
  - 알아 둘 점: ① `raw//`와 `//2024`는 올바른 패턴이면서 어느 폴더와도 맞지 않아 알리지 않는다(파일 glob의 `//2024/*.jpg`와 같은 처리). ② `/**`는 Source 루트 아래 모든 폴더에 맞아 하위 폴더의 사진은 전부 제외하고 루트에 직접 있는 사진은 제외하지 않는다. ③ 실제 Kodi에서의 모양(들여쓰기, 회색 제목 줄, 밑줄)은 Tier 2(T098, quickstart "설정 화면 구조"·"스캔 제외 glob")에서 확인한다. 확인 결과(2026-11-24, 사용자, 개발 PC Kodi 21.3·Estuary): 둘 다 기대와 같다. 설정 화면은 세 범주의 제목·밑줄·항목 순서·들여쓰기·기본값·하위 토글 비활성이 맞았다. glob은 합성 사진 10개로 Path `raw/` + File `*.gif` 스캔이 추가 3·제외 7, Path를 `/2024/raw`로 바꾼 재스캔이 추가 4·제외 3이었고, Recent 50·Random 200이 서로 독립으로 적용됐다.
- [X] T169 [US3] 앨범 목록에서 시스템 앨범 아이콘과 포스터 열을 없애고, 앨범 아이콘 `album.png`를 들이고, 아이콘 라이선스 표시를 고친다(사용자 요청 2026-11-17, 앨범 화면 Tier 2 확인 전). 테스트가 먼저다(tdd-agent).
  - 사용자 결정: ① 포스터 열(왼쪽 큰 열)을 모든 앨범에서 없애고 작은 유형 아이콘 열은 둔다(시스템 앨범의 유형 아이콘은 스킨의 `DefaultPicture.png`). 앨범 포스터 기능 자체(표준 앨범 관리자, 사진 창의 앨범 항목)는 그대로다. ② 시스템 앨범 아이콘 5개와 `DefaultPicture.png`를 지우고 사용자가 내려받은 `album.png`를 `resources/skins/Default/media/`에 넣는다(아직 어떤 창에도 연결하지 않았다. 검은 글리프라 어두운 목록 패널 위에서는 거의 안 보인다).
    ③ 출처 freeiconspng.com의 저작권 정책은 라이선스를 부여하지 않고 "개인 사용에 한해 제공"이라고만 한다. 그래서 '개인 사용 전용, 재배포 불가'로 표시하고 번들하기로 했다(옵션 "번들하되 개인 사용 전용 표시", research R14 addendum 2026-11-17). 배포하려면 교체해야 한다.
  - 표시한 곳: `addon.xml`의 `<license>`와 설명(en_GB, ko_KR), `NOTICE.txt` 2항, `LICENSE-icons.txt`. Arctic Fuse 3·CC BY-NC-SA 4.0 표시는 모두 없앴다. 테스트: `tests/unit/test_licenses.py`, `tests/unit/test_resources_xml.py`, `tests/integration/test_ui_album_list.py`.
  - 구현 완료(2026-11-17, tdd-agent, 게이트 4종 통과, 2697개, 변이 24개 모두 검출): `ui/album_list.py`에서 `_SYSTEM_POSTERS`·`_system_poster`·`_poster`·`_first_image`·`_art`를 지우고 항목 아트는 `{"icon": ...}`만 둔다(시스템 `DefaultPicture.png`, 표준 `DefaultSets.png`, 스마트 `DefaultPlaylist.png`, 모두 스킨의 이름). 스킨 XML의 포스터 이미지 컨트롤 둘을 지우고 아이콘 left 10, 이름 left 80 width 890으로 다시 배치했다.
    `resources/skins/Default/media/`에는 `album.png`(원본과 SHA-256 동일), `white.png`, `LICENSE-icons.txt`만 있다. `DefaultPicture*.png` 6개는 지웠다(`resources/skins/`가 git에 없어서 복구할 사본이 없다). 테스트: 포스터·시스템 아이콘 테스트 9개를 지우고 `test_no_album_shows_a_poster`, 열 구성·미디어 폴더·`album.png` PNG 검사·설명 문구·라이선스 문구 테스트를 더했다(`test_licenses.py` 6개 → 16개).
  - 같은 날 후속 2(사용자 요청 "아이콘이 바뀌지 않았습니다. 흰색 버전이 필요합니다"): `album.png`는 어느 창에도 연결하지 않아서 화면이 그대로였다. 검은 윤곽선은 어두운 패널에서 안 보이므로 같은 SVG를 `#fff`로 렌더링한 `album_white.png`를 더하고(`album.png`는 그대로 둔다) 앨범 목록의 모든 행(시스템·표준·스마트)이 이 아이콘을 `window.media_path`의 절대 경로로 쓰게 했다.
    그래서 유형별 스킨 아이콘(`DefaultPicture.png`·`DefaultSets.png`·`DefaultPlaylist.png`)은 목록에서 없어졌고 유형은 순서(시스템 앨범 먼저)로만 구분된다(FR-037, PRD §7.11.1 갱신). 시스템 앨범만 바꾸고 표준·스마트는 유형 아이콘을 유지하는 방법도 있다. 사진 창의 앨범 항목은 포스터(`thumb`)만 쓰고 아이콘이 없어서 건드리지 않았다. 라이선스 표시도 두 파일 기준으로 고쳤다(`<license>` "MIT (album icons, Ionicons)").
  - 같은 날 후속(사용자 결정): `album.png`를 freeiconspng.com 이미지(라이선스 없음, '개인 사용 전용')에서 **Ionicons `images-outline`(MIT)**로 교체하고 라이선스 파일(`addon.xml` `<license>`·설명, `NOTICE.txt` 2항에 MIT 전문, `LICENSE-icons.txt`)을 맞췄다(research R14 addendum 후속 2). 512x512.
  - 알아 둘 점(2026-11-19: ①은 옛 설명이다, `album_list.py`와 `standard_manager.py`가 지금 `media_path`를 쓴다): ① `kodi/window.py`의 `media_path`는 이제 운영 코드에서 부르는 곳이 없다(테스트만). `album.png`를 쓸 때를 위해 남겼다. ② `album.png`는 검은 글리프라 어두운 패널(`FF232830`) 위에서는 거의 안 보인다. `colordiffuse`는 곱셈이라 검정을 밝힐 수 없어 흰색 복사본이나 밝은 바탕이 필요하다. ③ 표준 앨범 관리자의 포스터 미리보기 대체 이미지(`DefaultPicture.png`, 스킨 XML)는 이제 사용자 스킨의 이미지다(`test_window_uses_only_textures_the_add_on_ships`가 이 이름만 허용한다). ④ 포스터 열 검사는 `fallback=` 속성을 모두 포스터 잔재로 본다(나중에 대체 이미지를 쓰는 아이콘 컨트롤을 넣으면 이 테스트를 고쳐야 한다).
- [X] T170 [US3] 앨범 목록 Tier 2 첫 확인(2026-11-18, 사용자)에서 나온 수정과 테스트 사진 교체. 테스트가 먼저다(tdd-agent). PRD §7.11.1, spec FR-037, album-manager-ui §2에 반영했다.
  - ① 개수에 단위를 붙인다: `ui/album_list.py`가 `label2`를 새 문자열 #30239 `{count} items`(한국어 `{count}개`)로 만든다. "pictures"가 아니라 "items"인 것은 결과에 비디오 클립도 들어서다(All media, All videos). 단수 처리는 하지 않는다(`1 items`, 기존 #30136 `{count} files`와 같은 규칙).
    ② 행과 버튼 높이: Estuary 21.3 소스의 목록 행 `list_item_height` 75와 설정 버튼 `DefaultSettingButton` 높이 70에 맞춘다. 행 레이아웃 120 → 75, 강조 막대 116 → 70, 아이콘 40x40(left 14, top 15), 이름 left 70 width 830, 개수 left 920 width 240, 버튼 80 → 70. 표준 앨범 관리자 창(`script-picturelib-standard.xml`)은 아직 장치에서 확인하지 않아 바꾸지 않았다.
    ③ 앨범을 열었을 때 제목: 원인은 Kodi가 플러그인 목록의 폴더 이름(`Container.FolderName`)을 애드온 이름으로 정하기 때문이다(`CPluginDirectory::GetDirectory`의 `m_listItems->SetLabel(addon->Name())`). 플러그인이 `xbmcplugin.setPluginCategory`로 정한 값은 목록 속성 `plugincategory`로 복사되고(`items.Assign(*m_listItems, true)`),
    Estuary 상단 막대가 `Container.FolderName` 뒤에 `Container.PluginCategory`를 이어 그린다. 그래서 제목이 `Pictures / PictureLib / <앨범 이름>`이 된다(`PictureLib`은 없앨 수 없다). `kodi/plugin.py`의 `set_category`, `lookup/v1.py::_album`(시스템 앨범은 현지화된 이름, 사용자 앨범은 자기 이름), 읽기를 두 번 하지 않으려고 `library/albums.py`의 `resolve_album`을 `find_album`과 `resolve`로 나눴다(`resolve_album`은 둘을 잇는 함수로 남음).
    알 수 없는 ID, 깨진 공개 ID, 잘못된 `limit`/`offset`에는 제목을 정하지 않는다. 폴더·날짜·장소·앨범 목록 경로는 정하지 않는다(요청에 없었다).
  - 구현 완료(2026-11-18, tdd-agent, 게이트 4종 통과, 2747개, 변이 42개 모두 검출): 테스트 `tests/integration/test_album_category.py`(19개), `tests/unit/test_resources_xml.py`(행·버튼 크기와 겹침 검사 18개), `tests/unit/test_strings.py`(한국어 단위 3개), `test_kodi_adapters.py`(`set_category`), `test_ui_album_list.py`(`9,500 items`), `tests/unit/test_router.py`(스텁이 `find_album`을 가리킴).
  - ④ 테스트 사진 교체(프로필 `~/picturelib-perf/photos`): "All pictures" 맨 앞의 두 파일이 1x1 PNG(67바이트)와 8x8 JPEG(141바이트)여서 미리보기가 회색이고 정보 창이 비었다. `set-005/set-026/set-135/IMG_08341.png`를 1280x720 합성 그림으로, `set-005/set-027/set-136/IMG_08429.jpg`를 1600x1067 합성 그림 + EXIF(카메라 TestCam PL-1000, 촬영 2024-05-12 14:30, GPS 서울시청 부근)로 바꿨다.
    프로젝트의 EXIF 읽기(`media/exif.py`)가 두 파일을 올바르게 읽는 것을 확인했다. 원본은 사진 폴더 밖(스크래치 폴더 `perf-orig-backup/`)에 백업했다. 실제 사진은 쓰지 않았다. PictureLib DB는 아직 옛 값이라 폴더를 다시 스캔해야 EXIF·위치가 반영된다.
    교체 후에도 회색이던 이유는 Kodi 썸네일 캐시의 24시간 해시 재검사 규칙이다(research R20 addendum 후속 2026-11-18). 프로필 `Textures13.db`에서 두 행의 `lasthashcheck`를 옛 날짜로 돌렸다. "No information available"은 Estuary 목록 보기의 정상 동작이고 사진 정보는 Info wall 보기에서 보인다.
  - 같은 날 알아 둔 일: 사용자가 `resources/skins/Default/media/album.png`를 `album_dark.png`로 이름을 바꿨다(흰색 `album_white.png`와 짝). `NOTICE.txt`, `LICENSE-icons.txt`, `addon.xml` 설명, 테스트의 참조를 모두 `album_dark.png`로 맞췄다(파일 내용은 그대로).
- [X] T171 [US3] Kodi의 목록 디스크 캐시(`archive_cache/*.fi`)가 낡은 결과를 보이는지 실기기에서 확인하고 처리를 정한다(2026-11-18 사용자 질문 "포스터를 바꿔도 24시간 동안 옛 포스터가 보이는가"에서 나옴, 결정 대기). 근거와 선택지는 research R20 addendum 후속(2026-11-18)에 있다.
  - 확인: 앨범 편집(포스터 변경)과 스캔 뒤에, 이미 1초 넘게 걸려 캐시된 목록("All pictures")과 앨범 목록이 새 결과를 보이는지. 썸네일 24시간 규칙은 포스터 변경에 걸리지 않는다(경로가 바뀌므로).
  - 1차 결과(2026-11-18, 사용자 시험): 앨범 관리자로 연 "All pictures"는 스캔 뒤 낡지 않았다(`1 / 9500` → 파일 추가·스캔 → `1 / 9501`). `ActivateWindow(Pictures,url,return)`이 시작 경로가 다르면 그 경로의 캐시를 지우기 때문이다(research R20 addendum 후속). 남은 시험: Pictures 창을 거치지 않고 라이브러리를 바꾸는 경우("라이브러리 정리")이고, 시험 사진 정리를 겸한다. 포스터 변경은 Q9에서 확인한다.
  - 낡은 결과가 보이면 선택지 ① `cacheToDisc=False` ② 쓰기 뒤 캐시 파일 삭제 ③ 새로 고침 안내 중 하나를 사용자가 고르고, 테스트가 먼저다(tdd-agent). ①은 `kodi/plugin.py::end`와 router 한 곳이다.
  - 2차 결과(2026-11-18, 사용자 시험, research R20 addendum "T171 2차"): "라이브러리 정리"가 미구현(US6 T124–T127)이라 정리 없이 시험했다. 지운 파일의 레코드가 남은 상태에서 같은 앨범을 바로 다시 열자 낡은 저장본이 보였고(`1 / 9501`, 지운 파일이 맨 앞), 컨텍스트 메뉴 제거 뒤에도 열린 목록이 다시 읽히지 않았다.
  - 결정(사용자, 2026-11-18): "A만". `ui/context_library.py::run()`이 선택한 동작 전후의 `PictureLib.LibraryVersion`(`session.library_version()`)을 비교해 달라졌으면 `Container.Refresh`를 요청한다. TDD로 구현했고(테스트 12개 추가, 변이 확인, 게이트 4종 통과, 2759 passed) 실기기에서 확인했다(2026-11-19, 사용자 시험과 `kodi.log`): 스캔("갱신 1 파일") → "All pictures" `1 / 9501`(맨 앞 시험 파일) → 컨텍스트 메뉴 제거 → 열린 목록이 곧바로 다시 읽혀 `1 / 9500` → Back 뒤 다시 열어도 `1 / 9500`. 로그에서 제거 스크립트가 끝난 직후 `GetDirectory`가 호출되고 저장본이 새 목록으로 바뀌었다. 시험 파일은 지웠고 DB는 10,000개로 돌아왔다. 알려진 한계(메뉴 밖의 변경 뒤 같은 앨범 바로 다시 열기)는 research에 적었다. T127 구현 때 "정리 뒤 같은 앨범 다시 열기"를 시험한다.
- [X] T172 [P] 라이선스 파일을 하나로 합치고 배포 패키지에서 개발 파일을 뺀다(사용자 요청 2026-11-19). 테스트가 먼저다.
  - `NOTICE.txt`의 항목 1–3(코드, 아이콘, 장소 데이터)을 `LICENSE.txt` 맨 위로 옮기고 그 뒤 "4. GNU General Public License, version 2 (full text)"로 GPL 2 원문을 그대로 붙였다(원문은 바뀌지 않았다). `NOTICE.txt`는 지웠고, 이를 가리키던 `addon.xml`(`<license>` 끝의 "Details: LICENSE.txt"와 설명 en_GB·ko_KR)과 `resources/skins/Default/media/LICENSE-icons.txt`는 `LICENSE.txt`를 가리킨다. 테스트: `tests/unit/test_licenses.py`(overview 구역 검사, GPL 원문이 항목 4에 있음, `NOTICE.txt`가 없고 어떤 배포 텍스트도 가리키지 않음)와 `tests/unit/test_resources_xml.py`.
  - 저장소 루트의 `.gitattributes`가 `.claude`, `.specify`, `specs`, `tests`, `tools`, `poc`, `docs`, `AGENTS.md`, `pyproject.toml`, `.gitignore`, `.gitattributes` 자신을 `export-ignore`로 표시한다. `git archive`에는 `addon.xml`, 진입점 4개, `LICENSE.txt`, `resources/`만 남는다. `tests/unit/test_gitattributes.py`(임시 git 저장소로 실제 `git archive`를 돌림, 최상위 새 항목이 생기면 이름을 올리거나 표시해야 통과, 변이 3개 검출)가 지킨다. 근거와 T143과의 관계는 research R14 addendum 후속(2026-11-19).
- [X] T174 [US3] 앨범 목록과 표준 앨범 관리자 화면을 고친다(Tier 2 Q9 확인에서 나온 사용자 요청 2026-11-19). 테스트가 먼저다(tdd-agent).
  - 앨범 목록: 포커스가 오른쪽 버튼으로 가면 목록의 선택 막대가 사라져 Edit·Delete가 어느 앨범에 적용되는지 알 수 없다. 목록에 포커스가 없을 때도 커서가 있는 앨범을 초점 막대, 다중 선택 색, 다른 행과 구분되는 막대로 보인다.
  - 표준 관리자: ① 앨범 이름 입력 부분을 배경색과 테두리로 입력란처럼 보이게 한다. ② 포스터 "Change" 단추를 없애고 썸네일을 단추로 쓴다(문자열 30223 삭제). 포스터가 자동(Auto)이면 새 자동 포스터 아이콘을 보인다. ③ 왼쪽 Members 패널과 오른쪽 Source 패널의 위치를 바꾼다(Source 왼쪽, Members 오른쪽). ④ 가운데 화살표를 글자가 아니라 굵고 큰 아이콘(Ionicons, MIT)으로 한다. ⑤ Members 패널에서 키보드 Delete 키로도 구성원을 뺄 수 있게 한다.
  - 새 아이콘 두 개(화살표, 자동 포스터)는 Ionicons(MIT)에서 만들며 `LICENSE-icons.txt`, `LICENSE.txt` 항목 2, `addon.xml`의 `<license>`와 설명, 관련 시험을 함께 고친다.
  - 구현 완료(2026-11-19, tdd-agent, 게이트 4종 통과, 3098개): 근거와 좌표, 아이콘 출처·해시, 키보드 Delete 키의 원인(스크립트 창에는 `ACTION_NONE`과 버튼 코드 `0xF087`만 온다)은 research R14 addendum 후속(2026-11-19, T174). 결정 대기였던 표준 관리자 목록 50·51의 "보이지 않는 커서" 문제는 T175에서 적용했다. 남은 결정: 스마트 관리자(US5)의 모양. (포스터 ↓ 이동 대상은 2026-11-20 사용자가 지금처럼 구성원 목록으로 정했다.)
  - 확인(Tier 2): quickstart Q9a. 모양과 키 동작은 아직 실제 Kodi에서 보지 못했다.
- [X] T175 [US3] 표준 앨범 관리자 화면을 더 고친다(T174를 본 사용자 요청 2026-11-19). 테스트가 먼저다(tdd-agent).
  - ① 표준 관리자의 두 목록(50, 51)도 포커스가 다른 컨트롤에 있을 때 커서 행을 앨범 목록처럼 보인다(연한 회색 행과 왼쪽 파란 띠). ② 포스터 글자와 썸네일을 제목 줄의 오른쪽 끝으로 붙이고 간격은 "앨범 이름"과 입력란 사이(17px)와 같게 한다. ③ `Delete` 단추를 오른쪽 끝(Cancel 위)으로 옮기고 이동을 위치에 맞게 고친다. ④ 소스 패널의 수에 단위(`items`, 한국어 `개`, 문자열 30239 재사용)를 붙이고, 앨범 패널의 폴더·앨범 구성원에도 수와 단위를 보인다. 수 칸이 넓어져 이름 칸을 둘 둔다(수가 없는 행은 더 넓다). ⑤ 경로 막대: 어두운 배경, 한 단계 작은 글꼴(`font12`), 막대보다 길면 자동 스크롤(`fadelabel`, 일반 `label`은 두 바퀴 뒤 멈춘다).
  - 구현 완료(2026-11-19, tdd-agent, 게이트 4종 통과, 3166개): 근거(Kodi 소스, 측정한 글자 너비)와 결정은 research R14 addendum 후속(2026-11-19, T175). 가짜에 `ControlFadeLabel`을 더하고 `kodi_api.json`에 두 태그에서 확인한 이름을 넣었다.
  - 확인(Tier 2): quickstart Q9b. 모양과 스크롤은 아직 실제 Kodi에서 보지 못했다. 남은 결정: 스마트 관리자(US5)의 모양, 최상위·`Albums` 탭에서 빈 경로 막대를 그대로 둘지.
- [X] T176 [US3] 앨범 목록과 표준 앨범 관리자를 더 고친다(T175를 본 사용자 요청 2026-11-20). 테스트가 먼저다(tdd-agent).
  - ① 앨범 목록에 제목 행 "System"과 "User"를 넣는다(설정 화면의 "Options"/"Actions"처럼; 커서는 제목에 서지 않는다). ② 시스템 앨범 제목은 약간 회색으로(수정·삭제 불가 느낌). ③ 목록 아래에 스크롤하지 않는 안내("Space 또는 0 키로 선택/해제"). ④ `Edit`은 커서 앨범만 대상으로 한다(선택은 무시). `Delete`는 선택한 앨범, 없으면 커서 앨범(변경 없음, 시험으로 고정). ⑤ 표준 관리자: 큰 화살표 ↑ 이름·↓ OK, 소스 목록 ← 탭, 구성원 목록 → `Delete`. 큰 화살표와 `Delete`의 대상 규칙은 이미 같아 시험만 더했다.
  - 구현 완료(2026-11-20, tdd-agent, 게이트 4종 통과, 3233개): 근거(Kodi 소스: `onAction`은 C++ 창 뒤에 불린다, 키맵의 Space·0)와 결정은 research R14 addendum 후속(2026-11-20, T176). 문자열 30240–30242, 가짜와 `kodi_api.json`에 `ACTION_MOVE_UP/DOWN`, `ACTION_PAGE_UP/DOWN`.
  - 확인(Tier 2): quickstart Q9c. 모양과 커서 이동은 아직 실제 Kodi에서 보지 못했다. 사용자 확인 대기: 커서가 시스템 앨범일 때 `Edit`의 알림(경로 막대 문구는 T177에서 정했다).
- [X] T177 [US3] 표준 관리자 이동·경로 막대 문구와 앨범 목록 색·안내를 고친다(T176 보고를 본 사용자 요청 2026-11-21). 테스트가 먼저다(tdd-agent).
  - ① 소스 목록의 ←와 ↑를 켜져 있는 탭(`Folders/Files` 또는 `Albums`)으로 보낸다(조건부 `onleft`/`onup`과 창 속성 `source_tab`). ② 앨범 목록에서 커서가 있는 행의 시스템 앨범 이름을 사용자 앨범과 같은 색으로. ③ 경로 막대에 경로가 없을 때 "Picture Sources"(최상위)와 "User Albums"(`Albums` 탭)를 보인다. ④ 목록 아래 안내 앞에 전구 아이콘(`bulb.png`, Ionicons `bulb-outline`, MIT).
  - 구현 완료(2026-11-21, tdd-agent, 게이트 4종 통과, 3258개): 근거(Kodi 소스의 `GetNavigation`, `Window.Property`가 읽는 창)와 결정은 research R14 addendum 후속(2026-11-21, T177). 문자열 30243·30244, `LICENSE.txt`와 `media/LICENSE-icons.txt`에 `bulb.png`.
  - 확인(Tier 2): quickstart Q9d. 조건부 이동이 실제 Kodi에서 되는지와 전구 모양은 아직 보지 못했다. `addon.xml` 설명의 아이콘 크레딧에 `bulb.png`가 없었다(T178에서 보충했다).
- [X] T178 [US3] 앨범 목록의 System·User 그룹을 접고 펼친다(사용자 요청 2026-11-21). 테스트가 먼저다(tdd-agent).
  - ① 제목 행에서 OK(Enter/Return, 클릭)로 그룹을 접고 펼친다: 접으면 그 그룹의 앨범 행이 목록에서 빠지고 커서는 제목에 남는다. 제목 오른쪽 끝에 화살표(▾ 펼침, ▸ 접힘). ② 제목에 그룹의 앨범 수를 함께 보인다("System (5)", 접혀 있어도 전체 수). ③ 접으면 숨는 앨범의 선택은 풀고 보이는 앨범의 선택은 순서대로 남긴다. ④ 제목에서 Space, 0, 컨텍스트 메뉴는 아무 일도 하지 않는다. ⑤ 앨범이 없는 그룹("User (0)")은 화살표가 없고 OK도 아무 일이 없다. ⑥ 실행을 시작할 때 System은 접히고 User는 펼쳐진다. 접힘은 같은 실행 동안만 기억한다(앨범을 열었다 돌아와도, 저장·삭제 뒤에도 그대로). ⑦ 제목에도 커서가 서므로 T176의 "제목에서 커서를 옮겨 내는" 코드를 없앴다(`_settle`, `_nearest_album`, `window.MOVE_UP/PAGE_UP`). ⑧ `addon.xml` 설명의 아이콘 크레딧에 `bulb.png`와 접기 화살표(`chevron_down.png`, `chevron_forward.png`)를 더했다.
  - 구현 완료(2026-11-21, tdd-agent, 게이트 4종 통과, 3353개): 근거와 결정은 research R14 addendum 후속(2026-11-21, T178). 문자열 30245, `Selection.restore`, 접기 화살표 아이콘 둘(Ionicons `chevron-down`, `chevron-forward`, MIT).
  - 확인(Tier 2): quickstart Q9e. 접고 펼치는 모양과 키·마우스 동작은 아직 실제 Kodi에서 보지 못했다. 제목 밑줄이 초점 막대 아래로 비쳐 보이는 것은 괜찮다고 사용자가 확인했다(2026-11-21).
- [X] T179 [US3] 앨범 목록 제목에서 키보드·리모컨 OK를 두 번 눌러야 접고 펼쳐지는 문제를 고친다(Tier 2 버그, 사용자 보고 2026-11-21: 마우스는 곧바로 되는데 키보드·리모컨은 두 번). 테스트가 먼저다(tdd-agent).
  - 원인(Kodi 소스와 kodi.log): `_show()`가 `reset()` 뒤에 행마다 항목을 만들며 붙여 포커스를 가진 목록이 몇 프레임 비어 있었고, Kodi가 빈 목록의 포커스를 버려서 다음 키 입력이 포커스 복구에 쓰였다. 근거와 단계는 research R14 addendum 후속(2026-11-21, T179).
  - 구현 완료(2026-11-21, tdd-agent, 게이트 4종 통과, 3379개): `_show()`가 항목을 모두 만든 뒤 `reset()`과 `addItems()`를 이어서 부른다. 가짜 Kodi에 `ControlList.addItems`, 프레임 모델(`ListItem` 호출이 메인 루프를 돌려 빈 목록이 포커스를 잃음), `State.window_default_controls`, `fakekodi.press_ok()`(키보드·리모컨 OK)를 더했다.
  - 같은 순서가 `standard_manager.py`의 `_fill_source`와 `_fill_members`에 있었다. T179에서는 고치지 않았고 사용자 요청으로 T180에서 고쳤다.
  - 확인(Tier 2): quickstart Q9e ⑧. 아직 실제 Kodi에서 보지 못했다.
- [X] T180 [US3] 표준 관리자에서 목록을 다시 채울 때 포커스를 잃는 문제를 고친다(Tier 2 버그, 사용자 보고 2026-11-22). 테스트가 먼저다(tdd-agent).
  - ① 소스 목록에서 폴더에 OK로 들어가거나 올라온 직후 첫 키 입력이 버려진다. ② 구성원 목록에서 Delete 키로 지운 뒤 포커스가 간헐적으로 소스 목록으로 옮겨 간다. 원칙: 지운 뒤 구성원 목록의 다음 항목에 포커스가 남고(마지막을 지웠으면 새 마지막), 구성원 목록이 비는 경우에만 소스 목록으로 옮긴다(소스 목록도 비어 있으면 Folders/Files 탭).
  - 원인(Kodi 소스와 kodi.log): T179와 같다. `_fill_source`·`_fill_members`가 `reset()` 뒤에 `load()`와 행마다 항목 만들기·`addItem`을 해서 포커스를 가진 목록이 몇 프레임 비어 있었다. 소스 목록은 기본 컨트롤도 같은 목록이라 포커스를 잃고 다음 키가 버려지고, 구성원 목록은 기본 컨트롤인 소스 목록으로 포커스가 넘어갔다. 근거와 단계는 research R14 addendum 후속(2026-11-22, T180).
  - 구현 완료(2026-11-22, tdd-agent, 게이트 4종 통과, 3391개): 두 목록 모두 항목(과 `load()`)을 먼저 처리한 뒤 `reset()`과 `addItems()`를 이어서 부른다. `_focus_source()`(onInit과 공유)와 `_remove()`의 "구성원 목록에 포커스가 있었고 비었으면 소스 목록으로" 이동. Delete 단추로 지울 때는 포커스를 단추에 둔다(요청이 구성원 목록의 Delete 키였다는 해석). 가짜 Kodi는 바꾸지 않았고 시험 fixture가 실제 XML의 `<defaultcontrol>`을 선언한다.
  - 확인 결과(2026-11-23, quickstart Q9f, 사용자): 이상 없다. 다만 kodi.log에 `Control 51 in window 13001 has been asked to focus, but it can't`가 여러 번 나온다고 해서 로그를 직접 확인했다: 이 줄은 표준 관리자를 연 횟수와 같은 7번이고, 7번 모두 `Loading skin file`(창 열기) 1~5 ms 뒤에 찍혔다. 창을 연 뒤의 작업(폴더 이동, 삭제)에서는 한 번도 나오지 않았고 error 수준의 `Skipped N duplicate messages`도 없으며 Python 예외는 0건이다(고치기 전 로그에는 열 때가 아닌 시점의 줄과 error 수준의 `Skipped` 줄이 있었다). 열 때 한 줄은 알려진 것이다(research T179·T180 addendum: Kodi가 창을 열 때 아직 비어 있는 목록에 기본 컨트롤 포커스를 주려다 실패하고, `onInit`의 `setFocusId`가 채운 뒤 포커스를 준다). 앨범 목록(13000)과 포스터 선택 창(13002)도 열 때마다 한 줄씩이다.
- [X] T181 [US3] 선택 토글 컨텍스트 메뉴 항목의 영어 문구를 `Select/deselect`에서 `Select/Deselect`로 바꾼다(사용자 요청 2026-11-23). 테스트가 먼저다(tdd-agent).
  - 구현 완료(2026-11-23, tdd-agent, 게이트 4종 통과, 3391개): 문자열 30213의 msgid를 en_gb와 ko_kr에서 바꿨다(한국어 번역 "선택/해제"는 그대로). 기대 문구를 먼저 바꿔 시험 8건이 문구 때문에 실패하는 것을 보았다. `test_strings.py::test_korean_entries_keep_the_english_msgid`가 두 PO 파일의 msgid가 어긋나는 것을 잡는다. 안내 문구 "Press Space or 0 to select or deselect albums."(30242)는 메뉴 항목의 인용이 아니라 보통 문장이라 그대로 둔다.
  - 확인 결과(2026-11-23, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. (quickstart Q9g ②: 앨범 목록과 표준 관리자 소스·앨범 패널의 컨텍스트 메뉴가 영어로 `Select/Deselect`로 보인다.)
- [X] T182 [US3] 포스터 선택 대화상자에 커서가 있는 사진의 썸네일 미리보기를 보인다(사용자 요청 2026-11-23: 오른쪽 Cancel 버튼 아래). 테스트가 먼저다(tdd-agent).
  - 설계: Kodi 기본 선택 대화상자(Estuary `DialogSelect`)는 오른쪽에 Cancel 버튼만 있고 미리보기를 둘 자리가 없으며, 상세 보기(`useDetails`)는 썸네일을 목록 행 안에 넣을 뿐이고 스크립트가 스킨의 대화상자에 컨트롤을 더할 수도 없다. 그래서 애드온의 자체 모달 창 `script-picturelib-poster.xml`(`ui/poster_picker.py`)을 만들었다. 근거와 배치는 research R14 addendum 후속(2026-11-23).
  - 구현 완료(2026-11-23, tdd-agent, 게이트 4종 통과, 3480개): 창은 다른 창과 같은 모양(어두운 패널과 테두리, 제목 "Poster")이고 왼쪽 목록(자동 항목 + 파일 이름), 가운데 스크롤 막대(항목이 많을 때만), 오른쪽 열의 위에 Cancel 버튼, 아래쪽에 230x230 미리보기다(처음에는 Cancel 바로 아래였고 T185에서 열의 아래쪽으로 옮겼다). 미리보기는 스킨이 커서 행의 `thumb`를 읽어 그리므로 커서가 움직일 때 Python이 돌지 않는다. 항목은 `offscreen=True`로 만들고(`window.list_item(offscreen=)`) `addItems` 한 번, `selectItem`, `setFocusId` 순서다(T179·T180). 미리보기 경로는 자격 증명이 없는 경로다. `_change_poster`는 후보 질의·이미지만 거르기·미리 선택을 그대로 두고 `ui.select` 대신 `poster_picker.pick`을 부른다(`ui.select`는 다른 곳이 쓴다). 새 문자열은 없다(제목 30226, Cancel 30002, 자동 30228). 가짜 Kodi에는 GUI 잠금 호출 횟수 `State.gui_lock_calls`만 더했다.
  - 시험: 통합 `test_ui_poster_picker.py`(13건)와 XML 구조 `test_resources_xml_poster.py`(28개), 표준 관리자의 포스터 시험 7개를 새 창에 맞게 다시 썼고(`_run`은 관리자 창을 돌려준다) 시험 2개를 더했다(Cancel·Back은 포스터를 그대로 둔다, 공유 경로 미리보기에 자격 증명 없음). 변경 실험 14종을 모두 시험이 잡았고 하나(`setFocusId`를 `addItems` 앞에서 부르는 것)만 살아남았다고 보고했다(직접 다시 돌리지는 않았다). 이유: 가짜의 `setFocusId`가 빈 목록에도 곧바로 포커스를 준다. 가짜가 빈 목록의 포커스를 거절하게 하면 이 포스터와 무관한 기존 시험 12개가 깨져서 따로 하기로 했다.
  - 알아 둘 점: ① 표준 관리자 위에 창을 열면 어두운 가림막이 두 겹이라 뒤의 관리자가 더 어둡게 보일 수 있다. ② 미리보기로 본 큰 사진은 Kodi의 썸네일 캐시에 들어간다. ③ 공유(SMB) 경로의 첫 미리보기는 느릴 수 있다. ④ `test_resources_xml.py`의 창 전체 검사 3개는 `["albums", "standard"]` 목록을 직접 써서 포스터 창은 `test_resources_xml_poster.py`에 같은 검사를 따로 두었다(나중에 `list(WINDOW_XML)`로 합치면 중복을 지울 수 있다). `tests/unit/test_licenses.py`의 `_SHIPPED_TEXTS`에 새 XML을 더했다.
  - 확인 결과(2026-11-23, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. (quickstart Q9h: 포스터 선택 창과 미리보기.)
- [X] T183 [US3] 앨범 목록에 스크롤 막대를 추가한다(사용자 요청 2026-11-23: 사용자 앨범이 많아져도 막대가 보이지 않았다). 테스트가 먼저다(tdd-agent).
  - 구현 완료(2026-11-23, tdd-agent, 게이트 4종 통과, 3397개): `script-picturelib-albums.xml`에 세로 스크롤 막대(id 60, 너비 12, 목록과 같은 위치·높이, 목록 오른쪽 가장자리와 버튼 열 사이)를 더하고 목록의 `pagecontrol`로 이었다. `showonepage`를 false로 해서 행이 한 화면에 다 들어가면 Kodi가 숨긴다(Kodi 21.3 `GUIScrollBarControl::IsVisible`). 이 애드온의 `white.png`만 쓴다(트랙 FF2E353F, 막대 FF555E6B, 포커스 FF12B2E7, 마디 텍스처는 빈 값). 키보드 포커스가 막대로 가는 경로는 없다. XML 구조 시험 6개(`test_resources_xml.py`)를 더했고 변경 실험 9종을 모두 시험이 잡았다고 보고했다(직접 다시 돌리지는 않았다). 막대가 목록 배경의 오른쪽 끝(x=1230)과 2px 겹치는 것을 보고받아 막대의 left를 1228에서 1230으로 옮겼다(시험 통과).
  - 알아 둘 점: ① 막대 트랙(FF2E353F)과 목록 배경(FF232830)의 대비가 작다. 실제 Kodi에서 보고 정한다. ② `ALBUMS_SCROLLBAR`는 시험에서만 쓴다(Python은 id 60을 쓰지 않는다; 60은 WindowXML 보기 컨트롤 범위 50~59 밖이다). ③ 표준 관리자의 소스·앨범 패널 목록에는 이때 넣지 않았다(요청이 앨범 목록이었다). 사용자가 이어서 요청해 T184에서 넣었다.
  - 확인 결과(2026-11-23, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. (quickstart Q9g ①: 앨범 목록 스크롤 막대.)
- [X] T184 [US3] 표준 관리자의 소스 패널·앨범 패널 목록에도 스크롤 막대를 추가한다(사용자 요청 2026-11-23; 막대 색과 목록 배경 색은 현재 괜찮다고 했다). 테스트가 먼저다(tdd-agent).
  - 구현 완료(2026-11-23, tdd-agent, 게이트 4종 통과, 3501개): `script-picturelib-standard.xml`에 막대 둘을 더했다. 소스 목록(51)의 막대 id 61(720,210, 10x580), 앨범 목록(50)의 막대 id 60(1560,160, 10x560). 목록의 행(680)과 배경은 그대로 두고, 목록 오른쪽 끝과 패널 배경 오른쪽 끝 사이의 10px 틈에 배경 가장자리와 맞춰 놓았다(그래서 앨범 목록의 막대(12px)보다 2px 얇다). 색과 규칙은 T183과 같다(트랙 FF2E353F, 막대 FF555E6B, 포커스 FF12B2E7, `showonepage` false, 마디 텍스처는 빈 값). 마우스로 막대를 누른 뒤의 이동은 왼쪽이 자기 목록, 오른쪽이 목록의 오른쪽과 같다(소스 막대 51/34, 앨범 막대 50/40). 키보드가 막대로 가는 경로는 없다. `common.py`에 `STANDARD_MEMBERS_SCROLLBAR = 60`, `STANDARD_SOURCE_SCROLLBAR = 61`. XML 구조 시험 7개(16건)를 `test_resources_xml.py`에 더했고 기존 시험은 바꾸지 않았다. 변경 실험 7종을 모두 시험이 잡았다고 보고했다(직접 다시 돌리지는 않았다).
  - 작업 사고: tdd-agent가 셸 명령의 상대 경로 때문에 저장소의 `tests/unit/test_resources_xml.py`를 잠시 덮어썼다가 기준 복사본으로 되돌렸다. 되돌린 파일은 기준과 바이트까지 같고(`cmp`), 저장소의 다른 py·xml·json·po 파일도 기준 목록(md5)과 모두 같음을 확인했다(차이는 내가 반영한 T185의 두 파일뿐). 수정 시각만 바뀌었다.
  - 확인 결과(2026-11-23, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. (quickstart Q9i: 표준 관리자 두 목록의 스크롤 막대.)
- [X] T185 [US3] 포스터 선택 창의 미리보기를 오른쪽 열의 아래쪽으로 옮긴다(사용자 요청 2026-11-23: "cancel button pane의 아래쪽에 맞춰"). 테스트가 먼저다(tdd-agent).
  - 해석: 미리보기 틀의 아래 가장자리를 목록의 아래 가장자리(y=680)와 같게 한다(Cancel의 위가 목록의 위와 같은 높이인 것의 거울 배치). 틀 930,450 230x230, 안쪽 배경 932,452, 이미지 940,460 210x210으로 위치만 옮겼고 다른 컨트롤은 그대로다. 다른 뜻이었다면 숫자만 바꾸면 된다.
  - 구현 완료(2026-11-23, tdd-agent, 게이트 4종 통과, 3485개): 시험 2개를 더했다(틀의 아래 가장자리가 목록의 아래 가장자리와 같다, 틀과 안쪽 배경·이미지의 여백이 위아래·좌우로 같다). 변경 실험 4종을 모두 시험이 잡았다고 보고했다(직접 다시 돌리지는 않았다). 기존 시험은 바꾸지 않았다.
  - 확인 결과(2026-11-23, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. (quickstart Q9h ②: 미리보기가 오른쪽 열 아래쪽에 있다.)
- [X] T186 [US3] Tier 2 버그: "빈 앨범 자동 삭제"가 켜져 있어도 표준 관리자에서 구성원을 모두 지우고 저장하면 앨범이 남는다. 테스트가 먼저다(tdd-agent).
  - 원인: 사양(PRD §7.4.1, FR-021)이 이 설정을 사진 레코드 삭제(제거·정리·자동 업데이트) 때만 적용하게 했고, 관리자 저장 경로(`library.albums.save_standard`)에는 삭제 코드가 없다. 설정을 읽는 곳은 삭제 뒤 훅 `_delete_empty_albums` 하나뿐이다. 로그로 볼 문제가 아니라 사양의 빈틈이다.
  - 사용자 결정(2026-11-23): ① 설정이 켜져 있으면 저장한 앨범의 결과 수(DB 기준)가 0일 때 삭제한다. 새 앨범(구성원 없이 저장)도 포함한다. ② 저장 전에 삭제될 앨범 이름을 확인 창으로 알린다(저장 뒤 알림이 아님). "아니오"이면 아무것도 바꾸지 않고 관리자에 남는다.
  - 해석(내가 정함): 삭제 범위는 기존 훅과 같은 연쇄(저장한 앨범, 그 앨범이 비게 만든 상위 앨범, 이미 비어 있던 앨범)이고, 저장한 앨범이 비어 있지 않으면 다른 앨범은 지우지 않는다. 확인 창에는 이 앨범들이 모두 나열된다. 삭제하고 닫을 때는 "저장했다" 알림을 띄우지 않는다(확인 창이 이미 알렸다. T200 뒤에는 삭제한 앨범 수 알림 하나만 띄운다). 다른 범위(저장한 앨범과 상위 앨범만)를 원하면 바꾼다.
  - 구현 완료(2026-11-23, tdd-agent, 게이트 4종 통과, 3525개): `SaveResult.deleted`, `save_standard`의 본문을 뗀 `_save_in_transaction`과 `_delete_if_emptied`, 확인 창용 `plan_save_standard`(저장을 해 보고 롤백), 관리자 `_save_job`의 확인(문자열 30246)과 `_saved`. 시험 24개를 더했다(서비스 `test_standard_albums.py`, 관리자 `test_ui_standard_manager.py`). 변경 실험 17종 가운데 16종을 시험이 잡았고 살아남은 하나는 동등한 변경(`_delete_if_emptied`의 설정 확인 삭제)이다. 직접 다시 돌리지는 않았다. 앨범 목록 시험은 기존 코드뿐이라 더하지 않았다. 실기 확인은 통과했다(2026-11-24, Q9j, 사용자).
  - 문서: PRD §7.4.1, spec FR-021, contracts/album-manager-ui.md §3 OK 행, quickstart Q9j, research R14 addendum 2026-11-23(T186).
  - 확인 결과(2026-11-24, Q9j, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없이 작동한다. 이어서 사용자가 문안 변경(T187)과 빈 앨범 저장 거부(T188)를 요청했다. T188 뒤로는 구성원이 하나도 없는 저장이 확인 창 앞에서 막히므로, 이 확인 창은 구성원은 있는데 결과 수가 0인 앨범(구성원이 현재 Source 밖의 사진뿐이거나 비어 있는 앨범뿐인 경우)에만 뜬다.
- [X] T187 [US3] 빈 앨범 자동 삭제 확인 창의 문안을 바꾼다(사용자 요청 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 문안(세 줄): `"빈 앨범 자동 삭제"가 켜져 있어서 사진이 없는 다음 N개 앨범이 삭제됩니다.` / `앨범1, 앨범2 ... 앨범N` / `진행할까요?`. 문자열 30246에 `{count}`를 더하고 줄바꿈은 Kodi의 `[CR]`로 넣는다. 영어는 `With "Delete empty albums automatically" on, these albums with no pictures will be deleted ({count}):[CR]{albums}[CR]Proceed?`로 정했다(1개일 때 "1 albums"가 되지 않게 개수를 괄호에 넣었다).
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3537개): 문자열 30246을 `[CR]`로 세 줄로 바꾸고 `count`를 넘긴다. 한국어 문안은 `test_strings.py`의 형식 시험으로, 영어 문안은 관리자 시험으로 본다. T188과 같은 작업에서 했다. 실기 확인은 통과했다(2026-11-24, Q9k, 사용자).
- [X] T188 [US3] 앨범 관리자에서 구성원이 하나도 없는 앨범은 저장하지 않고 "앨범이 비어 있습니다."를 OK 단추만 있는 대화상자로 알린다(사용자 요청 2026-11-24: "빈 앨범 자동 삭제" 옵션과 무관하게 새로 만들거나 수정한 뒤 구성원이 없는 채로 OK를 누를 때). 테스트가 먼저다(tdd-agent).
  - 해석(내가 정함): ① 이름 검증이 먼저다(이름이 비었으면 이름 오류가 뜬다). ② 규칙은 UI에만 둔다. `library.albums.save_standard`는 빈 앨범을 계속 허용한다(사진 삭제로 비게 된 앨범과 기존 시험이 빈 앨범을 쓴다). ③ 그래서 관리자로는 빈 앨범을 만들 수 없다(사용자도 알고 있다). ④ 스마트 앨범 관리자(US5)는 아직 없으므로 표준 관리자만 바꾼다. 스마트 앨범에도 같은 규칙이 필요한지는 US5에서 정한다. ⑤ 구성원이 있는데 결과 수가 0인 앨범은 이 거부에 걸리지 않고 T186의 확인 창으로 간다.
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3537개): `_save`가 이름 검증 뒤 `self._edit.members`가 비면 `ui.ok(30247)`를 띄우고 돌아온다(문자열 30247 추가). 시험 13개를 더했고 기존 시험은 하나를 지우고 일곱 개에 구성원을 주었으며 T186 관리자 시험 여섯 개를 구성원은 있는데 결과 수가 0인 데이터로 옮겼다(research R14 addendum 2026-11-24). 변경 실험 16종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다. 실기 확인은 통과했다(2026-11-24, Q9k ①~④, 사용자; ⑤는 시험할 앨범이 없어 통과로 처리, ⑥은 기본 이름이 들어가 고칠 것 없음).
  - 문서: PRD §7.4.1·§7.11.2, spec FR-021·FR-028, contracts/album-manager-ui.md §3 OK 행, quickstart Q9j·Q9k, research R14 addendum 2026-11-24(T187, T188).
  - 확인 결과(2026-11-24, Q9k, 사용자): ①~④ 이상 없다. ⑤(구성원은 있는데 결과 수가 0인 앨범의 확인 창)는 그런 앨범이 없어 하지 못했다. 앨범 관리자로 앨범을 만드는 한 그런 앨범이 생길 가능성이 매우 낮다고 사용자가 판단해 통과로 한다(세 줄 줄바꿈의 실기 확인은 하지 못했다; 시험으로만 확인). ⑥은 가상 키보드에서 이름을 지우고 OK를 누르면 기본 이름 "새 앨범"이 들어가 이름 없는 앨범이 애초에 만들어지지 않으므로 고칠 것이 없다.
- [X] T189 [US3] 앨범 목록에서 앨범을 삭제할 때도 "빈 앨범 자동 삭제"를 적용한다(사용자 요청 2026-11-24: 앨범 B의 유일한 구성원이 앨범 A일 때 A를 삭제하면 설정이 켜져 있을 때 B도 삭제). 테스트가 먼저다(tdd-agent).
  - 배경: T188 뒤로 표준 관리자로는 빈 앨범을 만들 수 없어서 이 설정이 일하는 곳은 사진 레코드 삭제와 앨범 삭제뿐이다. 앨범 삭제 경로(`library.albums.delete_albums`)에는 설정을 보는 코드가 없었다(PRD §7.4.1이 사진 레코드 삭제만 적었다). 사양의 빈틈이다.
  - 해석(내가 정함): ① 삭제 범위는 기존 훅(`_delete_empty_albums`)과 같다. 곧 연쇄(C ⊃ B ⊃ A에서 A를 지우면 B, C)와 이미 비어 있던 앨범이 들어간다(PRD §7.4.1의 정의). ② 확인 창은 새 문자열 없이 "함께 삭제될 앨범" 줄에 고른 앨범과 연쇄로 지워질 앨범을 이어서 나열하고, "구성원이 줄어드는 앨범" 줄에는 남는 앨범만 나열한다. ③ 확인 창을 위해 `plan_album_deletion`이 삭제를 해 보고 롤백한다(`plan_deletion`과 같은 방식). 고른 앨범과 연쇄로 지워진 앨범을 구분해 표시하기를 원하면 줄을 나눈다.
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3553개): `delete_albums`가 같은 트랜잭션에서 `_delete_empty_albums`를 불러 연쇄 삭제하고(지울 앨범이 없으면 돌리지 않음), `plan_album_deletion`이 삭제를 해 보고 롤백해 `AlbumDeletionPlan(shrinking, also_deleted)`를 돌려준다. 앨범 목록 확인 창은 새 문자열 없이 "함께 삭제될 앨범"에 고른 앨범과 연쇄로 지울 앨범을 이어 나열하고 "구성원이 줄어드는 앨범"에는 남는 앨범만 나열한다. 시험이 서비스와 앨범 목록에서 연쇄, 체인, 설정 끔, 이미 비어 있던 앨범, 계획의 롤백, 시스템·모르는 ID, 연쇄 오류 시 되돌림을 본다. 변경 실험 14종(T190 포함)을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다. 기존 시험은 `plan_album_deletion` 반환형 때문에 하나를 고쳤다. 실기 확인은 통과했다(2026-11-24, Q9l, 사용자). 뒤의 Codex 검토에서 연쇄 삭제 때 "구성원이 줄어드는 앨범"이 빠지는 경우가 나와 T197로 고쳤다.
  - 문서: PRD §7.4.1·§8, spec FR-021, contracts/album-manager-ui.md §2 Delete 행, data-model §6.1, quickstart Q9l.
  - 확인 결과(2026-11-24, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. (사용자가 "Q9i"라고 적었으나 Q9i는 11-23에 이미 통과했고 직전에 안내한 것이 Q9l이라 Q9l의 결과로 기록했다.)
- [X] T190 [US3] "빈 앨범 자동 삭제"의 기본값을 켜짐으로 바꾼다(사용자 요청 2026-11-24). 테스트가 먼저다(tdd-agent).
  - `resources/settings.xml`의 기본값을 `true`로 한다. 가짜 Kodi가 `settings.xml`의 기본값으로 설정을 채우므로 거의 모든 시험의 출발 상태가 바뀐다. 시험이 서비스로 빈 앨범을 마음대로 만들기 때문에 공용 `kodi` 픽스처가 이 설정을 끈 채로 시작하게 하고(시험이 필요할 때 켠다), 실제 기본값은 `test_settings_xml.py`와 기본값 시험이 지킨다(tdd-agent가 어떻게 했는지는 구현 완료 줄).
  - 구현 완료(2026-11-24, tdd-agent): 기본값만 바꾸면 시험 153개가 깨져서 `tests/conftest.py`의 자동 픽스처 `_fresh_kodi`가 이 설정을 끈 채로 시작하게 했다(`kodi` 픽스처는 자동이 아니라서 시험 55개가 남았다). 실제 기본값은 `test_settings_xml.py`와 `test_kodi_adapters.py`의 시험이 지킨다. 기존 시험은 "(기본)" 문구를 지우고 설정을 명시적으로 끈 것이 세 개다.
  - 알아 둘 점: ① 이미 설정을 저장한 프로필(Kodi가 `addon_data/.../settings.xml`에 값을 쓴 경우)은 기본값이 바뀌어도 저장된 값을 쓴다. ② 기본값이 켜짐이면 사진 제거·정리·자동 업데이트도 처음부터 빈 앨범을 지우므로, 그 확인 창(FR-019)의 "함께 삭제될 앨범" 줄이 평소에 더 자주 뜬다. ③ PRD §7.14 표와 §7.4.1을 고쳤다.
- [X] T191 [US1] 제거 확인 창의 문구와 단추 순서를 바꾼다(사용자 요청 2026-11-24, Tier 2 Q3). 테스트가 먼저다(tdd-agent).
  - 요청: 질문을 "PictureLib에서 지울까요? 원본 파일은 지워지지 않습니다."로, 단추를 왼쪽부터 "지움", "지우고 스캔 제외", "취소" 순으로 한다.
  - 후속 결정(같은 날, 사용자): 한국어의 "지움/제거/삭제"가 섞여 보이므로 "삭제"로 통일한다. 최종 문구: 질문 "PictureLib에서 삭제할까요? 원본 파일은 삭제되지 않습니다."(#30118), 단추 "삭제"(#30122)·"삭제하고 스캔 제외"(#30123)·"취소", 메뉴 항목 "PictureLib에서 삭제"(#30109), 안내 "PictureLib에서 삭제할 사진이 없습니다: {name}"(#30117), 완료 "PictureLib에서 {count}레코드를 삭제했습니다."(#30124). 영어는 그대로 "Remove"다. 산문의 "제거"(PRD 등 문서의 기능 이름)는 바꾸지 않았다.
  - 원인과 방법(Kodi 소스 확인 2026-11-24): Estuary의 `DialogConfirm.xml`은 단추를 예(11), 아니오(10), 사용자 지정(12) 순서로 가로로 늘어놓고 스크립트가 순서를 바꿀 수 없다. 그래서 칸에 붙이는 이름을 바꾼다: 예 칸 = 지움, 아니오 칸 = 지우고 스캔 제외, 사용자 지정 칸 = 취소. 처음 포커스는 안전한 "취소"여야 하므로 `yesnocustom`의 `defaultbutton`에 사용자 지정 단추의 컨트롤 ID 12를 넘긴다(Kodi 20.5와 21.3 모두 `defaultbutton`을 `SET_CONTROL_FOCUS(m_defaultButtonId, 0)`으로 그대로 쓴다. Python은 `DLG_YESNO_NO_BTN`·`DLG_YESNO_YES_BTN`만 내보내므로 숫자로 넘긴다). 뒤로 가기(-1)는 지금처럼 취소다.
  - 해석(내가 정함): 영어 문자열은 그대로 두고 ko_kr만 바꾼다(요청이 한국어 문구였다). 컨텍스트 메뉴 항목 "PictureLib에서 제거"와 완료 알림 "…레코드를 제거했습니다", 요약의 "삭제 대상"은 그대로라서 "지움/제거/삭제"가 섞여 보인다. 통일을 원하면 말해 달라. Estuary가 아닌 스킨은 단추 순서가 다를 수 있다.
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3637개): `ui.yes_no_custom`에 `focus`(기본 `ui.NO`)를 더해 `defaultbutton`(NO 10, YES 11, 사용자 지정 12)으로 넘기고, `library/remove.py`는 예 칸 = 삭제, 아니오 칸 = 삭제하고 스캔 제외, 사용자 지정 칸 = 취소로 놓고 처음 포커스를 취소에 둔다. ko_kr 문자열 6개(#30109, #30117, #30118, #30122, #30123, #30124)를 "삭제"로 바꿨다. 기존 시험은 스크립트한 답의 뜻이 바뀌어 `test_remove.py`·`test_context_library.py`를 고쳤다. 변경 실험 16종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다.
  - 확인 결과(2026-11-24, Q3a, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다(T192 줄과 함께).
- [X] T192 [US1] "제외 경로 관리" 목록을 애드온 자신의 창으로 바꾸고 Enter·Space·0으로 선택하게 하며 아래에 고정 안내를 둔다(사용자 요청 2026-11-24, Tier 2 Q3). 테스트가 먼저다(tdd-agent).
  - 요청: ① Enter 외에 Space와 숫자 0으로도 선택 ② 앨범 관리자처럼 아래에 고정 안내(전구 아이콘과 "Enter, Space 또는 0 키를 눌러 앨범을 선택하거나 선택을 해제합니다.").
  - 방법: Kodi 기본 `multiselect` 대화상자는 스크립트가 키와 컨트롤을 더할 수 없어서(T182와 같은 이유) 자체 `WindowXMLDialog`로 만든다(`script-picturelib-exclusions.xml`, `ui/exclusions.py`). 선택 토글은 앨범 목록과 같은 `common.Selection`·`common.is_toggle`을 쓴다. `ui.multi_select`는 이 목록만 썼으므로 다른 곳에서 안 쓰면 지운다.
  - 해석(내가 정함): 안내 글에서 "앨범"을 "경로"로 바꿨다(이 목록은 제외 경로다): "Enter, Space 또는 0 키를 눌러 경로를 선택하거나 선택을 해제합니다." 앨범 목록의 안내("Space 또는 0 키를 눌러 앨범을…")는 그대로다(그 목록에서 Enter는 앨범을 연다). OK는 선택한 경로를 해제하고 Cancel·뒤로 가기·선택 없이 OK는 아무것도 하지 않는다(기존 `multiselect`와 같다).
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3637개): `ui/exclusions.py`의 `ExclusionsWindow`와 `script-picturelib-exclusions.xml`(제목, 목록, 스크롤 막대, OK·Cancel, 목록 아래 전구와 안내), 새 문자열 #30137, 컨트롤 ID `EXCLUSIONS_*`. Enter(클릭)·Space·0이 토글하고 OK가 해제한다. `ui.multi_select`와 그 시험을 지웠다. 변경 실험 38종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다. 실기 확인은 T191 줄의 Q3a 확인 결과와 같다(이상 없음, 2026-11-24).
  - 문서: PRD §7.3.2·§7.3.3, spec FR-014, quickstart Q3a, research R14 addendum 2026-11-24(T191, T192).
- [X] T193 [US1] Tier 2 버그: 소스를 공유로 바꾼 프로필에 옛 `sources.xml`이 남아 있으면 애드온이 그 파일을 읽어 마스터의 Source를 "사진 Source에 속하지 않습니다"로 거부한다(R4, 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 로그(Tier 2 워크플로 ①): 애드온 v0.1.0, 프로필 `own`(`profiles.xml`의 `hassources` false)에서 kodi.log에 `special://profile/ is mapped to: special://masterprofile/profiles/own/`와 `CMediaSourceSettings: loading media sources from special://masterprofile/sources.xml`. 사진 창에는 마스터의 Source가 보이는데 `profiles/own/sources.xml`(옛 Source 하나)이 디스크에 남아 있었다.
  - 원인(②, Kodi 21.3 소스): `CMediaSourceSettings::GetSourcesFile()`은 파일이 있는지가 아니라 프로필의 `hasSources()` 플래그로 정한다(참이면 `GetProfileUserDataFolder()`, 아니면 `GetUserDataFolder()`, 곧 마스터 폴더. 존재 검사 없음). 애드온의 `library/sources.py`는 research R4 결정("프로필 폴더에 `sources.xml`이 있으면 그것, 없으면 마스터")대로 파일 존재로 정해서 어긋났다. 플래그는 `special://masterprofile/profiles.xml`의 `<hassources>`(태그가 없으면 참)이고 프로필의 `<directory>`는 마스터 사용자 데이터 폴더 기준 상대 경로(`profiles/own/`)다.
  - 고치는 방법(③④): `profiles.xml`에서 현재 프로필(`special://profile/`과 같은 폴더)의 `hassources`를 읽어 거짓이면 마스터의 `sources.xml`만 읽는다. 읽을 수 없거나 맞는 항목이 없거나 참이면 지금 규칙(프로필 파일이 있으면 그것, 없으면 마스터)을 그대로 둔다(최소 변경; 참인데 파일이 없을 때 Kodi는 Source 없음으로 보지만 마스터로 되돌아가는 기존 동작은 그대로 둔다).
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3652개): `library/sources.py`의 `_profile_has_sources()`와 `_sources_file_text()`. `test_sources.py`에 15개를 더했고(36 → 51) 기존 시험은 바꾸지 않았다. 변경 실험 11종 가운데 10종을 시험이 잡았고 살아남은 하나는 동등 변경이다. 직접 다시 돌리지는 않았다.
  - 확인 결과(2026-11-24, R4 시험 3 재확인, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. 소스를 공유로 바꾼 프로필 `own`에서 마스터의 `t2-mtime`을 재귀 스캔하니 등록됐고(`own`의 DB에 `tier2/mtime` 3건, 앞서 스캔한 `tier2-p1` 2건) "사진 Source에 속하지 않습니다"가 나오지 않았다.
  - 문서(⑤): research R4 결정과 addendum 2026-11-24(R4 Tier 2), quickstart §4 R4 행.
- [X] T194 [US1] Tier 2 버그: Kodi 시간대 설정을 바꾸면 다음 스캔에서 모든 파일이 갱신으로 처리되고 이미 처리한 비디오의 촬영 시각이 새 시간대로 다시 계산된다(FR-055와 어긋남, R8, 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 로그와 확인(①): 애드온 v0.1.0. 기본 시간대(KST)에서 `clip-a.mp4`를 스캔하니 `taken_at` 2024-05-12 14:30:00. Kodi 시간대를 America/New_York로 바꾸고 `clip-b.mp4`를 더해 다시 스캔하니 `PERF scan.total ... added=1 updated=1`(바뀌지 않은 `clip-a`가 갱신으로 처리됨)이고 두 클립이 모두 `2024-05-12 01:30:00`이 되었다. `clip-a`의 저장된 `file_mtime`이 `…15:26:44`에서 `…01:26:44`로 달라져 있었다(파일은 그대로).
  - 원인(②): 스캔은 Kodi `Files.GetDirectory`가 돌려주는 `lastmodified` 문자열을 저장된 `file_mtime`과 그대로 비교한다(research R5). Kodi는 이 문자열을 Kodi 시간대의 현지 시각으로 만든다(POSIX 디렉토리 코드의 `FileTimeToLocalFileTime`, 시간대 설정은 프로세스 전체의 `TZ`/`tzset`). 그래서 시간대 설정을 바꾸면 모든 파일의 문자열이 달라져 갱신으로 보인다. 서머타임 전환은 영향이 없다(날짜별 규칙으로 계산).
  - 사용자 결정(2026-11-24): 수정 시각을 UTC로 비교하고 저장한다(방법 A). 방법 B(FR-055를 현실에 맞게 고쳐 쓰기)는 고르지 않았다.
  - 고치는 방법(③④): `kodi/jsonrpc.py`의 `_entry`가 Kodi의 현지 시각 문자열을 현재 시간대로 UTC `YYYY-MM-DDTHH:MM:SSZ`로 바꿔 내보낸다(모양이 다른 값은 그대로). 기존 DB는 현지 시각 문자열이 들어 있어 고친 뒤 첫 스캔에서 한 번 전부 다시 읽는다.
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3682개): `kodi/jsonrpc.py`의 `_utc_text()`가 `_entry`에서 Kodi의 현지 시각 문자열을 현재 시간대로 UTC `YYYY-MM-DDTHH:MM:SSZ`로 바꾼다(모양이 다르거나 플랫폼이 못 바꾸는 값은 그대로, `mktime` 사용). `scan.py`·`storage/pictures.py`는 문서 문자열만 고쳤다. 시험 17개를 더했고(어댑터 변환, 시간대 변경 뒤 다시 읽지 않음, 저장 값이 UTC, 옛 현지 시각 레코드는 한 번 다시 읽힘) 기존 시험 다섯 개의 문자열 기대를 UTC 형식으로 고쳤다(모두 UTC0에서 도는 시험이라 뜻은 그대로). 변경 실험 14종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다. 항목당 변환 비용은 약 6.6 µs(`_entry` 전체 9.5 µs; 다시 스캔 예산 약 50 µs의 13%)다. 알려진 점: 서머타임이 끝나는 날 반복되는 한 시간의 파일은 `mktime`이 앞선 호출에 따라 두 UTC 중 하나를 고를 수 있어 1년에 한 번 같은 파일이 한 번 다시 읽힐 수 있다(촬영 시각은 그대로). 시험 3(R8 재시험)은 통과했다(2026-11-24, 사용자).
  - 확인 결과(2026-11-24, R8 재시험, 사용자, 개발 PC Kodi 21.3·Estuary): 이상 없다. 시간대를 바꿔도 이미 처리한 `clip-a`는 그대로이고 새 `clip-b`는 바뀐 시간대로 계산됐다.
  - 문서(⑤): data-model `file_mtime` 행, research R5 결정과 addendum, R8 addendum, quickstart §4 R8 행.
- [X] T195 [US1] Tier 2 버그: multipath Source 항목에서 컨텍스트 메뉴 "PictureLib…"을 열면 "사진 Source에 속하지 않습니다"가 뜬다(R6, 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 로그(①): 애드온 v0.1.0. 측정 프로필의 Source `mp`(`multipath://%2fhome%2f…%2fmp-a%2f/%2f…%2fmp-b%2f/`, 로컬 폴더 둘)에 커서를 두고 메뉴를 열었다. kodi.log에 `CPlayerCoreFactory::GetPlayers(multipath://%2fhome%2fuser%2fpicturelib-perf%2ftier2%2fmp-a%2f/%2f…%2fmp-b%2f/)`로 이 항목의 경로가 찍혀 있고 컨텍스트 스크립트는 오류 없이 끝났다(알림만 띄움).
  - 원인(②): Kodi는 Source 항목의 경로를 Source의 경로 그대로 준다. multipath Source는 `CMultiPathDirectory::ConstructMultiPath`가 만든 `multipath://` + 경로마다 URL 인코딩한 값과 `/`다. `library/sources.py`는 multipath Source를 경로마다 나눠 루트로 삼는데(research R4) `ui/context_library.py`의 `run()`은 메뉴를 연 항목의 경로를 나누지 않고 통째로 루트와 대조해 어느 루트에도 속하지 않는다고 본다. multipath Source 안의 항목은 평범한 경로라 이미 동작한다.
  - 고치는 방법(③④): `multipath://` 항목은 부분 경로로 나눠 Source 안에 있는 부분만으로 폴더처럼 처리한다(재귀 스캔·제거, 제거는 한 번의 확인). 나누는 코드는 `sources.py`의 것을 쓴다(Source 읽기와 같은 URL 해독·한글 정규화).
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3665개): `library/sources.py`의 `_split_multipath`를 `split_multipath`로 공개하고(논리는 그대로), `ui/context_library.py`의 `run()`이 메뉴를 연 항목의 경로를 항상 나눠(multipath가 아니면 `[경로]`) 각 부분의 식별 키를 만들고 Source 안에 있는 부분만으로 메뉴를 띄우고 실행한다(`_RUN`이 경로 목록과 키 목록을 받는다: 삭제는 한 작업, 한 번의 확인). 시험 13개를 더했고 기존 시험은 바꾸지 않았다. 변경 실험 11종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다. 알려진 점: 부분이 하나도 없는 `multipath://`는 `IndexError`가 나지만 Kodi는 그런 항목을 만들지 않는다. 재확인은 quickstart §4 R6 행.
  - 문서(⑤): research R6 addendum(Tier 2), quickstart §4 R6 행, `context_library.py`의 표.
- [X] T196 [US1] Tier 2 R10 후속: 도시 표시가 구·동 이름이 아니라 큰 도시 이름이 되도록 "큰 도시로 올리기" 규칙을 구현한다(사용자 결정 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 배경: 실제 사진이 없어 실제 장소 61곳의 좌표를 넣은 합성 사진(`tier2/gps/`)으로 확인했다. Kodi의 실제 파이프라인(EXIF 읽기 → 지오코딩 → 저장)이 Kodi 밖의 계산과 같은 결과를 냈다: 국가 56/57(98.2%), 도시는 정답 이름과 정확히 같은 것이 42/57(73.7%). 빗나간 15개 가운데 열한 개가 대도시의 구·동 이름(Minato City, Manhattan, Paris 16 Passy, City of Westminster, Botafogo, Foggy Bottom 등)이라 장소 탐색 폴더가 도쿄는 구별로, 파리는 구별로 나뉜다. 사용자는 research R10의 "후속 후보 규칙"을 구현하도록 정했다.
  - 규칙(research R10): 최근접 도시를 고른 뒤, 사진에서 반경 `PROMOTE_KM`=10 km 안에 인구가 최근접 도시의 `PROMOTE_RATIO`=10배 이상인 같은 나라의 도시가 있으면 가장 인구가 많은 도시를 답한다. 값은 61곳 정답표로 반경 10·15·20 km, 배수 10·5·3 아홉 조합과 "최근접 도시 기준 반경"을 비교해 골랐다(research R10 addendum).
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3740개): `tools/build_geonames.py`가 인구(GeoNames 14열)를 다섯째 열로 쓰고, `media/geocode.py`가 한 번의 순회로 최근접 도시와 반경 안의 도시를 모아 승격을 정한다(인구 열이 없거나 숫자가 아니면 0, 옛 4열 파일도 읽는다). 데이터 파일을 새 GeoNames 덤프(2026-11-24판)로 다시 만들었다: 31,817행 452,589바이트 → 31,820행 561,423바이트(한도 2 MB). 조회 시간은 세계 임의 지점 평균 10.4 → 10.7 µs, 대도시 주변 평균 70 → 75 µs, 첫 로드 105 → 121 ms(한도 5 ms, 2 s). 시험은 합성 데이터의 경계 값(배수, 반경 안팎, 가장 큰 도시 선택, 인구 0, 열 누락, 나라 경계)과 실제 데이터 고정값(도쿄·파리·런던·리우·워싱턴 등)이다. 변경 실험 24종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다.
  - 결과(정답표 57곳, 같은 나라 조건 포함): 도시 정확 일치 42 → 50, 국가 56 그대로. 고쳐진 것: Tokyo Tower → Tokyo, Lincoln Memorial → Washington, Eiffel Tower·Louvre → Paris, Big Ben → London, Christ the Redeemer·Copacabana → Rio de Janeiro, Giza Pyramids → Giza. 남은 빗나감 일곱 개: Haeundae → Gijang(부산 중심이 13.4 km), Seongsan → Ara-dong(제주시가 39 km), Hahoe → Yecheon(안동이 19 km), Times Square → Manhattan(뉴욕시 인구가 맨해튼의 5.9배라 10배 기준 미달), 이름 꼴만 다른 Seongnam-si·Nara-shi, 국가가 틀린 이구아수 폭포(Puerto Iguazú).
  - 사용자가 받아들인 부작용: 파리 북쪽 Saint-Denis가 Paris로 나온다. 같이 확인한 것: Jersey City가 New York City로 나온다(이전에는 Hoboken). 요코하마·고베·오클랜드·뉴어크·포츠담·케임브리지는 그대로다.
  - 에이전트가 더한 "같은 나라" 조건(내가 받아들임, 한 줄): 승격은 국경을 넘지 않는다. 조건이 없으면 반경 10 km·10배에서도 31개 도시가 다른 나라로 바뀐다(싱가포르 주택가 → 말레이시아 Johor Bahru, 홍콩 Fanling → 선전, 바티칸 → 로마, 서안지구 → 예루살렘, 칼렉시코 → 멕시칼리 등). 조건이 있어도 정답표 점수는 그대로다.
  - 사용자 판정(2026-11-24): 이름 꼴만 다른 Seongnam-si·Nara-shi를 같은 도시로 세어 도시 52/57 = 91.2%로 R10 통과.
  - 확인 결과(2026-11-24, Kodi에서 `t2-gps`를 지우고 다시 스캔, 사용자 스캔 + 확인 스크립트): 61/61 등록, 좌표 읽기 어긋남 0, 국가 56/57(98.2%), 도시 정확 일치 **50/57(87.7%)**(이전 42/57), 먼 곳 4곳은 없음. Kodi 밖의 계산(50/57)과 같다. 남은 빗나감 일곱 개는 Gijang, Ara-dong, Seongnam-si, Yecheon, Nara-shi, Manhattan, 이구아수(국가).
  - 문서(⑤): research R10 결정·addendum, quickstart §4 R10 행, T065.
- [X] T197 [US3] 연쇄 삭제로 구성원을 잃고 남는 앨범이 "구성원이 줄어드는 앨범" 줄에서 빠지는 결함을 고친다(Codex 검토 #1, 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 원인: 앨범 삭제는 첫 단계의 상위 앨범만 모았고(`storage.delete_albums`가 삭제 전에 돌려준 목록), 사진 삭제는 사진 구성원이 빠진 앨범(`removed`)만 모았다. 연쇄로 지워지는 앨범이 구성원이던 상위 앨범은 구성원을 잃고도 남는데 목록에 없었다(A ⊂ B ⊂ D, D에 사진도 있음: A를 지우면 B가 함께 지워지고 D는 B를 잃지만 D가 안 나왔다). 두 경로 모두 코드를 읽고 복사본에서 재현했다.
  - 구현 완료(2026-11-24, tdd-agent, 복사본에서 검토 뒤 반영, 게이트 4종 통과): 추적하지 않고 잰다. `storage/albums.py`의 `reference_counts`가 삭제 전에 사용자 앨범마다 구성원 행과 "앨범" 조건 수를 세고, 삭제와 연쇄가 모두 끝난 뒤 `shrunk_since`가 남은 앨범 가운데 수가 줄어든 것을 이름 순으로 돌려준다. `library/albums.py`(`_delete_in_transaction`)와 `library/deletion.py`(`delete`)가 이를 쓴다. 호출자가 없어진 `affected_by_deletion`을 지웠고 `storage.delete_albums`는 값을 돌려주지 않는다(서비스 `albums.delete_albums`는 그대로 목록을 돌려준다). 연쇄 깊이와 상관없고, 지워진 앨범은 자동으로 목록에서 빠진다. 문자열·UI·`PostDeleteHook` 서명은 그대로다.
  - 시험: 앨범 삭제와 사진 삭제 경로에서 위 사례, 3단계 체인(D만 남음), 한 상위 앨범이 연쇄 자식 둘을 잃는 경우(한 번만 나열), 두 단계에서 모두 잃는 경우(한 번만), 연쇄로 지워진 상위 앨범은 나열하지 않음, 설정이 꺼진 경우(연쇄 없음), 연쇄로 조건을 잃는 스마트 앨범, 계획과 실제 삭제가 같음, 앨범 목록 확인 창의 줄. 기존 시험 하나의 기대(`affected_albums == []`)가 이 결함을 그대로 적은 것이어서 `[Mixed]`로 고쳤다.
  - 변경 실험 11종 가운데 10종을 시험이 잡았다고 보고했다. 살아남은 하나(`ref_album_id IS NOT NULL` 조건 제거)는 스키마의 CHECK 때문에 동작이 같다. 직접 다시 돌리지는 않았다.
  - 알아 둘 점: 사진 삭제 경로에서도 연쇄로 앨범 조건을 잃는 스마트 앨범이 나열된다(앨범 삭제 경로는 원래 그랬다). 삭제마다 앨범 수 집계를 두 번 한다(작다고 보았고 재지는 않았다).
  - 확인 결과(2026-11-24, Q9n ①, 사용자): A ⊂ B ⊂ D 구조에서 A를 지울 때 확인 창의 "구성원이 줄어드는 앨범" 줄에 D가 나오고 "예"이면 A, B만 지워지고 D가 남는다(이전에는 D가 빠졌다).
  - 문서: PRD §7.4.1, research R14 addendum 2026-11-24(Codex 검토), quickstart Q9n.
- [X] T198 [US3] 표준 앨범의 저장 구성원 순서가 편집 화면이 보여 준 순서와 같게 한다(Codex 검토 #2, 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 원인: `replace_members`는 "남는" 구성원의 옛 자리를 유지하고 새 구성원만 뒤에 붙였다. 관리자에서 구성원 a를 빼고 다시 넣으면 화면은 `[b, a]`인데 저장 때 a는 이미 저장된 구성원이라 아무것도 바뀌지 않아 `[a, b]`로 남았다. 구성원 순서는 슬라이드쇼와 중첩 앨범 펼침 순서를 정하므로(PRD §7.7, §7.12) 눈에 보이는 결함이다. 복사본에서 재현했다.
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과): `storage/albums.py`의 `replace_members`가 남기는 구성원을 편집 순서대로 걷는다. 이미 순서에 맞는 구성원은 그대로 두고(앞 구성원보다 큰 자리), 새 구성원은 끝에 넣고, 순서가 어긋난 구성원은 끝으로 옮긴다(`_stored_positions`, `_place`). 번호를 다시 매기지 않고 바뀐 행만 쓰며, 바뀐 것이 없으면 아무것도 쓰지 않는다. 스키마를 확인했다: `album_member`는 PK `(album_id, position)`와 구성원 열별 UNIQUE뿐이고 행을 가리키는 곳이 없으며, 트리거는 `album_id`·`member_album_id` 갱신에만 걸려 자리 옮김이 안전하다.
  - 시험: 빼고 다시 넣은 첫째·가운데 구성원(폴더·앨범 행 포함), 중복이 섞인 순서 바꾼 편집(처음 자리에 한 번), 편집 중 사라진 구성원이 중간에 있을 때, 하나 빼고 새로 추가, 바뀐 것 없는 저장이 행을 쓰지 않음, 외부 조회 `/v1/albums?id=`가 새 순서로 사진을 나열함(한글 파일 이름 포함). 기존 시험(번호를 다시 매기지 않음 `[1, 3, 4]` 등)은 그대로 통과한다.
  - 변경 실험 5종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다.
  - 에이전트가 제안한 더 단순한 대안(순서가 다르면 전부 지우고 1..n으로 다시 넣기)은 쓰지 않았다: 번호를 다시 매기게 되어 기존 시험과 문서의 "다시 매기지 않는다"와 어긋나고, 큰 앨범의 모든 행을 쓴다.
  - 확인 결과(2026-11-24, Q9n ②, 사용자): 구성원을 빼고 다시 넣어 저장한 앨범을 다시 열면 저장 때 화면에 보인 순서와 같다.
  - 문서: PRD §7.7, spec FR-028, data-model §3 `position`, contracts/album-manager-ui.md, quickstart Q9n.
- [X] T199 [US3] Tier 2 버그: Pictures 창이 이미 열려 있는 상태에서 앨범 목록(앨범 관리 화면)을 열고 앨범을 연 뒤 뒤로 가기를 누르면 목록이 다시 열리지 않는다(Codex 검토 #3를 사용자가 재현, 2026-11-24). 테스트가 먼저다(tdd-agent).
  - 재현(사용자): 사진 창을 연 채 `open_plugin.py`로 설정 화면을 열고 앨범 관리 화면에서 앨범을 OK로 열었다. Back을 누르면 앨범 목록이 아니라 사진 창의 이전 화면(Source 목록)으로 간다. 일반 경로(Home이나 애드온 화면 위)는 Q9에서 확인된 대로 목록이 다시 열린다.
  - 원인(kodi.log와 Kodi 21.3-Omega 소스): 목록은 `ActivateWindow(Pictures,<url>,return)`을 하고 Pictures·slideshow·fullscreenvideo 창이 활성인 동안을 "앨범 안"으로 보며 나오면(Back) 목록 아래 창으로 돌아왔는지 본다. 목록 아래 창이 이미 Pictures이면 Kodi는 새 창을 열지 않는다(`GUIBuiltins.cpp:97`: 창이 같아도 경로가 다르면 실행). `GUI_MSG_WINDOW_INIT`의 시작 폴더는 창이 바뀔 때만 앨범 경로로 정해지고(`GUIMediaWindow.cpp:553-566`, "we are simply adding to the window history") 같은 창이면 루트 그대로다. 그래서 Back은 `PreviousWindow`가 아니라 상위 폴더 이동(log의 `CGUIMediaWindow::GetDirectory ()`, `ParentPath = []`)이고 Pictures는 계속 활성이라 스크립트가 "앨범에서 나왔다"를 못 보고 기다렸다. 두 번째 Back으로 Home에 가서야 끝났고, 그때는 목록 아래 창(Pictures)과 달라 목록도 열지 않았다.
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3768개): `kodi/window.py`에 `PICTURES = 10002`와 `folder_path()`(`Container.FolderPath`)를 더했다. `ui/album_list.py`의 `_in_album(url, below)`는 목록 아래 창이 Pictures일 때만 Pictures가 그 URL을 보이는 동안(끝의 `/` 무시) 또는 slideshow·fullscreenvideo가 활성인 동안을 앨범 안으로 본다. 다른 창이면 이전과 똑같고 `Container.FolderPath`를 읽지 않는다. `Container.FolderPath`는 Kodi에서 `CURL(CurrentDirectory().GetPath()).GetWithoutUserDetails()`다(`GUIControlsGUIInfo.cpp:73`). 열기 시간 제한(8초)이 지나면 디버그 로그 한 줄에 기대한 URL과 Kodi가 보인 폴더 경로를 남기고 이전처럼 목록을 다시 연다. 가짜 Kodi에 `State.info_label_queries`(물어본 정보 라벨 기록)를 더했다.
  - 시험: Pictures 위에서 Back으로 Source 목록으로 돌아오면 목록이 다시 열림(재현), Home으로 가면 열지 않음(폴더 경로가 아직 앨범 URL이어도), 슬라이드쇼·비디오 전체 화면은 앨범 안으로 침, 폴더 경로가 끝내 URL이 안 되면 8초 뒤 목록을 열고 로그 한 줄, 끝의 `/` 무시, Kodi 종료 중이면 열지 않음, 다른 창 위에서는 `Container.FolderPath`를 묻지 않음(Home, Add-on browser). 기존 시험은 바뀌지 않았다.
  - 변경 실험 16종을 모두 시험이 잡았다고 보고했다(하나는 첫 회에 살아남아 시험을 하나 더했다). 직접 다시 돌리지는 않았다.
  - 알아 둘 점: ① 실제 Kodi의 `Container.FolderPath`가 넘긴 URL과 끝의 `/` 말고 다른 모양으로 오면(예: `?` 앞에 `/`) 목록은 8초 뒤에 다시 열린다. 그때 로그 한 줄이 실제 값을 보여 준다(quickstart Q9m). ② 로그 줄의 폴더 경로는 `kodi/log.py`를 거쳐 자격 증명이 가려진다. 다른 경고 로그와 같다.
  - 확인 결과(2026-11-24, Q9m, 사용자, 개발 PC Kodi 21.3·Estuary): ①~⑥ 모두 기대대로, 8초 뒤 목록이 갑자기 뜨는 일 없음. kodi.log: 사진 창의 Back 6번 모두 0.03~0.23초 안에 앨범 목록이 다시 열렸고(슬라이드쇼 창을 거친 두 경우 포함) 열기 시간 제한의 디버그 줄은 0줄이다. 알아 둘 점 ①의 위험(`Container.FolderPath`가 URL과 다른 모양)은 나타나지 않았다.
  - 문서: PRD §7.11.1, contracts/album-manager-ui.md, research R14 addendum 2026-11-24(Codex 검토), quickstart Q9m.
- [X] T200 [US3] 표준 관리자 저장이 앨범을 삭제했을 때의 알림을 "연쇄 삭제된 빈 앨범: N개"로 바꾼다(Codex 검토 #4, 2026-11-24, 문구는 사용자 결정). 테스트가 먼저다(tdd-agent).
  - 원인: `StandardManagerWindow._saved`는 삭제된 앨범이 있으면(확인 창이 이미 알렸다는 이유로) 저장 알림 전체를 건너뛰었다. 그래서 편집 중 사라져 뺀 구성원이 있어도(FR-054) 그 건수가 어디에도 나오지 않았다.
  - 결정(사용자, 2026-11-24): 처음에 Claude는 삭제가 있어도 뺀 건수가 1 이상이면 기존 "저장했습니다 ... 뺀 항목 N" 알림을 띄우는 안(구현까지 했다)을 냈다. 앨범이 방금 지워졌는데 "저장했습니다"로 시작해 어색하다고 보고 사용자가 안을 바꿨다: 앨범이 삭제된 저장은 항상 새 알림 `연쇄 삭제된 빈 앨범: {count}개`(문자열 30248, `{count}` = 그 저장이 삭제한 앨범 수) 하나만 띄운다. 이 안은 확인 창이 이미 알리는 정보(삭제된 앨범)를 세어 주고, 뺀 구성원 건수는 삭제가 있는 저장에서 알리지 않는다는 점을 알고 정한 것이다(드문 경우). 삭제가 없는 저장은 그대로다(`notify_saved`).
  - 구현 완료(2026-11-24, tdd-agent, 게이트 4종 통과, 3770개): `_saved`가 `if outcome.deleted: ui.notify(_CASCADE_DELETED, count=len(outcome.deleted))`, 아니면 `common.notify_saved(outcome.dropped)`를 한다. 저장한 앨범 자체와 함께 지워진 상위 앨범도 센다. 문자열 30248을 en_gb(`Empty albums deleted in the cascade: {count}`)와 ko_kr(`연쇄 삭제된 빈 앨범: {count}개`)에 더했다. 앞서 넣었던 `or outcome.dropped` 조건은 이 안으로 바뀌었다.
  - 시험: 앨범 하나 삭제(1), 저장한 앨범과 상위 앨범이 함께 삭제(2), 새 앨범이 비어 삭제(2), 삭제와 뺀 구성원이 함께 있을 때 새 알림만 뜸(뺀 건수 알림은 없음), 한국어 문자열이 정확히 `연쇄 삭제된 빈 앨범: {count}개`. 기존 시험 세 개의 기대가 사용자 결정에 따라 바뀌었다(삭제하는 저장 뒤에 알림이 없다는 것 둘, 옛 "뺀 항목" 알림을 기대하던 것 하나).
  - 변경 실험 6종을 모두 시험이 잡았다고 보고했다(개수를 1로 고정, `outcome.dropped`로 바꿈, 분기 삭제, 삭제가 없어도 알림, 삭제 뒤에도 "저장했습니다", 옛 `or outcome.dropped` 유지). 직접 다시 돌리지는 않았다.
  - 실기 확인: Q9k ⑤처럼 구성원은 있는데 결과 수가 0인 앨범을 만들기 어려워 자동 시험으로 갈음한다. 만들 수 있으면 quickstart Q9j의 "예" 단계에서 본다.
  - 문서: PRD §7.11.2, contracts/album-manager-ui.md, 문자열 30248, research R14 addendum 2026-11-24(Codex 검토).
- [X] T201 [US1] 스캔의 "네트워크 Source는 오래 걸릴 수 있음" 안내(T161 ①)를 Kodi 알림에서 스캔 진행 창의 첫 줄로 옮긴다(사용자 결정, 2026-11-25). 테스트가 먼저다(tdd-agent).
  - 결정: 문구(문자열 30134)와 조건은 그대로다(사용자: "조건 변경은 없어"): 대상이 URL 형태 경로의 Source에 속하고, Kodi 세션당 한 번, 스캔 작업이 실제로 시작될 때. 바뀌는 것은 보이는 곳뿐이다. 알림 토스트는 없애고, 같은 문구를 모달 진행 창(`DialogProgress`)의 첫 줄로 넣고 줄바꿈 뒤에 지금의 단계 줄과 건수 줄을 잇는다(`안내\n단계\n건수 - 폴더`). 목록 안내(T161 ②)는 그대로 Kodi 알림이다.
  - 내가 정한 해석(사용자가 고칠 수 있다): ① 안내는 그 스캔의 진행 창이 닫힐 때까지 모든 단계(폴더 확인, 처리)의 모든 갱신에 붙는다. 처음 한 번만 보이고 다음 갱신에 사라지면 읽을 틈이 없기 때문이다. ② 안내를 쓴 스캔의 다음 스캔은 세션당 한 번 규칙 때문에 안내 줄이 없다. ③ 백그라운드 창(`DialogProgressBG`, 자동 업데이트)은 제목과 건수뿐이라 줄을 넣지 않는다. 자동 업데이트가 `scan()`을 부를 때 안내를 어떻게 할지는 T131에서 정한다(T161 "알아 둘 점"과 같다).
  - Estuary의 `DialogConfirm.xml`(Kodi의 `DialogProgress`가 쓰는 창)에서 글 상자 `id=9`는 높이 165에 `autoscroll`이 켜져 있어 세 줄을 담을 것으로 본다. 확인은 quickstart "스캔 진행 창의 네트워크 안내".
  - 구현 완료(2026-11-25, tdd-agent, 게이트 4종 통과, 3775개. 개수는 3770에서 5개 늘었다): `kodi/ui.py`의 `Progress.note(message_id)`(고정 문구를 기억만 하고 갱신은 보내지 않는다), `_ModalProgress._show`가 문구가 있으면 `문구\n단계\n건수 - 폴더`를 보낸다(`redact` 적용). `_BackgroundProgress`는 그대로이고 독스트링에 줄이 없다고 적었다. `library/scan.py`는 모듈 함수 `_notify_network`와 `ui.notify` 호출을 없애고 `_Scan._note_network(folders)`가 같은 조건(`network and session.claim_notice`)에서 `self._progress.note(_NETWORK_SCAN)`을 부른다(`run`에서 같은 자리: 대상을 풀고 첫 `stage()` 앞). 문자열 30134는 문구 그대로, `#.` 주석만 고쳤다.
  - 시험: 스캔 시험은 같은 장면으로 새 경로를 본다(진행 창의 모든 갱신 첫 줄이 안내, 알림은 결과뿐, 같은 세션의 두 번째 스캔·Kodi 재시작 뒤 스캔·비밀번호 저장소 SMB·네트워크 Source 아래 폴더·로컬·`special://`·등록만 된 네트워크 Source·로컬 뒤 네트워크·로컬+네트워크 한 번·Source 밖 대상, 새로 취소한 스캔은 안내를 이미 본 뒤라 다음 스캔에 없음). 진행 창 시험 3개(모든 갱신에 문구와 한글 폴더, 단계 전에는 아무것도 안 보임, 백그라운드 창은 문구를 무시). 변경 실험 10종을 모두 시험이 잡았다고 보고했다(직접 다시 돌리지는 않았다).
  - 남은 문제(자동 업데이트를 만들 때 정한다): 백그라운드 창이 `scan()`에 넘어가면 문구는 보이지 않는데 `claim_notice`는 세션당 한 번의 권리를 써 버린다. 지금 `scan()`을 부르는 곳은 컨텍스트 메뉴(진행 창 없음 = 모달) 하나뿐이라 일어나지 않는다. T131에서 자동 업데이트가 안내를 어떻게 할지와 함께 정한다.
  - 실기: quickstart "스캔 진행 창의 네트워크 안내"를 2026-11-25 사용자가 개발 PC Kodi 21.3·Estuary에서 확인했다: 이상 없음.
  - 문서: PRD §9.2, spec FR-057(2026-11-25 고침), quickstart(새 줄), 문자열 30134의 `#.` 주석.
- [X] T098 [US3] Tier 2: quickstart Q9–Q12와 §4의 R14(관리 화면 키) 항목을 Estuary에서 리모컨만으로 확인하고
  `specs/001-picturelib/research.md`에 기록한다.
  - 확인 결과(2026-11-24, Q9k, 사용자): ①~④ 이상 없음, ⑤는 시험할 앨범이 없어 통과로 처리, ⑥은 기본 이름이 들어가 고칠 것 없음(T188의 확인 줄). 이어서 요청한 T189(앨범 삭제에도 적용)·T190(기본값 켜짐)의 확인(quickstart Q9l)은 통과했다(아래 완료 줄).
  - 확인 결과(2026-11-24, Q9j, 사용자): 이상 없이 작동한다(T186의 확인 줄).
  - 확인 결과(2026-11-23, Q9a~Q9e·Q12·앨범 목록·앨범 열기·빈 앨범 안내·진행 창·탭과 뒤로 가기, 사용자, 개발 PC Kodi 21.3·Estuary): 모두 이상 없다. ① Q9a~Q9e(T174~T178), Q12(편집 중 구성원 사진 제거 뒤 저장). ② 앨범 목록: 시스템 앨범 편집·삭제 알림, 여러 개 삭제 때 영향 앨범 확인, 긴 이름과 CJK 이름(측정 프로필에 Noto Sans CJK KR을 `media/Fonts/`에 두고 글꼴 세트를 `Arial`로 바꿔 확인; 저장소에는 글꼴을 넣지 않았다). ③ 앨범 열기(OK로 사진 창으로 이동), 빈 앨범 안내 두 가지(수가 0인 앨범을 열 때 T095, Source에 접근할 수 없을 때 T166), 진행 창의 "files" 단위(Q1, T165), 폴더·앨범 탭과 뒤로 가기. 같은 확인에서 사용자가 버그 하나를 찾아 T186으로 올렸다(빈 앨범 자동 삭제가 관리자 저장에는 적용되지 않음). 이로써 T098의 남은 확인은 T186의 Tier 2(quickstart Q9j)뿐이다.
  - 확인 결과(2026-11-23, Q9f·Q9g·Q9h·Q9i, 사용자): 모두 이상 없다(T180~T185의 확인 줄). Q9f의 kodi.log `Control 51 in window 13001 has been asked to focus, but it can't`는 창을 열 때마다 한 줄씩이라는 것을 로그로 확인했다(T180 줄).
  - 완료(2026-11-24, Phase 6 끝). 결과를 나누어 적는다. ① 실제 Kodi에서 통과(사용자): Q9a~Q9l, Q10, Q11(CJK 21자 거부는 2026-11-23), Q12, 앨범 목록, 앨범 열기, 빈 앨범 안내 두 가지, 진행 창의 "files" 단위, 폴더·앨범 탭과 뒤로 가기, 선택 토글(R14). ② 사용자 판단으로 통과 처리: Q9k ⑤(구성원은 있는데 결과 수가 0인 앨범이 없어 시험하지 못했다; 그 경우는 자동 시험이 본다). ③ 절차상 해당 없음: Q9k ⑥(가상 키보드가 빈 이름을 기본 이름으로 바꿔 거부 경로에 닿지 않는다). ④ T168이 T098에서 보기로 했던 둘도 같은 날 통과했다(사용자): quickstart "설정 화면 구조"와 "스캔 제외 glob"의 Path·Recent·Random(결과는 T168 줄과 quickstart 행). 그래서 T098에 남은 실기 확인은 없다. 확인 중 사용자가 요청한 수정은 T174~T190으로 올려 구현했다. 뒤의 Codex 검토(2026-11-24)에서 나온 결함 네 가지는 T197~T200으로 고쳤다. Phase 3 Tier 2 T065와 Phase 4 T079는 같은 날 닫혔다.
  - 확인 결과(2026-11-23, Q9 남은 확인·Q10·Q11, 사용자, 개발 PC Kodi 21.3·Estuary): 통과. ① Q9: 선택 토글(리모컨 0, Space, 컨텍스트 메뉴)이 모두 이상 없다. 수정 후(T170) 개수 단위, 행·버튼 높이, 앨범 제목, 교체한 테스트 사진의 미리보기가 이상 없다. 사진 정보에서 EXIF가 제한적으로만 보이는 것은 알려진 한계다(research R20 addendum: 항목에 해상도와 촬영 시각만 넣는다). 사용자 앨범이 많아져도 앨범 목록에 스크롤 막대는 보이지 않았다(skin XML에 스크롤 막대 컨트롤이 없었다). 사용자가 추가해 달라고 해서 T183으로 올렸다(표준 관리자의 두 목록은 T184). ② Q10(순환 거부): 예상대로 동작한다. ③ Q11(이름 규칙): 앞뒤 공백과 대소문자만 다른 이름의 중복이 모두 이상 없다. 한국어 팩이 설치되어 있지 않아 CJK 시험은 하지 못했고, 영어로 40자를 넘기면 알림이 뜬 것으로 보아 한국어도 같다고 보고 이대로 진행하기로 사용자가 정했다. 영어 40자 초과: 입력란은 글자 수를 제한하지 않아 40자를 넘는 글자도 그대로 보이고, OK를 누르면 길이 알림이 뜨며 저장되지 않고 표준 관리자 창이 닫히지 않는다. 사용자가 이 동작으로 좋다고 했다(quickstart Q11과 contracts/album-manager-ui.md §3 이름 행을 현 상태에 맞게 고쳤다). 추가 수정 두 가지(컨텍스트 메뉴 문구, 포스터 선택 대화상자의 썸네일 미리보기)와 스크롤 막대는 T181·T182·T183으로 올렸다.
  - 확인 결과(2026-11-19, 표준 앨범 "Trip" 만들기, Q9, 사용자): 통과. 폴더 수는 하위 폴더를 포함한다. 같은 항목을 →로 다시 넣으면 "이미 있음" 건수 알림이 뜨고 중복이 생기지 않는다. 구성원을 Delete 단추나 컨텍스트 메뉴 "Remove"로 뺄 수 있다. 저장 뒤 목록에서 Trip이 포스터와 결과 수 83(폴더 80 + 사진 3)으로 보인다. 포스터로 지정한 사진의 구성원을 빼면 포스터가 즉시 Auto로 바뀐다(통과). 수정 요청 여섯 가지는 T174로 올렸다. 사용자 앨범이 생겼으니 앨범 목록의 스크롤 막대(항목이 많을 때) 확인은 남아 있다.
  - 확인 결과(2026-11-18, 앨범 목록, Q9 일부): 창 경계가 뚜렷하다. 시스템 앨범 5개가 흰 아이콘과 함께 잘 보이고 파란 초점 막대 위에서도 잘 보인다. 이름·개수·아이콘이 겹치지 않고 텍스트가 잘리지 않는다. 스크롤하면 포커스를 따라 움직인다. 시스템 앨범 5개만 있어서 스크롤 막대는 표시되지 않았다.
    남은 확인: 사용자 앨범을 만든 뒤 항목이 많아졌을 때 스크롤 막대가 보이는지. 수정 후(T170) 개수 단위, 행·버튼 높이, 앨범 제목, 교체한 테스트 사진의 미리보기와 EXIF 정보.
  - 확인 항목(2026-11-15 정리, 사용자가 개발 PC의 Kodi 21.3·Estuary에서 리모컨 조작만으로 확인): Q9(표준 앨범 만들기, 선택 토글 리모컨 0·Space·컨텍스트 메뉴 "선택/해제"), Q10(순환 거부와 원인 앨범 이름), Q11(`  Trip` → `Trip`, `trip` 중복 거부, CJK 21자 거부),
    Q12(편집 중 구성원 사진 제거 뒤 저장: 빼고 저장하고 건수 알림), 앨범 목록(유형 아이콘·이름·수, 포스터 열 없음, 시스템 앨범 편집·삭제 알림, 여러 개 삭제의 영향 앨범 확인, 긴 이름·CJK 이름), 앨범 열기(OK, 사진 창으로 이동),
    빈 앨범 안내 두 가지(목록에서 수 0인 앨범을 열 때 T095, Source가 접근 불가라 열린 목록이 빌 때 T166), 진행 창의 "files" 단위(Q1, T165), 관리자의 포스터 변경·자동(첫 사진), 폴더·앨범 탭과 뒤로 가기, 스크롤과 포커스 이동. 표준 관리자 창이 `WindowXMLDialog` 하위 클래스에 키워드 인자를 받는 방식도 여기서 처음 실행된다.

**Checkpoint**: US1–US3이 각각 동작한다.

---

## Phase 7: 성능 PoC 2단계 게이트 (릴리스 차단, research R19, PRD §9.3)

**Purpose**: US3의 표준 앨범 코드로 중첩 표준 앨범 지표를 실측해 PRD §9.3의 2단계 목표를 확정한다(specs-review H-01).

**⚠️ GATE**: 목표가 확정되기 전에는 Phase 8(US4) 이후를 시작하지 않는다.

- [X] T099 2단계 측정 조건을 `specs/001-picturelib/research.md` R19에 기록한다.
  - 1단계와 같은 기기, Kodi 21.3, 사진 세트
  - 중첩 깊이(예: 1, 3, 5)와 깊이별 앨범 수
  - 앨범당 구성원 수와 종류 비율(사진·폴더·앨범), 폴더 구성원이 펼치는 사진 수
  - 결과 수, 반복 횟수
  - 기록함(2026-11-25): research R19 addendum "2단계 측정 조건". **SMB는 2단계에서 제외한다(사용자 결정 2026-11-25)**: 표준 앨범 집계는 DB만 읽어 Source 종류와 무관하고, SMB 몫인 유효성 검사는 1단계에서 정했고, 지금은 SMB 서버도 없다. 나머지 값(깊이 1·3·5, 깊이마다 사용자 앨범 101개, 구성원 24개와 8개, 큰 앨범, 반복 콜드 3 + 웜 10, 새 프로필 `stage2`)은 처음에 제안으로 적었고, **2026-11-25 사용자가 모두 그대로 확정했다**(변경 없음).
- [X] T100 [P] 개발 도구 `tools/perf/make_albums.py`를 만든다. 패키징에서 제외한다.
  - 기기에서 가져온 `MyPictures.db` 사본에 `library/albums.py`의 저장 서비스로 T099 조건의 중첩 표준 앨범을 만든다.
  - DB 사본은 Kodi를 종료한 상태에서 복사하고 되돌린다는 절차를 도구 도움말에 적는다.
  - 테스트는 `tests/unit/test_perf_tools.py`에 먼저 쓴다(헌법 원칙 IV). 작은 조건으로 만든 앨범의 깊이, 구성원 수,
    순환 없음을 확인한다.
  - 구현 완료(2026-11-25, tdd-agent, 게이트 4종 통과, 3824개. 개수는 3775에서 49개 늘었다): `tools/perf/make_albums.py`와 `tests/unit/test_perf_albums.py`(49개; `test_perf_tools.py`는 이미 1,268줄이라 새 파일로 나눴다). 명령: `make_albums.py BASE_DB OUT_DIR --source-root KEY [--depths 1,3,5 | --levels a,b,c] [--bottom-pictures N --bottom-leaf-folders N --bottom-mid-folders N --upper-albums N --upper-pictures N] [--seed N] [--force]`. `BASE_DB`는 복사만 하고(열지 않는다) `-wal`이 비어 있지 않으면 거부한다. 깊이마다 `OUT_DIR/MyPictures-d<D>.db`를 `.part`로 만들어 끝에 이름을 바꾼다. 마커 `.picturelib-perf-albums.json`이 있는 자기 출력만 `--force`로 지운다. `library/albums.py::save_standard`를 `tests/fakes`(가짜 프로필은 `OUT_DIR` 아래에 만들어 끝에 지운다) 위에서 돌린다. 끝에 깊이별 요약(앨범 수, 구성원 종류별 수, 가장 긴 앨범 사슬, 위 앨범과 큰 앨범의 결과 수)과 `measure.py lookup`에 줄 URL 다섯 개(목록, 위 앨범·큰 앨범의 `limit=20`과 전체)를 찍는다.
  - 규칙 하나를 정했다(보고서에 적힘): 아래 단계 앨범이 `--upper-albums`보다 적으면 위 앨범은 아래 앨범 전부를 한 번씩 갖는다(앨범이 같은 앨범을 두 번 갖지 않는다). 합성 사진 10,000장 라이브러리(가짜 Kodi, 사용자 사진 아님)에서 만드는 데 깊이 1은 7.9초, 3은 15.0초, 5는 39.8초 걸렸다. 위 앨범의 결과 수는 깊이 1이 579, 3이 4,363, 5가 9,488이고 큰 앨범은 10,000이었다(실측에서는 사진 배치가 달라 값이 다를 수 있다).
  - 변경 실험 31종 가운데 30종을 시험이 잡았다. 하나(`min()`을 뺌)는 `replace_members`가 같은 구성원을 한 번만 저장해 DB가 같아서 동등한 변경이다.
- [X] T101 개발 PC의 Kodi 21.3에서 2단계 지표를 측정해 결과와 확정 목표를 기록한다(2026-11-13 기준 환경 변경, T084와 같다).
  - 끝남(2026-11-25, 재측정은 T204): 수정 전 기준값을 깊이마다 1회차(콜드 1 + 웜 10)만 쟀다. 앨범 목록이 깊이 1·3·5에서 7.3·14.4·38.8초(웜 중앙값, 클라이언트 왕복)라 초안 목표 2초를 크게 넘었다. 값, 환경, 원인, 설계 수정안은 research R19 addendum "2단계 기준 측정, 수정 전". 수정(T202, T203) 뒤 T204가 3회전을 다시 재서 이 작업을 끝낸다. 단일 앨범 `?id=`(첫 응답 0.24~1.2초, 전체 완료 0.3~2.3초)는 문제가 없었다.
  - `tools/perf/measure.py`(T083)로 `/v1/albums` 목록과 중첩 표준 앨범의 `/v1/albums?id=`에 대해 첫 응답과 전체 완료를
    깊이별로 잰다.
  - `specs/001-picturelib/research.md` R19 addendum, `docs/prd.md` §9.3 표의 2단계 지표 칸,
    `specs/001-picturelib/spec.md` SC-002
- [X] T102 목표를 충족하지 못한 지표가 있으면 원인과 설계 수정안을 `specs/001-picturelib/research.md`에 적는다. 수정 작업은
  이 파일의 이 단계 끝에 새 작업 ID로 추가하고 끝낸 뒤 다시 측정한다. 모두 충족하면 "2단계 게이트 통과"와 날짜를 적는다.
  - **2단계 게이트 통과(2026-11-25)**: 원인과 설계 수정안을 research R19 addendum "2단계 기준 측정, 수정 전"에 적었고, 수정(T202, T203)과 재측정(T204) 뒤 세 지표가 확정한 목표 안이다(R19 addendum "2단계 목표 확정과 게이트 통과"). US4 이후를 시작할 수 있다.
- [X] T202 [P] `domain/paths.py::path_sort_key`(순수 함수)를 캐시해 같은 경로의 자연 정렬 키를 한 번만 계산한다(T102 수정 1, research R19 addendum "2단계 기준 측정"). 메모리는 묶는다(`lru_cache` 크기 제한, 서비스 프로세스가 오래 산다). 결과는 지금과 바이트까지 같아야 한다. 테스트가 먼저다(tdd-agent): 같은 경로의 키를 두 번 만들 때 `_segment_key`는 한 번, 폴더 구성원을 공유하는 두 앨범을 펼쳐도 사진마다 한 번. 가짜 Kodi 위의 모델 목록 시간이 깊이 1·3·5에서 6.5·14.1·38.9초에서 1.2·2.1·5.2초로 줄 것으로 본다.
- [X] T203 앨범 목록(`lookup/v1.py::_album_list`)이 표준 앨범마다 펼침을 한 번만 한다(T102 수정 2). 지금은 개수 세기(`album_list`)와 포스터 찾기(`resolve_album`)가 같은 앨범을 두 번 펼친다. 같은 펼침의 ID를 개수와 포스터가 함께 쓰되(한 번에 한 앨범의 목록만 살려 둔다), 항목, 개수, 포스터, 순서는 그대로다. 전역 메모 없음. 테스트가 먼저다(tdd-agent): 표준 앨범 N개의 목록 요청에서 `expand_standard`가 정확히 N번, 포스터 규칙(지정 포스터, 첫 접근 가능한 이미지, 앞 사진이 접근 불가, 이미지가 하나도 없음), 시스템 앨범과 앨범 관리자 목록은 그대로.
  - T202·T203 구현 완료(2026-11-25, tdd-agent, 게이트 4종 통과, 3843개. 개수는 3824에서 19개 늘었다). **T202**: `path_sort_key`는 그대로 두고 비공개 `_cached_path_sort_key`(`functools.lru_cache`)를 그 뒤에 두었다(typeshed의 `_lru_cache_wrapper.__call__`이 인자를 `Hashable`로 받아 직접 장식하면 `mypy`가 잘못된 인자를 막지 못한다). 캐시 대상은 `_segment_key`가 아니라 전체 키다(진행 중 모델 시간: 키 전체 1.12·1.97·4.79초, 세그먼트만 1.37·2.81·7.74초). **캐시 크기는 agent가 131072로 했고 내가 32768로 줄였다**: 항목당 약 470바이트라 가득 차면 서비스 프로세스(대량 스캔도 이 함수를 부른다)가 최대 45~60 MB를 쥔다. 32768은 지원 규모 10,000개의 3배이고 최대 약 15 MB이며, 그보다 큰 라이브러리는 목록이 이전 속도로 돌아갈 뿐 틀리지 않는다. **T203**: `library/albums.py::album_entries`가 앨범을 목록 순서대로 내며 표준 앨범은 개수를 센 같은 펼침의 ID도 함께 준다(한 번에 한 앨범의 목록만 살아 있다). `lookup/v1.py::_album_list`가 그 ID에서 포스터를 고른다. `album_list`는 `album_entries`에서 ID를 버린 것이다. 표준 개수·해석기가 기본 함수일 때만 지름길을 탄다(`_counted_by_expansion`, 새 `readmodels.registered_count`). 기존 시험의 고정물이 표준 개수와 해석기를 바꿔 끼우는데 그 시험을 바꾸지 말라는 지시여서 정한 안이고, 운영에서는 항상 지름길이다. 스마트 앨범이 나중에 자기 개수를 등록해도 영향이 없다. 가짜 Kodi 위의 목록 일(개수 + 포스터 펼침, 유효성 검사 제외): 수정 전 5.52·12.25·35.10초(깊이 1·3·5), T202 뒤 1.14·1.99·4.91초, T203까지 0.77·1.20·2.66초이고 목록 하나에 `expand_standard` 호출은 202번에서 101번으로 줄었다. 변경 실험 15종을 모두 시험이 잡았다고 보고했다. Kodi 실측은 T204.
- [X] T204 T202와 T203이 끝난 뒤 2단계를 다시 잰다: 깊이 1·3·5 각각 콜드 3회 + 웜 10회(research R19 addendum "2단계 측정 조건"의 확정 조건, 라운드 스크립트 `~/picturelib-perf/stage2/round.sh <깊이> <회차>`). 결과를 R19 addendum, PRD §9.3 표의 2단계 칸, spec SC-002에 적는다. 앨범 목록이 아직 목표를 넘으면 자손 펼침 재사용(자손 앨범의 펼침 결과를 부모가 이어 붙임)을 새 작업으로 올린다. 목표 값은 사용자가 정한다. 모두 충족하면 "2단계 게이트 통과"와 날짜를 적는다(T102).
  - **끝남(2026-11-25)**: 3회전(깊이마다 콜드 3 + 웜 10) 값은 research R19 addendum "2단계 측정 결과, 수정 뒤". 앨범 목록 웜 중앙값이 깊이 1·3·5에서 2.07·2.53·4.04초(수정 전 7.27·14.41·38.76초)이고 콜드 최댓값은 2.70·3.13·4.63초다. 첫 응답 최댓값 0.73초, 전체 완료 최댓값 1.89초. **목표는 사용자가 1단계와 같은 방법으로 확정했다(로컬만)**: 앨범 첫 목록(중첩 표준 앨범 101개) 10초, 집계 첫 응답 2초, 전체 완료 5초 이내. 기록: PRD §9.3 표와 단락, spec SC-002, plan.md, research R19 addendum "2단계 목표 확정과 게이트 통과". SMB는 재지 않았다(사용자 결정).
  - 남긴 것: 요청 안에서 폴더의 사진 목록과 자손 펼침을 재사용하는 수정(T205 후보)은 하지 않았다. 사용자가 규칙 값(10초)을 골라 필요가 없어졌다. 앨범 수나 깊이가 크게 늘면 다시 검토한다(research R19 addendum). 그 뒤 2026-11-27에 사용자가 후보 가운데 폴더의 사진 목록 재사용만 하라고 해서 T205로 했다(아래). 자손 펼침 재사용은 아직 하지 않았다.
  - SMB에서 앨범 목록이 앨범 수에 비례해 느려질 수 있다는 추정은 PRD §9.3과 R19에 한계로 적었다.
- [X] T205 앨범 목록 요청 안에서 같은 폴더 구성원의 사진을 한 번만 읽고 정렬한다(T204가 남긴 T205 후보의 1번, 사용자 요청 2026-11-27, research R19 addendum "폴더 사진 목록 재사용"). 후보의 2번(자손 앨범의 펼침 결과를 부모가 이어 붙임)은 하지 않는다. 항목, 개수, 순서, 포스터는 그대로다. 메모는 요청 하나 안에서만 쓴다(전역·연결 키 캐시 없음: 서비스 프로세스가 오래 살고 스캔이 폴더 내용을 바꾼다). 테스트가 먼저다(tdd-agent): 같은 폴더를 담은 앨범 여럿의 목록 요청에서 폴더 읽기가 서로 다른 폴더 수만큼, 다음 요청은 바뀐 폴더 내용을 보여 줌, 메모를 안 주면 지금처럼 매번 읽음, 겹치는 폴더·다이아몬드·폴더 안에 든 사진 구성원에서도 결과가 같음.
  - 끝남(2026-11-27, tdd-agent, 게이트 4종 통과, 4210개. 개수는 4195에서 15개 늘었다). `domain/albums.py`: 공개 별칭 `FolderCache`(폴더 경로 → 앨범 순서의 사진 튜플)와 `expand`의 선택 인자 `folder_cache`. 캐시가 있으면 폴더 구성원의 사진을 한 번 읽어 자연 경로 순서(같으면 레코드 ID)로 정렬해 튜플로 담고 그다음부터는 그것을 쓴다. 안 주면(기본) 아무것도 기억하지 않아 다른 호출(`resolve_album`, 저장, 계획, 슬라이드쇼, 도구)은 비용까지 그대로다. `storage/albums.py::expand_standard`가 마지막 인자 `folder_cache=None`을 넘기고(`_folder_pictures`와 SQL은 그대로), `library/albums.py::album_entries`가 호출마다 새 `{}` 하나를 만들어 그 호출의 모든 `expand_standard`에 준다(`album_list`와 룩업의 앨범 목록이 쓴다). 정렬한 결과까지 메모한 것은 내가 정했다: 읽기만 메모하면 깊이 5에서 수정 전의 약 36%, 정렬까지 메모하면 약 25%였다(프로토타입).
  - 시험 15개(단위 12, 통합 3): 공유 캐시로 두 번 펼쳐도 폴더 읽기는 한 번씩, 캐시 없이는 매번 읽음, 캐시에서 나온 폴더도 앨범 순서, 겹치는 폴더·다이아몬드·폴더 안의 사진에서 캐시 없음·빈 캐시·찬 캐시의 결과가 같음(9개), 목록 호출이 서로 다른 폴더 3개를 한 번씩만 읽음(`_folder_pictures`를 세어서), 호출 사이에 폴더에 사진이 생기거나 지워지면 다음 호출에 보임, 호출이 앨범마다 따로 펼친 것과 같음. 기존 시험 두 곳(`tests/contract/test_external_lookup_v1.py`의 `expansions`, `tests/integration/test_ui_album_list.py`의 spy)은 새 인자를 받도록 서명만 바꿨고 단언은 그대로다.
  - 변경 실험 6종(메모를 앨범마다 만듦, 모듈 전역 메모, 연결을 키로 한 메모, 폴더 경로 대신 상수 키, 정렬 안 한 목록 저장, `expand`가 메모를 무시)을 모두 시험이 잡았다. 튜플 대신 리스트를 담는 변경은 값이 `expand` 밖으로 나가지 않아 시험이 가를 수 없다(같은 동작).
  - 측정(가짜 Kodi 위, 합성 DB 복사본, `album_entries` 한 번, 중앙값 5회, 내가 다시 쟀다): 깊이 1·3·5에서 0.44·0.86·2.32초 → 0.28·0.34·0.58초, 폴더 읽기 401·961·2,869 → 137·117·98(서로 다른 폴더 수와 같다). 세 깊이 모두 모든 앨범의 공개 ID·개수·ID 순서와 `album_list`의 sha256이 수정 전 코드와 같다. Kodi 실측은 아래에 적었다.
  - Kodi 실측(2026-11-27, 사용자 요청, T205가 든 코드, 깊이 5·3·1 × 3회전 = 9회전, 결과는 `~/picturelib-perf/results-stage2/t205/`): 앨범 목록(110개)의 콜드 중앙값이 깊이 1·3·5에서 2,723·3,176·4,686 ms(T217) → 2,570·2,619·2,882 ms(−5.6%·−17.5%·−38.5%), 웜은 2,117·2,558·4,084 ms → 1,918·2,005·2,306 ms(−9.4%·−21.6%·−43.5%)다. 깊이 5를 T223(콜드 4,718 ms)과 견주면 −38.9%다. T205가 건드리지 않는 네 행은 T217 대비 −2.8~+0.9%만 움직였고(잡음), 앨범 목록 행의 세 회전은 수정 전 세 회전과 겹치지 않는다. 앨범 목록 목표 10초에 최악 2.89초로 통과하고 다른 행도 그대로 통과한다(첫 응답 최악 0.74초/목표 2초, 전체 완료 최악 1.91초/목표 5초). 측정 전 추정(깊이 5 콜드 3.0초, 웜 2.4초)보다 조금 낫다. 9회전 모두 Kodi 정상 종료, 애드온 warning·error 없음. Kodi 값에서 가짜 Kodi 위 `album_entries` 시간을 뺀 나머지는 깊이와 무관하게 약 2.3초다(프로파일하지 않았다). 표는 research R19 addendum "폴더 사진 목록 재사용"에 있다.

**Checkpoint**: 성능 목표가 모두 확정됐다. US4 이후를 시작할 수 있다.

---

## Phase 8: User Story 4 - 폴더·앨범 재귀 슬라이드쇼 (Priority: P2)

**Goal**: 폴더와 앨범의 컨텍스트 메뉴에서 PictureLib 순서의 재생 목록을 만들어 Kodi 슬라이드쇼로 연다. 셔플 설정은
Kodi를 따른다(PRD §7.12, research R11, R13).

**Independent Test**: 폴더와 앨범에서 슬라이드쇼를 시작했을 때 다음을 확인한다.
- 실행한 builtin이 `SlideShow(<내부 경로>)`이고 `notrandom`이 없음
- 내부 목록의 라벨 번호 순서가 기대 순서와 같음
- 비디오 제외 건수

### Tests for User Story 4 ⚠️

- [X] T103 [P] [US4] `tests/integration/test_slideshow.py`를 작성한다(AC 21, 22, FR-040, FR-041).
  - 폴더: 경로 아래 등록 사진을 경로 자연 정렬로
  - 앨범: 시스템·표준 앨범의 최종 목록 순서. 중복은 한 번만(같은 파일의 여러 레코드 포함).
  - 최종 단계 유효성 검사 적용
  - 토큰 파일: `addon_data/slideshow/<토큰>.json`에 사진 ID만 있고 경로·자격 증명 없음
  - 하루 지난 토큰 파일은 다음 시작 때 삭제
  - 실행한 builtin이 정확히 `SlideShow(plugin://script.picturelib/internal/slideshow?token=...)`이고 `notrandom`·
    `random`이 없음
  - "슬라이드쇼에서 비디오 제외"
    - 켜짐이면 비디오 제외와 건수 알림
    - 꺼짐이면 포함
  - 결과가 비면 builtin을 실행하지 않고 알림
- [X] T104 [P] [US4] `tests/integration/test_internal_slideshow.py`를 작성한다(research R13).
  - `/internal/slideshow?token=`의 라벨 `"{순번:0{w}d} {파일명}"`. `w = max(4, 자릿수)`이며 9999개 초과 시 5자리.
  - 항목 경로는 실행 시 접근 경로(인라인 자격 증명 루트면 자격 증명 포함 허용)
  - 없는 토큰은 `succeeded=False`
  - 외부 계약 경로(`/v1/`) 목록에는 나타나지 않음
- [X] T105 [P] [US4] `tests/integration/test_menu_visibility.py`를 작성한다(FR-048, research R11).
  - 서비스 시작 시와 `onSettingsChanged` 때 `PictureLib.Menu.FolderSlideshow`와 `PictureLib.Menu.AlbumSlideshow`에
    `true`/`false` 복사
  - `addon.xml`의 `visible` 식이 두 속성과 대상 조건을 포함하는지 XML 파싱으로 확인
  - (2026-11-26, T206: 속성은 `PictureLib.Menu.Slideshow` 하나로 합쳐졌다. 위 두 속성 이름은 그 전의 것이다.)

### Implementation for User Story 4

- [X] T106 [US4] T103을 통과시키는 `resources/lib/picturelib/slideshow/playlist.py`를 구현한다.
  - `build_folder(folder_key)`, `build_album(public_id)` → 순서 있는 ID와 비디오 제외 건수
  - `write_token(ids)`, `read_token`, `purge_old_tokens(now)`
- [X] T107 [US4] T104를 통과시키는 `resources/lib/picturelib/lookup/internal.py`를 구현하고 `lookup/router.py`의
  `/internal/` 분기에 연결한다. 번호 라벨과 접근 경로 항목을 만든다.
- [X] T108 [US4] `resources/lib/picturelib/slideshow/launch.py`와 `entry.run_context_slideshow`를 구현한다.
  - 대상 판별:
    - 폴더면 `ListItem.FolderPath`
    - 앨범이면 PictureLib 앨범 항목의 `picturelib.public_id` 속성
  - 목록 생성 → 알림 → `SlideShow(<경로>)`
- [X] T109 [US4] T105를 통과시키는 메뉴 표시를 구현한다.
  - `entry.run_service`의 `Monitor.onSettingsChanged`에서 속성을 갱신한다.
  - `addon.xml`에 `kodi.context.item` "재귀 슬라이드쇼" 메뉴 2개를 추가한다.
    - 폴더: `ListItem.IsFolder` + Picture 창 + 속성 `true`
    - 앨범: `String.IsEqual(ListItem.Property(picturelib.kind),album)` + 속성 `true`
- [X] T110 [US4] US4 문자열(30400번대)을 `strings.po` 두 언어에 추가한다(메뉴 라벨, 비디오 제외 건수, 빈 결과).
  - 번호 정정(2026-11-25): 30400~30410은 라이브러리 정리(T124 이후)가 이미 쓰고 있어 US4는 **30420번대**를 쓴다: 30420 메뉴 라벨 "Recursive slideshow"/"재귀 슬라이드쇼", 30421 "{count} video clips left out of the slideshow"/"슬라이드쇼에서 제외한 비디오 클립: {count}개", 30422 "There is nothing to play in the slideshow."/"슬라이드쇼로 재생할 사진이 없습니다.". 구현은 T106~T109와 함께 한다(30420은 T109, 30421·30422는 T108).
  - **T103~T110 구현 완료(2026-11-25, tdd-agent 둘이 서로 다른 파일을 병렬로 맡았다, 게이트 4종 통과, 3937개. 개수는 3843에서 94개 늘었다: 메뉴 23, 핵심 71)**. 주의: 시험은 가짜 Kodi 위에서만 했고 실제 Kodi 확인(T111)은 아직이다.
  - **재생 목록(T106, `slideshow/playlist.py`)**: `build_folder(conn, roots, folder_keys, exclude_videos)`는 폴더 키마다 `browse.pictures_in(direct_only=False)`(대표 레코드, 저장된 `path_sort` 순서 = `path_sort_key`)를 이어 붙인다. `build_album`은 `albums.resolve_album`. 둘 다 처음 나온 ID만 남기고, 행을 읽어 최종 단계 유효성 검사(`validity.filter_accessible`)를 하고, 그 뒤에 비디오를 뺀다(그래서 제외 건수는 접근할 수 있는 비디오만 센다). 토큰은 `uuid4().hex`이고 파일은 `special://profile/addon_data/script.picturelib/slideshow/<토큰>.json`에 `{"ids": [...]}`만 쓴다(경로·자격 증명 없음). `read_token`은 `[0-9a-f]{32}`만 받고(경로 이탈 방지) 파일이 없거나 깨졌거나 ID가 정수가 아니면 `None`. `purge_old_tokens(now)`는 수정 시각이 하루(86,400초) 이상 지난 `*.json`을 지운다(경계: 정확히 하루는 지우고 86,399초는 둔다. 못 지우면 디버그 로그만).
  - **내부 목록(T107, `lookup/internal.py`)**: `/internal/slideshow?token=`이 토큰의 ID 순서대로 파일 항목을 낸다. 라벨 `"{순번:0{w}d} {NFC 파일명}"`, `w = max(4, 실제 나열한 항목 수의 자릿수)`(9,999개는 4자리, 10,000개는 5자리), 항목 경로는 실행 시 접근 경로(인라인 자격 증명은 허용). 항목에는 라벨과 경로뿐이다(썸네일도 `picturelib.*` 속성도 없다: 자격 증명이 든 경로가 Kodi의 텍스처 캐시 DB에 남지 않게 하려는 것). 사진과 비디오는 확장자로 Kodi가 가른다. 없거나 잘못된 토큰, 모르는 `/internal/` 경로는 목록 실패(`succeeded=False`). 그 사이 지워진 ID는 건너뛰고 번호는 실제로 나열한 항목을 따른다. `/v1/` 목록은 이 경로를 가리키지 않고 `lookup.request` 로그에 토큰이 안 남는다(`_LOGGED_PARAMS` 그대로).
  - **실행(T108, `slideshow/launch.py`, `entry.run_context_slideshow`)**: 라이브러리를 먼저 열고(못 열면 그 안내), 오래된 토큰을 지우고, 대상을 판별한다. 앨범 항목(`picturelib.kind=album`)은 `picturelib.public_id`로, 그 밖에는 폴더 경로로(`multipath://`는 `split_multipath`로 나눠 각 부분을 경로순으로 이어 붙이고 같은 파일은 한 번, Source에 없는 부분은 뺀다. 하나도 안 남으면 "사진 Source에 속하지 않습니다"). 비디오를 뺐으면 30421 알림, 빈 결과면 30422 알림만 하고 아무것도 열지 않는다. 열 때는 정확히 `SlideShow(plugin://script.picturelib/internal/slideshow?token=<토큰>)`이다(옵션 없음: 셔플은 Kodi 설정을 따른다). 알림은 builtin 앞이다. 라이브러리 DB에는 쓰지 않는다.
  - **메뉴(T105, T109)**: 서비스가 시작할 때와 `onSettingsChanged`마다 `PictureLib.Menu.FolderSlideshow`·`PictureLib.Menu.AlbumSlideshow`를 `true`/`false`로 홈 창에 복사한다(`entry._publish_menu_settings`, `kodi/monitor._SettingsMonitor`, 속성 이름 상수는 `kodi/session.py`). 설정을 못 읽으면(`TypeError`) 경고 로그를 남기고 그 속성은 이전 값(시작 때는 빈 값 = 메뉴 숨김)으로 두며 서비스는 계속 돈다. `addon.xml`에 항목 둘(라벨 30420): 폴더 항목 = 폴더 속성 `true` + 폴더 + `..` 아님 + `picturelib.kind` 비어 있음(PictureLib 자체 항목에는 안 보임), 앨범 항목 = 앨범 속성 `true` + `picturelib.kind`가 `album`. 둘은 한 항목에 동시에 보일 수 없다.
  - **문자열(T110)**: 30420(메뉴 라벨), 30421(비디오 제외 건수), 30422(빈 결과)를 en_gb·ko_kr에 더했다.
  - 변경 실험: 핵심 25종과 메뉴 13종을 모두 시험이 잡았다고 보고했다(직접 다시 돌리지는 않았다). `tests/unit/test_router.py`의 시험 하나는 이름과 설명만 바뀌었다("아직 핸들러가 없다"는 더 이상 참이 아니다).
- [X] T111 [US4] Tier 2: quickstart Q13·Q14와 §4의 R11·R13 항목을 확인하고 `specs/001-picturelib/research.md`와
  `docs/poc.md` "남은 확인" 표에 결과를 적는다. 셔플 끔과 켬, 재생 중 사용자 중지(뒤로·Stop) 후 다시 시작을 모두
  확인한다(PRD §11.2).
  - 통과(2026-11-26, 사용자, 개발 PC Kodi 21.3·Estuary·영어 UI, quickstart Q13a ④~⑫, `kodi.log`로 PictureLib 항목 실행을 확인). 결과는 quickstart Q13a, research R13·R11 addendum, `docs/poc.md` "남은 확인" 표에 적었다.
    시험 중 발견해 고친 것: 메뉴 이름이 Kodi 자체 항목과 같아 혼동(T206), Kodi가 둘째 `<item>`을 버려 앨범 항목에 메뉴가 없음(T207).
    확인하지 못한 것: Kodi 재시작 직후 속성이 비어 있는 짧은 구간의 메뉴 숨김, SMB Source의 슬라이드쇼.

- [X] T206 [US4] 메뉴 이름과 메뉴 설정 병합(2026-11-26 사용자 결정, Tier 2 T111 중 발견, tdd-agent, 게이트 4종 통과, 3937개: 새 시험 3, 없앤 시험 3).
  - 배경: Kodi는 Pictures 창의 모든 폴더 항목(PictureLib 앨범 항목 포함)에 자체 "Recursive slideshow"(Kodi 문자열 13318)를 넣고
    애드온은 이를 숨길 수 없다. 이 애드온 항목과 영어 이름이 같아 Tier 2에서 Kodi 항목을 골라 시험하는 혼동이 있었다
    (research R11 addendum 2026-11-26).
  - **이름**: 메뉴 항목(문자열 30420)을 영어 `Recursive slideshow(PictureLib)`, 한국어 `재귀 슬라이드쇼(PictureLib)`로 바꿨다.
  - **설정 병합**: `menu_folder_slideshow`와 `menu_album_slideshow`(문자열 30616, 30617)를 하나 `menu_slideshow`(영어
    `Add recursive slideshow(PictureLib) context menu`, 한국어 `재귀 슬라이드쇼(PictureLib) 컨텍스트 메뉴 추가`, 기본 켜짐,
    문자열 30616)로 합쳤고 30617은 지웠다(모든 문자열이 쓰여야 한다는 시험이 요구한다). 홈 창 속성도 `PictureLib.Menu.Slideshow`
    하나다(`kodi/session.MENU_SLIDESHOW`, `kodi/settings.menu_slideshow()`, `entry._MENU_SETTINGS`). (`addon.xml`의 항목은 이때 둘이었으나
    Kodi가 둘째를 버리는 버그가 있어 T207에서 하나로 합쳤다.)
  - 시험: `test_menu_visibility.py`를 설정 하나로 다시 썼고(켜짐·꺼짐·기본값, 변경 반영, 읽기 실패, 두 항목이 같은 속성을 읽음, 옛
    속성 이름 없음, 둘이 동시에 보이지 않음), `test_settings_xml.py`와 `test_kodi_adapters.py`를 고치고 `test_strings.py`에
    문자열 30420·30616의 정확한 글과 "Kodi 자체 항목(13318)과 다르다"는 시험을 더했다. 변경 실험 9종(속성 값 `True`/`1`, 시작 때만
    쓰기, 앨범 항목이 옛 속성 이름을 읽음, 폴더 항목의 `picturelib.kind` 조건 빠짐, 기본값 꺼짐, 라벨 되돌리기)을 모두 시험이 잡았다고 보고했다.
  - 알려진 한계: Kodi 자체 항목은 그대로 남는다. 이름으로만 구분한다.
- [X] T207 [US4] Tier 2 버그(2026-11-26, T111 ⑦): 앨범 항목에 "Recursive slideshow(PictureLib)"가 안 보인다. 슬라이드쇼 컨텍스트 항목을 하나로 합쳤다
  (tdd-agent, 게이트 4종 통과, 3966개. 개수는 3937에서 29개 늘었다: 옛 `addon.xml` 시험 12 삭제, 새 시험 41).
  - 원인(Kodi 21.3-Omega 소스, research R11 addendum 2): Kodi가 애드온 컨텍스트 항목을 읽을 때(`ContextMenuManager::ReloadAddonItems`)
    메뉴 id·라이브러리·애드온 id·`args`가 같은 항목을 중복으로 보고 버린다(`CContextMenuItem::operator==`는 라벨과 `visible`을 비교하지
    않는다). 폴더용과 앨범용 항목 둘이 `context_slideshow.py`로 같아서 둘째(앨범)가 버려졌다. 실제 Kodi에서 `XBMC.GetInfoBooleans`로
    앨범 항목의 `visible` 조건이 모두 참인 것을 확인했다(조건이 아니라 등록이 문제).
  - 수정: `<item library="context_slideshow.py">`을 하나로 하고 `visible`을 `메뉴 속성 true + Window.IsActive(pictures) +
    [picturelib.kind가 album | [ListItem.IsFolder + !ListItem.IsParentFolder + picturelib.kind 비어 있음]]`로 했다(실제 Kodi에서 해석됨을 확인).
  - 시험(`tests/integration/test_menu_visibility.py`): ① Kodi의 중복 규칙(메뉴 id, 라이브러리, `args`)으로 중복 항목이 없는지, ② 시험 안의 작은
    infobool 계산기(`+`·`|`·`!`·`[ ]`, 아는 잎만, 모르는 잎은 예외)로 `visible` 식을 Source 폴더·앨범(대소문자 포함)·`..`·사진·
    PictureLib의 `folder`/`lastfolder`/`year`/`country`/`city` 항목·다른 창·메뉴 꺼짐/미설정에서 계산한 15행 표, ③ 계산기 자체 시험 23개.
    변경 실험을 모두 시험이 잡았다고 보고했다(둘째 항목 추가, 앨범 가지 삭제, `IsParentFolder` 삭제, 창 조건 삭제, 괄호 삭제, 옛 속성
    이름, 앨범 값 변경, 계산기 변형 7종). 안 잡힌 하나(안쪽 괄호만 삭제)는 `+`가 `|`보다 먼저 묶여 식의 뜻이 같은 변형이라 시험할 수 없다.
  - 한계: 시험은 가짜 Kodi와 우리 계산기라서 Kodi가 항목을 읽는 과정(중복 제거)은 시험 규칙으로만 막는다. 실제 확인은 T111 ⑦·⑫.
- [X] T208 [US4] 메뉴 순서(2026-11-26 사용자 요청): "Recursive slideshow(PictureLib)"를 "PictureLib…" 앞에 둔다. 애드온 항목은 `addon.xml`의 `<item>` 순서대로
  나오므로(Kodi 21.3 `GetAddonItems`, research R20 addendum 2026-11-26) 슬라이드쇼 항목을 `context_library.py` 항목 앞에 옮겼다. 시험
  `test_slideshow_item_is_listed_before_the_library_item`. (tdd-agent, T209와 한 번에, 게이트 4종 통과.)
- [X] T209 [US4] 설정 화면(2026-11-26 사용자 요청, tdd-agent, 게이트 4종 통과, 3982개. 개수는 3966에서 16개 늘었다).
  - **설명 영역**: Estuary 애드온 설정 창의 하단 설명 영역(id 6, 높이 70, 두 줄 안팎)이 포커스를 가진 범주·설정의 `help` 문자열을 보인다. 세 범주와
    모든 설정(제목 줄·실행 버튼 포함) 22곳에 `help="라벨 번호 + 50"`을 달고 문구를 번역 파일 30650~30678(30667은 비움)에 더했다. 문구는 150자
    이하이며 영어·한국어 모두 PRD §7.14 기준이다(research R20 addendum 2026-11-26).
  - **하위 옵션**: 문자열 30618을 "  - Exclude videos from slideshow"(단수, 한국어 "  - 슬라이드쇼에서 비디오 제외")로 바꾸고, `slideshow_exclude_videos`가
    `menu_slideshow`가 켜져 있을 때만 활성이 되도록 `<dependencies>`를 달았다(다른 하위 토글과 같은 방식). 저장된 값은 그대로 둔다.
  - 시험: 모든 범주·설정에 `help`가 있고 그 문자열이 두 언어에 비어 있지 않게 존재하며 라벨과 다름, `help` = 라벨 + 50의 리터럴 표, 문구가 150자 이하,
    앨범 수 설명이 시스템 앨범 이름(30203, 30204)을 그대로 인용함, 하위 옵션 의존성과 들여쓰기. 변경 실험 10종을 모두 시험이 잡았다고 보고했다.
  - **Tier 2 통과(2026-11-26, 사용자, quickstart Q13b ①~③)**: 컨텍스트 메뉴 순서, 범주·항목별 설명이 포커스를 따라 바뀜, 메뉴 토글을 끄면 하위 옵션이 회색이 됨. ④ 한국어 UI 확인은 선택이라 하지 않았다.
  - **문구 변경(사용자 요청, 같은 날)**: 30664 "앨범을 만들고 편집하고 삭제합니다."(영어 "Create, edit, and delete albums."), 30668 "재귀 슬라이드쇼에서 비디오 클립을
    재생하지 않습니다."(영어 "Do not play video clips in recursive slideshows."). 게이트 4종 통과(3982개).
  - **설명 영역의 위치·글자색 변경 요청은 하지 않음**: 영역은 스킨의 컨트롤이고 `settings.xml`에는 위치·색 속성이 없다(Kodi 21.3 소스로 확인, research R20 addendum 2026-11-26). 사용자가 스킨 복사본·Python 방법 없이 "지금 그대로 둔다"를 선택했다.

**Checkpoint**: US1–US4가 각각 동작한다.

---

## Phase 8a: 앨범 노드와 연도·장소 탐색 규칙 (2026-11-26 사용자 요청, Phase 9 앞)

**Goal**: 시스템 앨범 5개에 더해 앨범 노드 7개(PRD §7.6.1, spec FR-058·FR-059)를 폴더 트리(`/v1/albums` 루트)와 앨범 목록 창의
System 그룹에 보이고, `/v1/dates`와 `/v1/places`를 새 규칙(대표 날짜 연도, 도시 폴더)으로 바꾼다.

**결정(사용자, 2026-11-26)**: 노드는 폴더 트리와 앨범 목록 창 양쪽에 둔다. Recently added albums·Random albums는 사진이 아니라 사용자 앨범
N개이고 N은 "표시할 항목 수"의 기존 설정값이다. System albums에는 시스템 앨범 5개와 노드 4개가 나온다(All·System·User는 순환을 막으려고 뺀다).
`/v1/dates`와 `/v1/places`는 새 규칙으로 바꾼다("날짜 없음"·국가·"도시 없음" 폴더가 없어진다). 폴더 안 사진은 대표 날짜 최신 먼저이고,
같은 이름의 다른 국가 도시는 그 폴더만 "도시, 국가"로 쓴다. 근거와 내가 정한 기본값은 research R21.

**Independent Test**: 라이브러리와 사용자 앨범 몇 개로 `/v1/albums`를 열어 노드 7개를 보고 각 노드의 항목·정렬·개수를 확인한다. 앨범 목록 창에서
노드 행을 열어 연도 폴더 → 사진으로 들어가도 앨범 목록 창이 다시 열리지 않는다.

### Tests for 앨범 노드 ⚠️

- [X] T210 [P] 저장소·서비스 시험을 쓴다(`tests/integration/test_browse.py`, `tests/integration/test_albums_service.py`).
  - 연도: 대표 날짜(촬영 시각, 없으면 등록 시각)의 연도로 나눈다. "날짜 없음" 폴더가 없다. 연도는 최신부터, 연도 안 사진은 대표 날짜 내림차순(같으면 경로 자연 정렬). 이미지와 비디오 클립 모두. 중첩 Source의 같은 파일은 한 번.
  - 도시: (국가, 도시) 쌍마다 폴더. 도시가 없는 레코드(국가만 있는 것 포함)는 어느 폴더에도 없다. NFC·대소문자 무시로 같은 도시는 한 폴더. 같은 이름의 도시가 다른 국가에 있으면 그 폴더만 "도시, 국가". 도시 안 사진은 대표 날짜 내림차순. 위치 설정이 국가·도시를 숨기면 비어 있다.
  - 사용자 앨범 목록: 시스템 앨범을 뺀다. 최근 추가는 생성 시각 내림차순(같으면 이름)이고 N개까지(앨범이 적으면 있는 만큼). 무작위는 호출마다 다른 순서(주입한 난수원으로 시험)이고 N개까지.
- [X] T211 [P] 계약 시험을 갱신한다(`tests/contract/test_external_lookup_v1.py`, external-lookup.md §2·§3·§4). `/v1/albums` 루트의 노드 7개(장소가 숨겨지면 6개)와 `list` 다섯 값, `picturelib.kind=node`·`picturelib.node`, 알 수 없는 `list`·`year=unknown`·`city` 없는 `country`는 성공한 빈 목록, `id`가 `list`보다 우선, 국가 폴더와 "날짜 없음"·"도시 없음" 폴더가 없음, 노드 항목의 `picturelib.count`.
- [X] T212 [P] 앨범 목록 창 시험을 쓴다(`tests/integration/test_ui_album_list.py`). 노드 행이 시스템 앨범 5개 뒤에 순서대로 있고(장소가 숨겨지면 6행) 수가 맞다, 그룹 제목의 수에 센다, `Edit`·`Delete`가 시스템 앨범처럼 막힌다, OK가 노드의 URL을 연다, 노드 안으로 더 들어가도(`FolderPath`가 `plugin://script.picturelib/v1/` 아래) 목록이 다시 열리지 않고 Source 목록으로 나오면 다시 열린다. 앨범 행의 기존 동작은 그대로다.

### Implementation for 앨범 노드

- [X] T213 `storage/browse.py`(연도는 대표 날짜, 도시는 평평한 도시 폴더, 도시별 사진)와 사용자 앨범 최근·무작위 조회(`library/albums.py` 또는 `storage/albums.py`)를 구현해 T210을 통과시킨다. 노드 개수(사용자 앨범 수, 연도 수, 도시 수)를 싸게 센다.
- [X] T214 `lookup/v1.py`·`lookup/items.py`를 고쳐 T211을 통과시킨다: `/v1/albums` 루트의 노드, `list` 값, `kind=node`, 도시 표시 이름 규칙, 노드 개수, 진입점 목록은 그대로.
- [X] T215 `ui/album_list.py`에 노드 행을 더해 T212를 통과시킨다. 노드 행의 "보는 중" 판정(`_browse`의 `_shows`)은 `FolderPath`가 `plugin://script.picturelib/v1/`로 시작하는 동안이다(앨범 행은 그대로).
- [X] T216 문자열과 설정 설명: 노드 이름 30250~30256, 도시와 국가를 잇는 형식 30257(`{city}, {country}`)을 두 언어에 더하고, 쓰지 않게 된 30132·30133("날짜 없음"·"도시 없음")을 지운다. 설정 설명 30665·30677·30678을 사진 수가 아니라 항목 수(사진 앨범과 앨범 노드 모두)로 고치고 관련 시험을 갱신한다. PRD §7.14와 맞춘다.
- [X] T217 성능: 앨범 목록 창은 열 때마다 `album_list`를 읽는다. 노드 행의 수가 질의를 더하므로 2단계 게이트의 앨범 첫 목록 표시(PRD §9.3: 로컬 시스템 앨범만 2초, 중첩 표준 앨범 10초)를 같은 조건으로 다시 잰다(research R19 addendum "2단계 측정 조건"). 통과하지 못하면 노드 수 질의를 줄인다.
  - **끝남, 통과(2026-11-26)**: 깊이 1·3·5 × 3회전과, 사용자 앨범이 없는 목록(깊이 0)·새 연도·도시 경로·최악의 경우(사진 10,000장이 한 연도·한 도시) 각 3회전, 모두 15회전을 쟀다(`round.sh`, 창 모드 Kodi 21.3.0, 15회 모두 Kodi 정상 종료, 애드온 warning·error 없음). 앨범 목록(110개. 측정 당시 주소는 `list=all`, 지금은 `id=system.all-albums`)은 콜드 최댓값이 깊이 1·3·5에서 2.75·3.21·4.70초로 목표 10초 안이고 T204보다 36~73 ms(+1.3~1.7%) 늘었다. 시스템 앨범만 있는 목록(9개)은 콜드 최댓값 0.96초로 목표 2초 안이다(1단계 0.93초). 중첩 앨범 집계의 첫 응답 최댓값 0.735초(목표 2초), 전체 완료 1.88초(목표 5초). 연도·도시 폴더는 10,000장이 한 폴더여도 첫 응답 0.40초, 전체 완료 1.67초다. 노드 수 질의를 줄일 필요는 없었다. 값, 환경(사용 가능 메모리 4.2~4.3 GB로 T204보다 낮고 브라우저가 돌고 있었다), 방법은 research R19 addendum "2단계 재측정, 앨범 노드 뒤".
  - **내가 정한 비교**: 연도·도시 폴더는 PRD §9.3에 행이 없어서 가장 비슷한 행인 "시스템 앨범·폴더 목록 집계"(첫 응답 1초, 전체 완료 5초)와 견줬다. 다른 기준을 원하면 말해 달라. 실측으로 내 선형 환산(도시 폴더 약 4초)이 틀렸다는 것도 알았다(실측 1.48초).
- [X] T218 Tier 2: quickstart Q13c를 확인하고 결과를 research R21에 적는다.
  - **통과(2026-11-26, 사용자, Q13c ①~⑥ 이상 없음)**: 개발 PC Kodi 21.3. 같은 세션의 `kodi.log`에서 노드 공개 ID 7개·시스템 앨범 ID 5개·폴더 트리 루트가 모두 열렸고 항목 수가 기대와 같음을 확인했다. PictureLib 자신의 warning은 JSON-RPC로 연 없는 ID `system.albums` 1건의 경고뿐이고(계약대로) error는 없다. Kodi 자체 줄과 확인하지 못한 것은 research R21 addendum "Tier 2 결과"에 적었다.

- 구현 결과(2026-11-26, tdd-agent, 게이트 4종 통과, 4106개. 개수는 3982에서 124개 늘었다. 에이전트 복사본은 gitattributes 시험 1개를 빼고 4105개였다): 새 파일 `library/album_nodes.py`(노드 정의·이름·개수·사용자 앨범 목록. T213은 계획의 `library/albums.py`·`storage/albums.py` 대신 이 파일에 뒀다)와 `tests/integration/test_album_nodes.py`. 고친 곳: `storage/browse.py`(연도는 `rep_date`, 평평한 도시 `City`, `year_count`·`city_count`), `library/albums.py`(`listed_rows`, `album_entries(rows=)`), `lookup/v1.py`·`items.py`·`router.py`, `ui/album_list.py`, `tools/perf/measure.py`·`make_albums.py`, 두 언어 `strings.po`(30250~30257 추가, 30132·30133 삭제, 30665·30677·30678 문구 변경). 변경 실험 31종(에이전트가 더한 6종 포함)을 모두 시험이 잡았다고 보고했다.
  - **T217a(성능 도구, 같은 날. 아래 T219~T221에서 `list=`가 `id=system.all-albums`로 다시 바뀐다)**: `router._LOGGED_PARAMS`에 `list`를 더하고, `measure.py`가 `/v1/albums?list=all`만 "album list"로 분류하게, `r19_urls`와 `make_albums.lookup_urls`의 첫 URL을 `albums?list=all`로 고쳤다. plain `/v1/albums`는 이제 노드 루트라서, 그대로 두면 게이트가 가벼운 것을 재고 조용히 통과한다.
  - 에이전트가 정한 것: 노드 행은 `album_type=system`이라 이름이 시스템 앨범처럼 회색이다. 항목이 없는 노드 행도 알림 없이 연다. `list` 값은 대소문자를 구분하고 `id`가 `list`보다 우선한다. 도시 폴더는 표시 이름으로 정렬한다. `country`와 `city` 중 하나만 있는 `/v1/places`는 빈 목록과 경고다. 무작위 앨범은 모듈의 난수원을 쓰고 시험은 주입한다. 노드 개수는 질의 3개(앨범 행, 연도 수, 도시 수)이고 사진별 작업과 파일 접근이 없다.
  - 남은 것: 없다. T217 본 측정, T218 Tier 2(quickstart Q13c), 노드 공개 ID 뒤의 성능 확인 T223이 모두 끝났다(위 T217, T218, 아래 T223).

### 노드 공개 ID (사용자 결정 2026-11-26, Phase 8a 후속)

**결정(사용자, 2026-11-26)**: 앨범 노드 7개도 시스템 앨범 5개처럼 공개 ID로 접근한다: `/v1/albums?id=<공개 ID>`. 공개 ID는 `system.all-albums`, `system.system-albums`,
`system.user-albums`, `system.recently-added-albums`, `system.random-albums`, `system.albums-by-years`, `system.albums-by-places`다(기존 시스템 앨범과 같은 `system.<영어 이름>` 형식).
`list=`는 없애고 `id=`로 대체한다(0.1.0 공개 전이고 앨범 노드는 아직 커밋 전이라 쓰는 곳이 없다). 내가 전제로 둔 것(사용자가 따로 바꾸라고 하지 않았다): `/v1/dates`와 `/v1/places`는
`/v1/` 진입점이라 그대로 두고, 노드는 DB 행이 아니라 코드의 고정 정의라 마이그레이션이 없고, 노드 항목은 앨범처럼 `picturelib.public_id` 속성을 갖고 `picturelib.node`는 없앤다.

- [X] T219 [P] 시험을 먼저 쓴다(`tests/integration/test_album_nodes.py`, `tests/contract/test_external_lookup_v1.py`, `tests/unit/test_router.py`, `tests/integration/test_ui_album_list.py`, `tests/integration/test_perf_logging.py`, `tests/unit/test_perf_tools.py`, `tests/unit/test_perf_albums.py`). 노드 공개 ID 7개(위 문자열 그대로), 공개 ID로 노드를 되찾기, 시스템 앨범 ID와 겹치지 않음. `/v1/albums?id=<노드 ID>`가 지금의 `list=`와 같은 목록을 준다(연도·장소 노드는 연도·도시 폴더, 장소는 숨겨지면 빈 목록). 노드 폴더·항목의 URL이 `albums?id=<공개 ID>`이고 `picturelib.public_id`를 갖고 `picturelib.node`는 없다. `list=`는 알 수 없는 매개변수라 무시되어 루트 목록이 나온다. 노드 ID에서는 `limit`·`offset`·`year`·`country`·`city`를 무시한다.
- [X] T220 구현(tdd-agent): `library/album_nodes.py`(공개 ID, `public_id`, `node_of`), `lookup/items.py::node_url`(전부 `albums?id=`), `lookup/v1.py`(`id`가 노드 ID이면 노드 목록, `list` 처리 삭제, 노드 항목 속성), `lookup/router.py`(`list`를 로그 매개변수에서 뺌), 앨범 목록 창이 여는 URL.
- [X] T221 성능 도구: `tools/perf/measure.py`가 "album list"를 `/v1/albums?id=system.all-albums`로 분류하고 `r19_urls`·`make_albums.lookup_urls`의 첫 URL을 같은 값으로 바꾼다. 저장소 밖 `~/picturelib-perf/results-stage2/urls-d*.txt`도 같이 바꾼다.
- [X] T222 문서: PRD §7.6.1, spec FR-058·FR-059, 계약 external-lookup(§2·§3·§4·§6), album-manager-ui, research R21 addendum, quickstart Q13c, R19 addendum(앨범 목록 URL)을 맞춘다.
- [X] T223 성능 확인: 앨범 목록 경로가 `id=`로 바뀐 뒤 같은 조건으로 한 번 더 잰다(경로 분기만 바뀌어 비용은 같을 것으로 본다. 깊이 5와 깊이 0을 3회전. 시작 전에 사용자에게 알린다).
  - **끝남, 통과(2026-11-26, 사용자 요청으로 시작)**: 커밋 `005f319`의 코드로 깊이 5와 깊이 0을 3회전씩, 모두 6회전을 쟀다(`round.sh`의 복사본. 결과는 T217 파일을 덮어쓰지 않으려고 `~/picturelib-perf/results-stage2/t223/`에 둠). 앨범 목록(`id=system.all-albums`, 110개)의 콜드 중앙값은 깊이 5에서 4,718 ms(최댓값 4,730)로 T217의 `list=all`(4,686)보다 +31 ms(+0.7%)이고, 시스템 앨범만 있는 목록(9개, 깊이 0)은 926 ms(927)로 T217(932)보다 −7 ms다. 앨범 목록과 상관없는 행도 −1~+26 ms(최대 +3.2%) 움직였으므로 주소 변경이 더한 비용은 환경 오차 안이다. 모든 행이 목표 안이다(앨범 목록 4.73초/10초, 시스템 앨범만 0.93초/2초, 집계 첫 응답 0.78초/2초, 전체 완료 1.90초/5초). 6회전 모두 Kodi가 정상 종료됐고 PictureLib의 warning·error가 없다. 표와 환경은 research R19 addendum "노드 공개 ID 뒤의 재확인".

- 구현 결과(2026-11-26, tdd-agent, 게이트 4종 통과, 4195개. 개수는 4106에서 89개 늘었다. 에이전트 복사본은 gitattributes 시험 1개를 빼고 4194개였다): `library/album_nodes.py`에 공개 ID 매핑과 `public_id(node)`·`node_of(value)`(노드가 아닌 값, 곧 시스템 앨범 ID·UUID·빈 문자열·내부 이름 `all`·대소문자나 공백이 다른 값은 `None`)를 더했다. `lookup/items.py::node_url`은 일곱 노드 모두 `albums?id=<공개 ID>`를 만든다(`library.album_nodes`를 import하고 순환은 없다). `lookup/v1.py::_albums`는 `id`가 노드 ID이면 `_NODE_LISTS[노드]`(내부 이름이 키)를 부르고 다른 매개변수는 모두 무시하며, 아니면 기존 `_album`이다. `_years`(`_dates`의 폴더 부분을 분리)와 `_shown_cities`(장소가 숨겨지면 빈 목록, 경고 없음)를 새로 두었고 `list` 처리와 "알 수 없는 앨범 목록" 경고는 지웠다. 노드 항목은 `picturelib.public_id`를 갖고 `picturelib.node`는 없다. `router._LOGGED_PARAMS`에서 `list`를 뺐다. `ui/album_list.py`는 `items.node_url`을 쓰므로 고치지 않았다. `tools/perf/measure.py`는 `v1/albums`에서 `id=system.all-albums`만 "album list"로 보고(`limit`이 붙어도) `id`가 없는 루트와 다른 노드 ID 여섯 개는 "-"로 둔다(폴더 목록이라 집계 행을 흐리지 않게). `r19_urls`와 `make_albums.lookup_urls`의 첫 URL도 바꿨다. 변경 실험 16종과 추가 7종을 모두 시험이 잡았다고 보고했다. 저장소 밖 `urls-d0·1·3·5.txt`의 첫 URL도 `albums?id=system.all-albums`로 바꿨다(원본은 `*.before-node-ids`).
  - 에이전트가 정한 것: `id=system.all-albums&limit=…`도 "album list"(노드는 `limit`을 무시하고 같은 목록이다). 노드 목록은 카테고리와 빈 앨범 알림을 쓰지 않는다(예전 `list=` 목록과 같다). 적대 값 시험의 `albums?list` 항목은 `dates?year`로 바꿨고 `list`의 적대 값은 새 시험(계약·router)이 맡는다. 시험 하나(`test_perf_tools.py`의 표)에 `# fmt: skip`을 더했다(그 파일에 이미 5곳 있다).

**Checkpoint**: 시스템 앨범 5개와 앨범 노드 7개가 폴더 트리와 앨범 목록 창에서 동작하고, 연도·장소 탐색이 새 규칙을 따른다.

---

## Phase 9: User Story 5 - 스마트 앨범 만들기 (Priority: P3)

**Goal**: 스마트 앨범 정의 v1을 저장·검증·평가한다. 스마트 앨범 관리자와 `Check` 창을 만든다. 위치 설정 전환이
결과에 반영된다(PRD §7.8, §7.11.3, §7.14).

**Independent Test**: AC 16 표준 예제 정의로 결과를 기대값과 비교한다. 관리자에서 `Check`→`Save` 흐름을 확인한다.

**예외(사용자 승인, 2026-11-28)**: Phase 9는 AGENTS.md의 "tdd-agent로 실행" 규칙의 예외로, Codex가 tdd-agent를 대신해 같은 TDD
순서(RED→GREEN→REFACTOR)로 구현한다(포팅본: `~/.config/codex/skills/tdd/`, `~/.config/codex/agents/tdd-agent.toml`). Codex는 저장소
복사본에서 일하고, Claude가 게이트 4종을 직접 돌리고 테스트와 공개 서명을 검토한 뒤 라이브 트리로 옮긴다. 스마트 관리자 UI(T116·T121)와
Tier 2(T123)는 Claude와 사용자가 한다. 시범은 T113+T117.

### Tests for User Story 5 ⚠️

- [x] T112 [P] [US5] `tests/contract/test_smart_album_query_v1.py`를 작성한다(smart-album-query.md §7, AC 16).
  - 고정 데이터로 표준 예제 7개를 평가한다.
  - JSON 왕복과 v1 형식 검증 오류를 확인한다.
    - 범주 수·순서
    - 필드·연산자·값 형식
    - `media` 조건 2개
    - 폴더 조건 7개
    - `limit` 범위
    - 조건 없는 범주의 괄호
  - 결과(2026-11-28): 두 절반이 모두 끝났다. 형식 검증 절반(JSON 왕복과 v1 형식 오류)은 T117과 함께, 표준 예제 7개를 고정 데이터로
    평가하는 절반(`test_standard_example_*`, 사진마다 손으로 쓴 기대값)은 T118의 `smart_ids`와 함께 쓰였다.
- [x] T113 [P] [US5] `tests/unit/test_smart_expr.py`를 작성한다(smart-album-query.md §3).
  - 토큰열 생성, 괄호 검증(음수·불일치), 첫 범주 `join` 무시
  - 같은 우선순위 왼쪽 결합: `A OR B AND C`
  - 조건 없는 범주 건너뛰기
  - 조건이 하나도 없으면 `All`(식 트리의 표현이다. 스마트 앨범으로는 빈 앨범이다, T227)
- [x] T114 [P] [US5] `tests/integration/test_smart_albums.py`를 작성한다(AC 15, FR-029–FR-031). 쓰기 쪽은 `test_smart_albums_write.py`다(1부 38개, 2부 50개).
  - 중첩 Source(2026-11-12): 같은 파일의 레코드가 둘이면 어느 하나라도 조건에 맞을 때 결과에 한 번만 나옴. `folder1`–`folder5`는
    레코드의 소속 Source마다 다름(smart-album-query §3-6)
  - 연산자별 SQL 평가 결과
    - 문자열 NFC·casefold
    - `contains`의 `%`·`_`는 리터럴
    - 날짜 일 단위 경계, `within_days`
    - 값 없음 규칙
  - "앨범" 조건: 대상 앨범 결과의 임시 표 `IN`
  - 정렬 5종: 값 없음은 뒤, 동점은 경로
  - `limit`은 유효성 검사 통과 건수에 적용
  - 위치가 꺼지면 `country`·`city`는 값 없음, 저장된 조건은 유지
  - 순환: 스마트 → 표준 → 스마트
  - 참조 앨범 삭제 → 조건 삭제와 괄호 정리(data-model §6.3 예시)
  - FR-054 저장 시 사라진 참조 조건 제외
  - 손상 DB(data-model §5 경계): 범주 행이 5개가 아닌 스마트 앨범은 해석에서 건너뛰고 경고 로그를 남김(예외 없음)
  - "빈 앨범 자동 삭제"가 켜졌을 때 사진 삭제로 결과가 0이 된 스마트 앨범 삭제. 원래 결과가 0이던 스마트 앨범도
    삭제(PRD §7.4.1). 이를 참조하던 "앨범" 조건 삭제와 괄호 정리. 꺼지면 유지. `plan_deletion` 요약에도 나옴.
  - 사용자 입력이 SQL 텍스트에 들어가지 않음: `execute`·`executemany`에 넘어온 SQL 문장을 기록하는 대리 연결로 값이 없는지 확인한다.
    (`set_trace_callback`은 바인딩한 값을 펼친 문장을 넘겨 항상 실패하므로 쓰지 않는다. research R17 addendum 2026-11-28.) 저장소 쪽
    검사는 T118의 `test_smart_evaluation_keeps_every_user_value_out_of_sql_text`가 이미 한다.
  - 저장소 수준에서 이미 검사한 것(T118, `tests/integration/test_smart_storage.py`): 연산자별 SQL 평가, 문자열 NFC·casefold, `%`·`_` 리터럴, 날짜
    경계와 `within_days`, 값 없음 규칙, 중첩 Source, "앨범" 조건, 정렬 5종과 값 없음 뒤로, 위치 꺼짐. T114는 서비스 계층의 나머지(순환,
    삭제와 괄호 정리, 빈 앨범 자동 삭제, `limit`과 유효성 검사, 외부 조회)에 집중한다.
  - 외부 조회(AC 20): `/v1/albums?id=<스마트 공개 ID>`가 스마트 정의의 정렬·개수 제한대로 목록을 돌려주고 항목에
    `album_type=smart`가 있음. `/v1/albums` 목록에서 스마트 앨범의 `count`는 DB 기준(external-lookup.md §4).
- [x] T115 [P] [US5] `tests/integration/test_location_toggle.py`를 작성한다(AC 9, PRD §7.14 표).
  - 위치 사용 켜기·끄기, 국가/도시 변환 켜기·끄기를 각각 검사한다.
    - 즉시 효과: 조회·외부 속성 숨김, 장소 조건 값 없음
    - 다음 스캔의 다시 처리 결과: 열 비움·채움, `location_state`
  - 스마트 앨범 결과가 표대로 바뀜
- [x] T116 [P] [US5] `tests/integration/test_ui_smart_manager.py`를 작성한다(album-manager-ui.md §4, FR-039). 편집 모델은 `tests/unit/test_smart_edit.py`, Check 창은 `test_ui_check_window.py`, XML은 `tests/unit/test_resources_xml_smart.py`(별도 파일: 기존 `_poster`·`_exclusions`와 같은 방식), 생성기는 `tests/unit/test_gen_smart_skin.py`다.
  - 괄호 버튼: 0→4→0 순환, `((` 표시, 조건 없는 범주에서 비활성
  - AND/OR 버튼: 활성 조건, 첫 범주 무시 표시
  - 조건 행 `+`·`-`. 폴더 6행 제한.
  - 미디어 라디오
  - `empty`·`not_empty`이면 값 입력 없음
  - 위치가 꺼지면 장소 범주 비활성과 안내
  - 정렬 무작위면 방향 비활성
  - 개수 제한 입력
  - `Check`: 검증 실패 시 해당 항목에 포커스. 결과 창 OK 후 `Save`.
  - `Save` 상태에서 포스터 외의 값을 바꾸면 `Check`로 돌아감. 값마다 따로 검사: 이름, 미디어 유형, 조건 행 추가·삭제·
    필드·연산자·값, AND/OR, 여는·닫는 괄호, 정렬 필드, 정렬 방향, 개수 제한. 포스터만 바꾸면 `Save` 유지
  - 포스터 후보는 현재 정의 결과(유효성 검사 적용)와 "자동(첫 사진)". 정의가 검증에 실패하면 이유를 알리고 열지 않음.
  - 앨범 목록 `New`에서 스마트 선택 시 이 창이 열림
  - `tests/unit/test_resources_xml.py`에 스마트 관리자와 `Check` 창 사례 추가: 쓰는 control ID가 모두
    `script-picturelib-smart.xml`, `script-picturelib-check.xml`에 있음

### Implementation for User Story 5

- [x] T117 [P] [US5] T112·T113을 통과시키는 `resources/lib/picturelib/domain/smart.py`를 구현한다.
  - `SmartQuery` 데이터 클래스
  - `from_json`/`to_json`(앨범 참조는 공개 ID)
  - `validate()` → 오류 목록(항목 위치 포함)
  - `build_expr()` → 식 트리
  - 결과(2026-11-28, Codex 시범): 값 객체는 NamedTuple이다. `validate()`의 오류는 문장이 아니라 `(위치, 코드)`이며 위치의
    범주·조건 번호는 0부터, 질의 전체 오류는 범주가 `None`이다. 식 트리는 `All`·`Term`·`Combine`이고 `All()`은 빈 NamedTuple이라
    거짓이며 `()`와 같으므로 T118은 `isinstance`로 가른다. `from_json`은 구조 오류(모르는 키 포함)에 `SmartQueryFormatError`를 던지고
    값의 유효성은 `validate()`가 본다.
- [x] T118 [US5] `resources/lib/picturelib/storage/smart.py`를 구현한다.
  - `smart_*` 표 저장·읽기
  - 식 트리 → 매개변수화된 `WHERE`: 문자열은 `*_cmp` 열, `LIKE ... ESCAPE`
  - "앨범" 조건용 임시 표
  - 정렬과 `NULLS LAST` 흉내(3.31에는 `NULLS LAST`가 없으므로 `CASE` 사용)
  - `cleanup_parens(album_id)`(data-model §6.3)
  - 평가 SQL의 형태(2026-11-28): 대표 레코드마다 상관 `EXISTS`로 같은 파일의 맞는 레코드를 찾지 않고, `picture.identity_key IN (SELECT
    candidate.identity_key ... WHERE <조건>)`으로 한 번에 구한다. 상관 `EXISTS`는 조건이 인덱스를 탈 때 SQLite가 `identity_key` 대신 조건
    쪽 인덱스를 골라 레코드 수의 제곱으로 느려진다(2,000건 745 ms 대 5.7 ms). 근거와 측정은 research R17 addendum(2026-11-28). 되돌림은
    N건·2N건의 SQLite 단계 수 비를 보는 규모 불변 테스트가 막는다.
  - 결과(2026-11-28, Codex): 공개 API는 `save_smart(conn, album_id, query)`, `load_smart(conn, album_id)`(손상 정의는 예외 없이 `None`, 경고
    로그는 호출자 T119가 남긴다), `smart_ids(conn, roots, query, targets, *, place_enabled, today, rng)`(유효성 검사와 `limit` 전의 앨범
    순서 ID), `smart_count(...)`(DB 기준, `limit`로 상한), `referencing_smart_albums(conn, ids)`, `cleanup_parens(conn, album_id)`와 도메인의
    `tidy_parens`다. `targets`는 참조 앨범의 공개 ID → 그 앨범 결과의 사진 ID이고 호출자(T119)가 순환 규칙과 함께 구한다. 비교는 파일(`identity_key`)
    단위다. 정한 것: 짝 없는 여는 괄호는 모두 지운다(사용자 결정, data-model §6.3), 국가·도시·폴더의 빈 문자열도 값 없음으로 본다(저장소가 허용),
    문자열 비교는 `LIKE`가 아니라 `instr()`로 해 `%`·`_`·`\`가 리터럴이다. 3만 건 실측은 research R17 addendum(2026-11-28).
- [x] T119 [US5] T114를 통과시키는 스마트 앨범 서비스를 `resources/lib/picturelib/library/albums.py`에 추가한다.
  - `check_smart(query)` → 결과 ID(유효성 검사 적용)
  - `save_smart(...)`: 검증 순서는 이름 → 괄호 → 순환 → 값 형식
  - `smart` 해석기 등록
  - 위치 모드 주입
  - 앨범 삭제 경로(T093)에서 `cleanup_parens` 호출
  - "빈 앨범 자동 삭제"를 스마트 앨범에도 적용: 사진 레코드 삭제 뒤 결과 사진 수(DB 기준)가 0인 스마트 앨범을 연쇄
    삭제 대상에 포함(PRD §7.4.1)
  - 결과(2026-11-28, tdd-agent, Claude 검토): 근거와 결정은 research R17 addendum 두 개(읽기 쪽, 쓰기 쪽). `library/albums.py`: 해석기와 결과 수
    등록(`smart`), `check_smart`, `SmartQueryInvalid`, `result_limit`, `save_smart`, `plan_save_smart`. `storage/albums.py`: 스마트 구성원
    훅 `register_smart_result`, `create_smart`, `user_album_names`, `delete_albums`의 괄호 정리. 외부 조회 `_capped`와 슬라이드쇼 `_final(cap)`이
    `limit`을 유효성 검사 뒤에 적용한다. 정한 것: 손상된 스마트 앨범은 자동으로 지우지 않는다. 사용자가 확인할 것: 스마트 앨범의 유일한
    조건이 `in <앨범>`이고 그 앨범을 사용자가 지우면 조건이 없어진다(이때 결과는 처음에는 라이브러리 전체였으나 T227이 빈 앨범으로 바꿨다).
- [x] T120 [US5] T115를 통과시키는 위치 전환 처리를 구현한다.
  - `resources/lib/picturelib/storage/readmodels.py`와 `lookup/v1.py`에서 즉시 숨김
  - `library/scan.py`에서 다시 처리
  - 결과(2026-11-28, tdd-agent, Claude 검토): 즉시 숨김은 앞 단계에서 이미 구현되어 있었고 테스트가 그대로 통과했다. 틈은 하나였다: 변환만 켠 뒤
    다음 스캔이 파일을 전부 다시 읽어 파일의 현재 내용에서 국가·도시를 구했다. 이제 상태 1 → 2이고 수정 시각·`rel_path`가 그대로이면 저장된
    좌표로 채운다(`pictures.update_place`, `scan._place_write`). 근거와 정한 것은 research R10 addendum(2026-11-28). 별개로 발견: 대상 경로에
    `//`가 있으면 중복 레코드가 생긴다(AC 2, 고치지 않음).
- [x] T121 [US5] T116을 통과시키는 다음 파일을 구현하고, `ui/album_list.py`의 `New`·`Edit`에 스마트 유형을 연결한다.
  - `resources/lib/picturelib/ui/smart_manager.py`
  - `resources/lib/picturelib/ui/check_window.py`
  - `resources/skins/Default/1080i/script-picturelib-smart.xml`: 세로 스크롤
  - `resources/skins/Default/1080i/script-picturelib-check.xml`
  - 결과(2026-11-29, tdd-agent 셋, Claude 검토): 설계, ID 체계, 사용자가 정한 것(범주당 6행)과 내가 정한 것, Tier 2에서만 확인되는 것은 research R14 addendum(2026-11-29). 추가로 `ui/smart_edit.py`(편집 모델), `ui/smart_controls.py`(ID 체계), `tools/gen_smart_skin.py`(스킨 생성기, 손으로 고치지 않는다), 서비스 `library.albums.check_smart_album`이 생겼다. `Check`는 저장과 같은 검사를 읽기 전용으로 모두 한다(이름 중복, 순환 포함). 개수 제한은 제한이 있으면 "개수 제한 변경"/"제한 없음"을 먼저 고른다(Kodi 숫자 입력 창이 취소와 비운 확인을 구별하지 못하므로, PRD·계약 문구를 고쳤다).
- [x] T122 [US5] US5 문자열(30300번대)을 `strings.po` 두 언어에 추가한다.
  - 범주·필드·연산자 이름, 정렬 이름
  - 버튼: Check, Save, `+`, `-`
  - 위치 꺼짐 안내
  - 검증 오류: 괄호 불일치, 값 형식, 순환
  - 결과 창
- [x] T123 [US5] Tier 2: quickstart Q15·Q16을 확인하고 `specs/001-picturelib/research.md`에 기록한다. **T224–T228을 먼저 한다**(Q15c·Q15f의 기대가 바뀐다).
  - 결과(2026-12-02): Q15a–Q15i, Q16a ①–④ 모두 통과(실제 Kodi 21.3, 프로필 `tier2-ui`와 Claude의 복사본 `tier2-claude`). 기록은 research R14 "Tier 2 셋째 결과"와 이어지는 addendum(Claude의 자동 확인, 사용자 확인, Q16a)이다. 도중 요청으로 T236–T241(대표 날짜 필드, 날짜 입력 창, 행 단추 형식, 일수·개수 제한 입력, 영어 연산자 문구)을 했다. 게이트: ruff, format, mypy --strict 깨끗, pytest 6441개.

### Phase 9 후속: 사용자 결정(2026-11-29, T123 Tier 2 준비 중). 사용량 한도 때문에 한도가 풀린 뒤에 시작한다

모두 TDD로 하고(AGENTS.md), 끝나면 quickstart의 해당 시나리오와 research의 관련 addendum을 고친다.

- [x] T224 [US5] `Check` 단추의 한국어 라벨을 "검사"에서 "확인"으로 바꾼다(`ko_kr/strings.po` 30345. 영어 "Check"는 그대로). 한국어 "확인"이 OK 단추의 말(30001)과 같아지므로 스마트 관리자에서
  `확인`(Check)과 `저장`(Save)이 한 단추의 두 상태로 보이는지 Tier 2에서 본다. `tests/unit/test_strings.py`의 한국어 고정 테스트와 research R14 addendum의 "검사" 설명을 고친다.
- [x] T225 [US3] 표준 앨범 관리자(`New`·`Edit` 공통 창)의 아래쪽 OK 단추를 `Save`로 바꾼다. 스마트 관리자의 `Save`와 같은 말이며 문자열 30346("Save", 한국어 "저장")을 재사용한다.
  `script-picturelib-standard.xml`의 단추 라벨, `ui/standard_manager.py`가 그 라벨을 읽거나 쓰는 곳, album-manager-ui.md §3의 OK 설명("OK를 누르면…"), `tests/integration/test_ui_standard_manager.py`와
  `tests/unit/test_resources_xml.py`의 OK 라벨 기대를 고친다. 동작은 그대로다. 다른 창의 OK(포스터 선택 창, Check 결과 창, 앨범 목록 등)와 문자열 30001은 바꾸지 않는다.
- [x] T226 [US1] 스캔 대상 경로에 `//`가 있으면 같은 파일의 중복 레코드가 생기는 문제를 고친다(AC 2). 발견: T120 에이전트. `source.path`가 `/`로 끝나는 Source에서 `scan([source.path + "/서울"])`가
  `…/pics1//서울/a.jpg`(`rel_path` `/서울/a.jpg`)를 기존 레코드 옆에 하나 더 만든다. 대상 경로의 identity 정규화(`domain/paths.py`, `library/scan.py`의 대상 처리)가 `//`를 합치도록 하고,
  재현하는 실패 테스트를 먼저 쓴다(`tests/integration/test_scan.py`: 대상에 `//`가 있어도 레코드가 둘이 되지 않고 `identity_key`·`rel_path`가 같다). 이미 만들어진 중복 레코드를
  정리가 지우는지(파일이 없는 레코드는 정리가 지운다) 확인해 research R6에 적는다.
- [x] T227 [US5] 미디어 유형 외에 조건이 하나도 없는 스마트 앨범은 "빈 앨범"이다(사용자 결정). 지금은 조건이 없으면 라이브러리 전체가 결과인데(smart-album-query §3 규칙 5) 하나도 보여 주지 않아야 한다.
  - 규칙: 날짜·장소·폴더·앨범 범주에 조건이 하나도 없으면(미디어 조건이 있든 없든) 결과는 비어 있고 DB 결과 수는 0이다. 미디어 조건만으로는 앨범이 되지 않는다.
  - 바뀌는 곳: smart-album-query §3 규칙 5와 §7 예제, PRD §7.8("조건이 없으면 전체"), `domain/smart.py`(`All`이 라이브러리 전체라는 뜻을 어디서 바꿀지: 식 트리는 두고 저장소·서비스에서 "비어 있다"로 다룰지 정한다),
    `tests/unit/test_smart_expr.py`의 전체 기대, `tests/contract/test_smart_album_query_v1.py`, `tests/integration/test_smart_storage.py`의 "조건 없음은 전체" 기대, `test_smart_albums*.py`, research R17 addendum의 "알려진 결과"와 quickstart Q15f ④.
  - 연쇄 삭제: "빈 앨범 자동 삭제"가 켜져 있으면 참조 앨범을 지워서(또는 그림 삭제로) 조건이 모두 사라진 스마트 앨범은 함께 지워질 앨범으로 **삭제 확인 창에 먼저 알린 뒤** 지운다
    (`plan_album_deletion`의 `also_deleted`, 그림 삭제 요약, `delete_albums`). 꺼져 있으면 남고 아무것도 보여 주지 않는다(`shrinking`에는 조건을 잃은 앨범으로 나온다).
    새 판정이 `delete_empty_user_albums_cascade`의 한 번 판정 규칙(모든 앨범을 지우기 전 상태로 판정)과 맞는지, 참조 삭제 뒤에 조건이 비는 앨범이 같은 연쇄에서 잡히는지 시험한다.
  - 결정(사용자, 2026-11-29): 스마트 관리자의 `Check`는 조건 없는 정의(미디어 유형 외에 조건이 하나도 없는 정의)를 표준 앨범 관리자가 구성원 없는 앨범을 거절하듯 거절한다
    ("The album is empty." 꼴의 이유 문자열을 새로 두고, 포커스는 날짜 범주의 `+`로 보낸다. 설정 "빈 앨범 자동 삭제"와 무관하게 거절하고, 포스터 단추도 같은 정의 검사로 거절한다). 서비스 쪽은
    `check_smart_album`·`save_smart`가 거절하는 것과 `SmartQueryInvalid`로 나가는 오류 코드를 새로 정한다. 이미 저장된(옛) 빈 정의는 열리고 결과 0이며, 편집하려면 조건을 넣어야 저장된다.
- [x] T228 [US5] `Check`의 순환 알림에서 "Not saved"를 없앤다. `Check`는 저장 전의 검사인데 문구가 저장용(30233, "Not saved: B > A > B")이라 이상하다. `Check` 전용 문구를 새로 두고(제안: 영어 "These albums refer to each other: {names}",
  한국어 "앨범이 서로를 참조합니다: {names}"; 사슬 표기는 "B > A > B" 그대로) `Save`의 문구는 그대로 둔다(실제로 저장하지 않았으므로). `ui/smart_manager.py`의 `_tell`, `tests/integration/test_ui_smart_manager.py`와 strings를 고친다.
  - T224·T225·T228 결과(2026-11-30, tdd-agent, Claude 검토): `Check` 한국어 라벨 "확인"(30345), 표준 관리자 단추는 문자열 30346(Save/저장)과 스킨 라벨, `Check`의 순환 알림은 새 문자열 30358(`{albums}` 자리표시자, 30233과 같은 사슬 표기), `Save`는 30233 그대로. 컨트롤 상수 `common.STANDARD_OK`의 이름은 라벨만 바꾸라는 지시대로 그대로다(`STANDARD_SAVE`로 바꾸는 것은 기계적인 후속). 창이 라벨을 파이썬에서 다시 쓰지 않는다는 것을 테스트가 고정한다(가짜 Kodi는 스킨 라벨을 읽지 못한다). 실제 라벨과 단추 너비(260 px)는 Tier 2에서 본다.
  - T226 결과(2026-11-30, tdd-agent, Claude 검토): 원인은 `domain/paths.py`의 `identity_key`(경로 중간의 `//` 유지)와 `tail_segments`(빈 조각)였고 두 함수만 고쳤다. 스캔, 제거, 제외, 컨텍스트 메뉴, 슬라이드쇼 진입점이 한꺼번에 바르게 되었다. 이미 만들어진 `//` 중복 레코드는 정리·자동 업데이트·다시 스캔 어느 것도 지우지 못하지만(research R6 addendum 2026-11-30), 읽기 전용으로 라이브러리 11개를 세었더니 0건이어서 정리 규칙은 만들지 않기로 했다(발견되면 다시 정한다).
  - T227 결과(2026-11-30, tdd-agent, Claude 검토): `SmartQuery.is_empty_definition()`(도메인, `validate()`에는 넣지 않음: 읽을 수 있는 정의라 손상으로 보지 않는다)과 저장소의 `smart_ids`·`smart_count`가 빈 정의에 `[]`·0을 돌려준다. 서비스(`check_smart_album`, `save_smart`, `plan_save_smart`, `check_smart`)는 `no_conditions`로 거절한다(이름 → FR-054 → 조건 있음 → 괄호 → 순환 → 값 형식). 창은 OK 대화상자로 알리고 날짜 `+`로 포커스를 옮긴다(문자열 30359). 연쇄 삭제는 조건을 잃고 남은 스마트 앨범이 있으면 다시 판정한다(`not_in T` 하나뿐인 앨범은 T를 지우는 순간 빈 앨범이 된다). 근거는 research R17 addendum 둘째 단락, R14 addendum, 계약 smart-album-query §3 규칙 5, PRD §7.8.

### Phase 9 후속 2: 스마트 관리자 화면 개편(사용자 시안 `smart album_2.pdf`와 결정, 2026-12-01)

시안: 미디어는 괄호도 위쪽 AND도 없는 필수 속성이고 나머지 조건의 결과에 독립적으로 AND된다. 날짜·장소·폴더·앨범은 제목 줄("Date:") 아래에 조건 행 `( 필드 연산자 값 )  -`, 그 아래 오른쪽 정렬 `+`, 범주 사이에 가운데 정렬 AND/OR.
결정(사용자 답변, 2026-12-01): ① 괄호는 **범주마다**(화면은 범주의 첫 행에 `(`, 마지막 행에 `)`). ② 괄호 최대는 기존 정의를 검증해 정한다: 미디어를 뺀 네 범주는 서로 다른 묶음이 5가지뿐이고(`((날짜 · 장소) · 폴더) · 앨범` 같은 왼쪽 결합은 괄호가 필요 없다) 괄호 2개까지로 모두 표현되며, 사용자 DB의 스마트 앨범 정의(1개)는 괄호가 0개여서 **최대 3**, 순환 0→1→2→3→0.
③ 정의 JSON v1과 DB는 그대로 두고 미디어의 join/괄호를 `and`/0으로 **고정**하며 화면에 보이지도 고칠 수도 없다. ④ 앨범 아래의 AND(시안 17줄)는 없앤다(날짜 위에도 AND가 없다). ⑤ 범주마다 빈 행이 하나씩 있는 채로 시작한다. ⑥ Check/Save/Cancel/포스터 단추는 그대로다.
정렬: `-`·`+` 단추는 오른쪽 정렬이고 글자는 단추 가운데, AND/OR 단추는 가운데 정렬이고 글자도 가운데, 여는 괄호 글자는 단추 안 오른쪽, 닫는 괄호 글자는 왼쪽. 괄호는 처음에 회색(0개)이고 Enter마다 0→1→2→3→0이며 켜진 괄호는 눈에 띄는 색(스킨의 포커스색이 이미 청록이라 호박색)이다.

- [x] T229 [US5] 도메인과 편집 모델(tdd-agent): 괄호 0–3, 미디어 join/괄호 고정과 검증, `build_expr`가 미디어를 바깥 AND로 계산, 괄호 정리가 미디어를 무시, 편집 모델의 빈 행(범주마다 최소 한 행, 값 없는 행은 저장 때 빠짐, `-`가 하나뿐인 행을 비움), 오류 → 행 위치 변환(`SmartEdit.check_target`). 계약·data-model §4/§6.3·PRD §7.8을 맞춘다.
  - T229 결과(2026-12-01, tdd-agent, Claude 검토): `domain/smart.py`는 괄호 0–3, 미디어 join `and`·괄호 0 고정(`validate()`가 `bad_join`/`bad_paren_count`), `build_expr`가 `media AND (식)`, `tokens`·균형 검사·`tidy_parens`가 미디어를 무시한다. `ui/smart_edit.py`는 `MAX_PARENS=3`, 라벨 `(`·`((`·`(((`(0개도 괄호 하나, 색은 창이 칠한다), 미디어 단추 없음, 범주마다 최소 한 행(값이 필요한데 값이 `None`인 행은 빈 행이며 `to_query`에서 빠짐), `-`가 하나뿐인 행을 비움, 괄호는 실제 조건이 없으면 0으로 되돌아감, `SmartEdit.check_target`(조건 번호를 보이는 행 번호로 변환)을 더했다. DB `CHECK`(0–4)와 저장 코드(`storage/smart.py`)는 그대로다. 저장된 정의를 테스트 프로필 DB 6개에서 읽어 보니 미디어 괄호나 3 초과 괄호가 든 정의는 없어 옛 정의를 읽을 때 고치는 규칙은 두지 않았다(있으면 손상으로 열리지 않는다). 변이 28개를 에이전트가 모두 죽였고 Claude가 9개를 따로 재현해 8개를 죽였다(살아남은 하나, 빈 문자열을 빈 행으로 볼지는 창이 빈 문자열을 만들 수 없어 그대로 둔다). 검토에서 두 가지를 T230 첫머리로 미뤘다: 값만 비고 필드·연산자를 바꾼 하나뿐인 행의 `-`가 되돌리지 못하는 것, 빈 행만 늘렸는데 `Save` 단계가 `Check`로 돌아가는 것.
- [x] T230 [US5] 창·스킨·문자열(tdd-agent): `smart_controls`의 행 단위 괄호 컨트롤(범주 수준 OPEN/CLOSE와 미디어 괄호 삭제), `tools/gen_smart_skin.py`를 시안대로(제목 줄 "Date:", 행 `( 필드 연산자 값 ) -`, 오른쪽 `+`, 가운데 AND/OR, 앨범 행의 고정 문구, 앨범과 정렬 사이 구분선), `smart_manager.py`(첫 행 `(`·마지막 행 `)`, 괄호 색, 앨범 행에 필드 단추 없음, 빈 행 처리), 문자열(고정 문구 "The Picture/Clip"), 테스트와 album-manager-ui §4·PRD §7.11.3·quickstart Q15를 맞춘다.
  - T230 결과(2026-12-01, tdd-agent 한 번 + 보완 한 번, Claude 검토): 모델 보완 둘(하나뿐인 행의 `-`가 바뀐 빈 행도 처음으로 되돌림, Check→Save 단계가 정의가 바뀔 때만 풀림)을 먼저 하고, `smart_controls`(행 단위 `ROW_OPEN`=5·`ROW_CLOSE`=6, `main_control`, 범주 수준 OPEN/CLOSE 삭제), 생성기·스킨(시안 모양, 구분선, 앨범 행 고정 문구, 제목 콜론), `smart_manager`(첫 행 `(`·마지막 행 `)`만 보이고 눌림, 호박색/흐림 색, 비활성 괄호는 태그 없음, `check_target` 메서드 사용), 문자열 30362("The Picture/Clip", 사진/비디오 클립)를 고쳤다. 게이트: 5601개(+Claude의 테스트 1개), ruff, format, mypy 180개 파일. 변이 26개를 에이전트가 모두 죽였고 Claude가 6개를 따로 재현해 하나(마지막 행 `-`의 포커스가 3행에서만 갈리는 변이)를 찾아 테스트를 더했다. 결정과 Tier 2 확인 목록은 research R14 addendum(2026-12-01), 확인 항목은 quickstart Q15g다.
- [x] T231 [US5] 개편의 Tier 2: quickstart Q15의 새 항목(범주마다 빈 행으로 시작, 괄호 색과 정렬, 미디어에 괄호가 없음, `-`가 하나뿐인 행을 비움, 앨범 행 문구, 구분선)을 사용자와 함께 확인하고 T123에 합친다.
  - 진행(2026-12-01, 사용자, Kodi 21.3, 프로필 tier2-ui): Q15g ①~⑥ 통과(앨범 행 문구 가운데 정렬과 구분선 여백 1.5배만 고치라고 함). 추가로 AND/OR 글자색을 다른 글자와 같게, 위치 사용이 켜져 있을 때 장소 제목 아래 빈 줄 제거를 요청받아 반영했다(research R14 "Tier 2 첫 결과"). Q15a~Q15f, Q16a는 남았다.
  - 진행(2026-12-01 늦게, 사용자): Q15h(행 사이 AND/OR, 합성 Source `t2-q15h`) ①③④~⑦ 통과, ②는 기대값이 틀렸다(프로필의 t2-slideshow에도 `a`·`b` 폴더가 있어 12장이 맞다: quickstart를 고침), ⑧ 통과(`국가 같음 South Korea`와 `국가 포함 Korea` 모두 1,688장: 저장된 국가 이름은 "South Korea"). 이어서 사용자가 확인함(2026-12-01): `-` 뒤 값 글자가 지워짐, 무작위 정렬에서 방향 단추가 빔(빈 글자 버그 수정), 구분선·정렬/개수 제한 줄 간격(15px 설정): 모두 이상 없음. Q15g, Q15h 통과. 남은 것: Q15a~Q15f, Q16a.

### Phase 9 후속 3: Tier 2 결과의 수정(사용자 결정과 시안 `smart album_3.pdf`, 2026-12-01)

결정(사용자, 2026-12-01): ① `-`가 하나뿐인 행을 비울 때 필드·연산자는 처음 값(`Country is`)으로 돌아간다. ② 조건 없는 범주의 AND/OR는 어두운 색(비활성) 그대로다. ③ **장소 범주는 위치 설정과 상관없이 늘 활성**이고 안내문이 없다. ④ 구분선 위아래 여백 15px, 정렬 줄과 개수 제한 줄 사이 15px. ⑤ **조건 행 사이에 AND/OR 단추**(시안 `smart album_3.pdf`: 마지막이 아닌 행의 닫는 괄호 칸에 단추, 마지막 행은 닫는 괄호): 행마다 독립적인 AND/OR이고 범주 안에서 AND와 OR를 섞을 수 있으며, 계산은 범주 간 결합과 같은 규칙(우선순위 같음, 왼쪽부터)이다. 저장은 조건마다 `join`을 둔다(JSON v1에 선택 항목 `join`, 기본 `"and"`; DB `smart_condition`에 열을 더하는 마이그레이션). ⑥ **장소 조건은 위치 설정과 상관없이 DB에 남은 국가·도시 값으로 평가한다**(PRD §7.14의 "값 없음으로 평가"를 없앤다. 다음 처리가 값을 지우면 그때부터 값 없음이다).

- [x] T232 [US5] Tier 2 수정 1(tdd-agent): 장소 범주 항상 활성(안내문 줄과 문자열 30350 삭제, 모델의 `place_enabled`·`category_enabled`·`place_notice` 삭제), 구분선 15/15px와 정렬·개수 제한 줄 사이 15px, 값 단추·정렬 방향 단추의 빈 글자 버그(Kodi `ControlButton::setLabel`은 빈 문자열을 무시한다: 가짜 컨트롤을 Kodi와 같게 고치고 창의 `label()`이 공백 하나를 보낸다).
  - T232 결과(2026-12-01, tdd-agent, Claude 검토): 장소 범주 항상 활성(안내문 줄·문자열 30350·모델의 `place_enabled`/`category_enabled`/`place_notice` 삭제), 구분선 15/15px(줄 32)와 정렬 줄 65px(개수 제한 줄과 15px), 값·정렬 방향 단추의 빈 글자 버그(가짜 `ControlButton`/`ControlRadioButton`이 빈 라벨을 무시하게 고치고 창의 `label()`이 공백 하나를 보낸다. 다른 창에는 닿는 곳이 없다). 게이트 5607개, 변이(5개) 모두 걸림, Claude가 다시 돌린 변이 4개도 걸림. 스킨의 `itemgap` 10px 때문에 화면에서 실제 간격은 25px일 수 있다(Tier 2에서 확인).
- [x] T233 [US5] 장소 조건을 저장된 값으로 평가(tdd-agent): `storage/smart.py`와 `library/albums.py`의 `place_enabled`를 없애고 `country`·`city`를 늘 저장된 열로 평가한다. 계약 §5, PRD §7.8·§7.14 표, spec, quickstart Q16a, 관련 테스트(위치 끔에서 `Seoul`은 비고 `Not Seoul`은 전체였던 것)를 맞춘다.
  - T233 결과(2026-12-01, tdd-agent, Claude 검토): `storage/smart.py`와 `library/albums.py`의 `place_enabled`·`_places_shown()` 삭제: 장소 조건은 늘 DB의 국가·도시 열로 평가한다. 위치를 꺼도 값이 남아 있으면 `Seoul`/`Not Seoul`이 그 값으로 계산되고, 다음 스캔이 값을 지우면 "값 없음"이 데이터에서 저절로 나온다. 위치 끔을 가정한 기존 테스트를 바꾸고 지웠다(`test_location_toggle`의 즉시 쪽 기대 포함). 게이트 5645개, 변이 재현 68개 실패.
- [x] T234 [US5] 조건별 `join`(tdd-agent): `domain/smart.py`의 `Condition`에 `join`(기본 `and`, 앞 조건과 결합하는 연산자, 첫 조건의 것은 무시), JSON v1 선택 항목, 검증(`bad_join`, 미디어 조건은 `and`), `build_expr`(범주 안을 왼쪽부터 접는다. OR가 없으면 지금과 같은 트리), 저장소 읽기·쓰기, 스키마 마이그레이션(`smart_condition.join_op`, 기존 행은 `and`). 계약 §1·§3, data-model, PRD §7.8을 맞춘다.
  - T234 결과(2026-12-01, tdd-agent, Claude 검토): `Condition.join`(기본 `and`), JSON v1 선택 항목(내보낼 때는 `and`가 아닐 때만 씀), `validate()`의 `bad_join`(조건 위치, 값 검사보다 먼저, 미디어 조건은 `and`만), `build_expr`(모두 AND이면 지금과 같은 트리, 아니면 왼쪽부터 접는다), 스키마 2(`schema.add_condition_joiner`, `STEPS=[create_v1, add_condition_joiner]`, 기존 행은 `and`), 저장·읽기. "미래 버전" 시험은 이제 버전 3을 가정한다. 게이트 5678개, 변이 15개 모두 걸림, Claude가 다시 돌린 3개도 걸림. 사용자 Tier 2 DB 복사본(사진 10104장, 앨범 11개)을 실제로 마이그레이션해 데이터와 무결성이 그대로임을 확인했다.
- [x] T235 [US5] 행 사이 AND/OR 화면(tdd-agent): `smart_controls`의 `ROW_JOIN`, 편집 모델의 `row_join`·`press_row_join`, 생성기·스킨(마지막이 아닌 행의 닫는 괄호 칸에 단추, 마지막 행은 닫는 괄호, 좌우 이동 사슬 값 → 행 AND/OR → 닫는 괄호 → `-`), 창(눌러서 전환, `Check`→`Save` 단계 해제), 테스트와 album-manager-ui §4·PRD §7.11.3·quickstart Q15를 맞춘다.
  - T235 결과(2026-12-01, tdd-agent, Claude 검토): `smart_controls.ROW_JOIN=7`(행 컨트롤 = 기준 + 10×(행+1) + 7), 편집 모델 `row_join`(다음 행의 `join`, 마지막 행은 `and`)·`press_row_join`(마지막 행이면 False, `_rows_changed`로 정의가 바뀔 때만 `Check`로 되돌림; 빈 행 앞의 단추는 `Save`를 유지), 연산자를 바꿀 때 `join`이 `and`로 돌아가던 버그(T234 보고)를 `row._replace`로 고침, 생성기·스킨(닫는 괄호 칸 left 1180·width 100에 가운데 정렬 단추, 이동 사슬 값 → AND/OR → 닫는 괄호 → `-`), 창(`_paint_row_joins`: 마지막이 아닌 행만 보임, 눌러서 전환). 게이트 5789개, 변이 5개 모두 걸림, Claude가 다시 돌린 3개도 걸림. 실물 Kodi에서만 확인되는 것: 같은 칸의 숨은 단추 사이를 지나는 ←→ 이동, 100px 가운데 AND/OR의 모양, 행을 더하거나 지울 때의 포커스.

**Phase 9 후속 4 (Tier 2 셋째 결과, 2026-12-01: 대표 날짜 필드와 날짜 입력 창, research R14 addendum "Tier 2 셋째 결과")**

- [x] T236 [US5] 날짜 필드 `rep_date`("Representative date", 대표 날짜)(tdd-agent): `domain/smart.py`와 `ui/smart_edit.py`의 날짜 필드 목록에 세 번째로 `rep_date`를 더하고, `storage/smart.py`가 `candidate.rep_date`(DB 생성 열 `COALESCE(taken_at, added_at)`)로 비교하게 하며, `smart_manager`의 필드 이름 문자열(en_gb/ko_kr)과 날짜 입력 창 제목에 쓴다. 계약 §2·§3, PRD §7.8, album-manager-ui §4, quickstart Q15i를 맞춘다.
  - T236 결과(2026-12-01, tdd-agent, Claude 검토): 날짜 필드 `rep_date`(`domain/smart.py`·`ui/smart_edit.py`의 목록 세 번째, `storage/smart.py`의 `candidate.rep_date`, 문자열 30363 "Representative date"/"대표 날짜", `_FIELD_NAMES`). 스키마·마이그레이션 변경 없음(`smart_condition.field`에 CHECK가 없다). 오류 코드는 알 수 없는 필드가 `unknown_field`다(지시서의 `bad_field`는 오기, 계약을 고쳤다). 게이트 5834개, 변이 6개 모두 걸림, Claude가 다시 돌린 2개(저장소 열, 편집 목록 순서)도 걸림. 실물 Kodi에서만 확인되는 것: "Representative date"(가장 긴 필드 이름)가 필드 단추와 선택 목록에 잘리지 않고 들어가는지.
- [x] T239 [US5] 대표 날짜를 "Date"로, 기본 필드로(tdd-agent, 사용자 2026-12-01): 날짜 필드 목록 순서를 `rep_date`, `taken`, `added`로 바꿔(`domain/smart.py`, `ui/smart_edit.py`) 새 행과 `-`로 비운 행의 기본 필드가 `rep_date`가 되게 하고, 문자열 30363을 "Date"(한국어 "날짜")로 고친다. 기본 필드가 `taken`이던 가정의 테스트를 고친다. T238 앞에서 한다.
- [x] T237 [US5] 지역 날짜 형식과 날짜 입력 모델(tdd-agent): Kodi를 모르는 `ui/date_format.py`(Kodi 형식·strftime 형식 해석, 칸 순서·구분 문자·템플릿 `YYYY-MM-DD`) 와 `ui/date_entry.py`(숫자·이전/다음 칸·지우기·자동 이동·바로잡기·ISO 결과의 상태 기계). `kodi/ui.py`는 `regional_date_format()`(`getRegion('dateshortraw')`, 비면 `dateshort`의 strftime 형식)을 더하고, 가짜 `xbmc.getRegion`·`kodi_api.json`을 맞춘다. 사용하지 않게 되는 `ui.date_input`은 T238에서 지운다.
  - T237 결과(2026-12-01, tdd-agent, Claude 검토): `ui/date_format.py`(`parse`는 Kodi 21 `dateshortraw` 형식과 Kodi 20 strftime 형식을 한 스캐너로 읽고 절대 예외를 내지 않는다. 일·월·연이 하나씩 없으면 `YYYY-MM-DD`. `D`·`M`·`YY`와 월 이름은 `DD`·`MM`·`YYYY`로 바꾼다), `ui/date_entry.py`(`DateEntry`: 칸 순서·구분 문자는 지역 형식, 입력 중인 칸은 `1D`·`20YY`로 보임, 일 4+·월 2+ 첫 숫자와 가득 찬 칸은 자동 이동, 일·월·연 바로잡기, 달·연이 바뀌면 일을 다시 바로잡음, 이전/다음은 끝에서 돌지 않음, `value`는 늘 유효한 날짜: 모든 입력열로 시험), `kodi/ui.py` `regional_date_format()`(`dateshortraw`가 비면 `%`가 든 `dateshort`), 가짜 `xbmc.getRegion`·`kodi_api.json`(두 태그에서 확인). 소스와 지시서의 차이: Kodi 20.5는 "MM"→"%m"을 "DD"→"%d"보다 먼저 바꾼다(결과는 같음), 21.3 `shortDateFormats`에 "MM-DD-YYYY"도 있다(17개 모두 표에 있음), 문자 반복은 Kodi처럼 같은 글자만 한 덩어리로 본다. 게이트 6046개, 변이 13개 모두 걸림, Claude가 다시 돌린 2개(일 임계 3, `dateshort` 먼저 읽기)도 걸림.
  - T239 결과(2026-12-01, tdd-agent, Claude 검토): 날짜 필드 목록이 `rep_date`, `taken`, `added`(`domain/smart.py`, `ui/smart_edit.py`)이고 빈 행·`+`·`-`의 기본 필드가 `rep_date`다(`smart_edit`의 기본값은 처음부터 목록의 첫 항목이라 코드는 목록만 바뀌었다). 문자열 30363은 "Date"/"날짜"(범주 이름 30301과 같은 글자)다. 기본 필드가 `taken`이라고 가정한 테스트 25개의 기대값을 바꿨다(단위 9, 통합 15, 문자열 1). 저장된 `taken` 조건은 "Date taken"으로 열린다(시험함). 게이트 6053개, 변이 6개 중 5개 걸림(도메인 목록만 옛 순서로 되돌린 것은 소속 검사에만 쓰여 관찰할 수 없음), Claude가 다시 돌린 2개(편집 목록 순서, 한국어 문자열)도 걸림. 실물 Kodi에서만 확인되는 것: "Date"가 같은 줄의 범주 제목 "Date:"와 겹쳐 보이지 않는지, 선택 목록이 새 행에서 "Date", 저장된 `taken` 행에서 "Date taken"을 미리 고르는지.
- [x] T238 [US5] 날짜 입력 창(tdd-agent): `ui/date_window.py`(`WindowXMLDialog`), 스킨 `script-picturelib-date.xml`(제목, 날짜 줄, 3×4 숫자 단추, 지우기·OK·취소, 처음 포커스 OK), 문자열(en_gb/ko_kr), 키보드(숫자 키, Backspace=`0xF008`, Esc·Back=취소)와 가짜의 보강, `smart_manager._date`가 새 창을 열고 `ui.date_input`과 그 테스트·`INPUT_DATE` 가짜를 지운다. album-manager-ui §4, PRD §7.11.3, quickstart Q15i를 맞춘다.
  - T238 결과(2026-12-01, tdd-agent, Claude 검토): `ui/date_window.py`(`DateWindow`, `pick(heading, current, today)`: 제목 `필드 이름 (형식)`, 날짜 줄은 활성 칸만 `[COLOR FF12B2E7]`, 숫자 단추 클릭과 숫자 키(`REMOTE_0`–`REMOTE_9`), 키보드 Backspace는 `NAV_BACK`+버튼 코드 `0xF008`이면 지우기(창 유지), 리모컨 Back·Esc는 취소, 처음 포커스 OK), 스킨 `script-picturelib-date.xml`(720×720 패널, 3열×5행: 숫자 3×4와 아래 줄 지우기·OK·취소, 모든 단추에 명시적 이동), `ui/common.py` `DATE_*`, `kodi/window.py` `REMOTE_DIGITS`·`BACKSPACE_KEY`, 문자열 30364 "Backspace"/"지우기", `smart_manager._date`가 새 창을 연다(오늘은 기기 현지 날짜). 쓰지 않게 된 `ui.date_input`과 그 테스트, 가짜의 `INPUT_DATE`를 지웠다(둘 다 HEAD에 없던 이번 단계의 코드). 소스 확인: 숫자 라벨은 Kodi가 문자열 ID로 읽어서(`GetInfoLabelFromElement`) 숫자 단추 글자는 `$NUMBER[n]`이다. 게이트 6241개, 변이 17개 모두 걸림, Claude가 다시 돌린 2개(Backspace 코드 검사 삭제, 숫자 키 +1)도 걸림. 실물 Kodi에서만 확인되는 것은 quickstart Q15i 참고.
- [x] T240 [US5] 행의 값 단추도 지역 날짜 형식으로(tdd-agent, 사용자 2026-12-01): 날짜 조건 행의 값 단추 글자를 날짜 입력 창과 같은 형식으로 보인다(`DateFormat`에 ISO 날짜를 그 형식 글자로 바꾸는 함수, 스마트 앨범 관리자가 창을 열 때 형식을 한 번 읽어 단추와 입력 창에 같은 것을 쓴다). 저장·내보내기·계약의 값은 `YYYY-MM-DD` 그대로. 날짜가 아닌 값(일수, 문자열, 앨범)은 그대로 보인다.
  - T240 결과(2026-12-01, tdd-agent, Claude 검토): `ui/date_format.py`에 `render(fmt, value)`(저장된 `YYYY-MM-DD`를 형식대로: 일·월 2자리, 연 4자리, 구분 문자 그대로. 정확한 실제 날짜가 아니면 그대로 돌려주고 예외가 없다)와 `block`·`WIDTHS`를 더하고 `DateEntry`가 같은 `block`을 써서 단추와 입력 창 날짜 줄이 어긋날 수 없다. `smart_manager`가 창을 열 때 형식을 한 번 읽어(`_date_format`) 값 단추(`VALUE_DATE`만)와 `date_window.pick(heading, current, today, fmt)`에 같은 것을 쓴다(일수·문자열·앨범은 그대로). 저장 값은 ISO 그대로(DB 열은 JSON `"2024-03-05"`). 게이트 6384개(143개 늘었다), 변이 11개 중 10개 걸림(`within_days`에 형식을 적용하는 변이는 `render("30")`가 "30"이라 같은 동작의 변이), Claude가 다시 돌린 2개(단추가 ISO, 영 채움 없음)도 걸림. 알아 둘 점: 날짜가 실제가 아닌 정의는 `load_smart`가 이미 거부하므로(손상) 단추에는 닿지 않는다.
- [x] T241 [US5] 일수와 개수 제한도 날짜 입력 창으로, 영어 연산자 문구(tdd-agent, 사용자 2026-12-02): `최근 N일 이내`의 일수와 개수 제한을 Kodi의 숫자 입력 창(`Dialog().numeric`) 대신 날짜 입력 창과 같은 창으로 입력한다(날짜 형식 없음, 제목은 일수 `Days`("일수"), 제한 `Limit`("개수 제한")). 영어 연산자 이름 #30322를 `Within the last (days)`에서 `In the last N days`로 바꾼다(한국어 `최근 N일 이내` 그대로).
  - T241 결과(2026-12-02, tdd-agent, Claude 검토): `ui/number_entry.py`(`NumberEntry`: 한 칸짜리 숫자, 처음 숫자는 현재 수를 대신하고 이어서 붙으며 5자리까지, 여섯째 숫자는 새 수로 시작, 바로잡지 않음: 0도 99999도 그대로, 지우기는 마지막 숫자를 지우고 다 지우면 처음 수, 아무것도 안 누르고 처음 수가 없으면 값 `None`)와 `ui/date_window.py`(`Entry` 프로토콜, `pick_number(heading, current) -> int | None`)를 더했다. 창은 `template`이 `None`인 항목(숫자)이면 제목을 머리글만 쓰고 `<`·`>` 단추를 `setVisible(False)`로 숨긴다. `smart_manager`의 `_days`와 `_type_limit`가 `pick_number`를 쓰고(`_DAYS = 30365` "Days"/"일수"; 개수 제한은 기존 `_LIMIT` "Limit"/"개수 제한"; "개수 제한 변경 / 제한 없음" 목록의 흐름은 그대로), 쓰이지 않게 된 `kodi/ui.number_input`, 그 테스트, 가짜 `Dialog.numeric`과 `kodi_api.json` 항목을 지웠다. 게이트 6441개(57개 늘었다), 변이 14개 모두 걸림. 범위(일수 1–36500, 제한 1–10000)는 창이 아니라 `Check`가 거절한다(Q15c ①③ 그대로). 실물 Kodi에서만: 숨긴 `<`·`>` 둘레의 포커스 이동(`CGUIWindow::OnMove`), 빈 줄(`[COLOR][/COLOR]`)의 모양.

**Checkpoint**: US1–US5가 각각 동작한다.

---

## Phase 10: User Story 6 - 라이브러리 정리와 자동 업데이트 (Priority: P3)

**Goal**: 정리와 시작 시 자동 업데이트가 PRD §7.4 삭제 규칙대로 동작한다. 동시 쓰기는 PRD §7.1대로 직렬화된다.

**Independent Test**: 파일 삭제, Source 등록 해제, 네트워크 Source 끄기, 빈 마운트 상황에서 정리와 자동 업데이트
결과를 확인한다.

### Tests for User Story 6 ⚠️

- [X] T124 [P] [US6] `tests/integration/test_clean.py`를 작성한다(AC 6, 7, FR-018, FR-019, PRD §7.4.1–§7.4.2).
  - 삭제 대상
    - 접근할 수 없는 파일
    - 소속 Source(`source_root`)가 현재 Source 목록에 없는 레코드: 요약에 따로 표시
    - 중첩 Source(2026-11-12 결정, PRD §7.4.1): `/Photos`와 `/Photos/Trip` 모두에 레코드가 있는 `/Photos/Trip/a.jpg`에서 `/Photos/Trip`을 지우면
      `source_root = /Photos/Trip`인 레코드만 삭제 대상이다. `source_root = /Photos`인 레코드는 남고, 그 파일은 목록에 계속 나온다. 삭제된 레코드를
      가리키던 앨범 구성원은 함께 삭제되고(같은 파일의 다른 레코드가 있어도 옮기지 않음), `/Photos` 소속 레코드가 없던 파일(스캔 때 `/Photos`가
      Source가 아니었거나 제외됨)은 DB에서 사라진다.
    - 정리 전에 `/Photos`를 다시 스캔해도 `/Photos/Trip` 소속 레코드의 소속이 바뀌지 않는다(자동 업데이트의 스캔 단계도 같다).
  - 루트에 접근할 수 없는 Source는 판정하지 않음
  - 빈 루트 Source: 경고 후 동의하면 삭제
  - 요약: 삭제 예정 수, 구성원이 줄어드는 표준 앨범, "빈 앨범 자동 삭제"가 켜졌을 때 함께 삭제될 표준·스마트 앨범
    (연쇄 포함). 꺼지면 이 항목이 없음.
  - 요약을 만들어도 DB가 바뀌지 않음
  - 확인을 거부하면 변경 없음, 승인하면 한 트랜잭션으로 삭제하고 결과 알림
  - 요약 계산, 확인 창, 삭제가 `clean` 쓰기 작업 하나 안에서 일어남. 확인 창이 열려 있는 동안 다른 쓰기 요청은
    대기함. 확인 창은 자동으로 닫지 않음(research R3 6번).
  - 중간 예외 → 전체 롤백
  - 원본 파일 불변
  - 취소(research R15 취소 표): 유효성 검사 중 취소하면 DB 변경 없음. 삭제 단계에서는 취소 버튼이 꺼짐
  - 진행률: 유효성 검사는 확인한 폴더 수 / 폴더 수, 삭제는 삭제한 수 / 대상 수(research R15 표)
  - 구현 완료(2026-11-19, tdd-agent, 게이트 4종 통과, 3029개): `tests/integration/test_clean.py` 39개(+ `test_entry.py`의 `clean` 행동, `test_strings.py` 확대)가 위 항목을 지킨다. 스마트 앨범의 연쇄 삭제 검사는 T119가 없어 아직 못 한다(그때 추가). 변이 22개 모두 검출. 근거와 결정이 필요한 지점은 research R15 addendum(2026-11-19).
- [X] T125 [P] [US6] `tests/integration/test_autoupdate.py`를 작성한다(FR-020, PRD §7.4.3).
  - 자동 업데이트가 꺼지면 아무것도 안 함
  - 켜지면 모든 Source 스캔(제외 규칙 적용) → 삭제 판정
  - 중첩 Source(2026-11-12): 바깥 Source를 스캔하면 안쪽 Source의 레코드도 만들어지므로 안쪽 Source는 폴더를 다시 나열하지 않아도 결과가 같음
    (구현 최적화, research R6). 스캔 단계는 레코드의 소속을 바꾸지 않으므로 삭제 판정이 지워진 Source 소속 레코드를 그대로 찾음
  - 빈 루트 Source는 삭제를 건너뛰고 시작마다 알림
  - "삭제 전 확인"이 켜졌을 때 확인 창에 T124와 같은 요약(함께 삭제될 앨범 포함). 확인 창은 `autoclose=60000`이며,
    시간 초과·"아니요"·창 실패면 삭제하지 않음(research R3 6번).
  - 요약 계산, 확인 창, 삭제가 쓰기 작업 하나 안에서 일어나고, 그동안 다른 쓰기 요청은 대기함
  - 확인이 꺼졌을 때 바로 삭제
  - `DialogProgressBG` 사용
    - 제목 `PictureLib: 1/2 스캔`, `PictureLib: 2/2 정리`
    - 스캔의 폴더 확인 하위 단계(`1/2 스캔 — 폴더 확인`)는 percent `-1`, 스캔 처리와 정리의 각 하위 단계는 0–100
    - 문구에 퍼센트 숫자를 넣지 않음
  - 결과 알림
  - 끝남(2026-11-27, tdd-agent): `tests/integration/test_autoupdate.py` 31개가 위 항목을 지킨다(꺼짐은 라이브러리도 열지 않음, 스캔의 제외 규칙, 지워진 파일·Source의 레코드 삭제와 중첩 Source, 빈 루트와 열 수 없는 Source, 질문의 요약·자동 닫힘·"아니요"·창 실패·확인 끄기, 한 작업 안의 요약·질문·삭제와 대기하는 다른 쓰기, 스캔 실패·Kodi 종료 때 정리 단계 건너뜀, 진행 창 제목과 막대 값의 순서, 퍼센트 문구 없음, 로그 줄, 자격 증명 비노출). 그 밖에 `test_entry.py` 4개(서비스 순서·꺼짐·오류 격리·열 수 없는 라이브러리), `test_clean.py` 2개, `test_scan.py` 1개, `test_kodi_adapters.py` 5개, `test_network_notice.py` 1개, `test_strings.py` 1개로 모두 45개다. 변이는 브리프의 (a)–(j)를 동치 둘을 빼고 모두 시험이 잡았고(동치: 스캔 대상을 동일성 키 루트로 바꿈은 스캔이 소유 루트의 접근 경로로 나열하므로 같고, 성공했을 때 계획 건수를 알림에 쓰는 것은 한 작업 안에서 삭제 건수와 같다) 11종을 더 넣어 모두 잡았다.
- [X] T126 [P] [US6] `tests/integration/test_concurrency.py`를 작성한다(AC 11, FR-003, FR-004, FR-005).
  - 스캔 실행 중 앨범 저장 요청 → 대기 창. 취소하면 저장 안 됨, 기다리면 스캔 뒤 저장.
  - 실행 중 작업 소유 연결을 강제로 버리고 하트비트 만료 → `failed`, 다음 작업 진행
  - 세션 변경(Kodi 재시작) → 남은 작업 `discarded`, 처리된 스캔 배치 유지
  - 쓰기 중 외부 조회 읽기 가능
  - 끝남(2026-11-27, tdd-agent, 시험 7개): 기존 시험(`test_write_jobs.py` 31개, `test_writer.py` 38개, `test_ui_standard_manager.py`, `test_scan.py`)을 네 항목에 맞춰 보니 모두 작은 대역 작업이나 큐 수준에서만 증명되어 있었다. 실제 스캔·앨범 관리자 창의 OK가 부르는 실제 저장·실제 `default.py` 조회를 잇는 시험이 없어서 이것만 더했다. ① 스캔 중 저장 요청을 대기 창에서 취소하면 앨범이 없고 `album_edit`은 `cancelled`, 스캔은 7건 모두 등록. ② 기다리면 스캔이 끝난 뒤 저장되고 구성원 순서가 유지됨(스캔이 먼저 끝나고 저장은 1초 뒤 시작). ③ 같은 세션에서 스캔의 인터프리터가 멈추면 그 행이 `failed`가 되고 다음 저장이 대기 없이 실행됨. ④ 배치 도중 멈춘 스캔은 커밋한 배치(a–d)만 남기고 `integrity_check`·`foreign_key_check`가 정상. ⑤ Kodi를 다시 시작하면 죽은 스캔은 `discarded`이고 다시 스캔하면 빠진 3개만 중복 없이 추가됨. ⑥ Kodi가 멈춘 때 기다리던 저장은 `discarded`로 끝나고 다음 세션의 저장을 막지 않음. ⑦ 스캔이 쓰기 잠금을 쥔 동안 외부 조회가 커밋한 배치만 보여 줌. 모두 처음부터 통과했다(이미 있는 동작의 특성화 시험). 각 시험에 변이 1~3종을 넣어 실패하는 것을 확인했다. 한계: 하트비트가 30초 지나 만료되는 가지와 진짜 `kill`(`finally`를 건너뜀)은 한 프로세스 안에서 흉내 낼 수 없어서 '하트비트 없음' 가지로 대신했다. 30초 가지는 기존 대역 시험이 보이고 진짜 `kill`은 Q21이 본다.

### Implementation for User Story 6

- [X] T127 [US6] T124를 통과시키는 `resources/lib/picturelib/library/clean.py`를 구현한다.
  - `plan_clean(progress)` → `CleanPlan(invalid, orphaned, unreachable_sources, empty_root_sources, affected_albums,
    albums_to_delete)`. 폴더마다 `progress.advance`.
    - `orphaned`는 `picture.source_root`가 현재 Source 루트 집합에 없는 레코드다. 같은 파일의 다른 Source 소속 레코드는 건드리지 않는다
      (PRD §7.4.1).
    - `affected_albums`와 `albums_to_delete`는 `library/deletion.plan_deletion`(T061)으로 구한다.
    - 확인 요약 문구는 `deletion.format_summary`에 정리 전용 항목(Source에 속하지 않는 레코드, 빈 루트 경고)을 더해
      만든다. T124도 같은 함수를 쓴다.
  - `apply_clean(plan, progress)`: 한 트랜잭션. `delete_pictures`와 빈 앨범 규칙 적용. 배치마다 `progress.advance`.
  - `plan_clean` → 확인 창(자동으로 닫지 않음) → `apply_clean`을 `run_write_job("clean", ...)` 하나 안에서 한다
    (research R3 6번).
  - 설정 실행 항목 `clean`을 `entry.py`에 연결한다.
  - 구현 완료(2026-11-19): 실제 이름은 `plan_clean(conn, progress) -> CleanPlan | None`, `apply_clean(job, plan, progress)`, `clean_library()`이고 `CleanPlan(invalid, orphaned, empty_root, unreachable_sources, empty_root_sources, dry_run)`이다(`dry_run`이 `deletion.DeletionPlan`이라 영향받는 앨범·함께 삭제될 앨범이 그 안에 있다). `entry.py`의 `ACTIONS`에 `clean`을 연결했고 `Action` 반환 형식을 `object`로 넓혔다. 삭제 단계는 단추가 없는 `ui.background_progress()`(`DialogProgressBG`)로 보인다(사용자 결정 2026-11-19, Kodi 파이썬의 `DialogProgress`는 취소 단추를 숨길 수 없다). 정리의 빈 루트 흐름(확인 창 하나에 경고 줄)과 하위 폴더를 나열할 수 없을 때 레코드를 무효로 치는 규칙은 구현대로 수용했다(research R15 addendum). T128은 `plan_clean`을 재사용하되 `dry_run`에 빈 루트 레코드가 들어 있으니 빈 루트를 건너뛰도록 다시 계획해야 한다(research R15 addendum 8).
- [X] T128 [US6] T125를 통과시키는 `resources/lib/picturelib/library/autoupdate.py`를 구현하고 `entry.run_service` 시작 시
  호출한다.
  - 스캔과 삭제를 각각 `run_write_job`으로 실행한다.
  - 진행률은 `background_progress()` 하나로 보인다. 단계 이름은 `1/2 스캔`, `2/2 정리`다.
  - 삭제 단계는 `run_write_job("auto_update", ...)` 하나 안에서 요약 계산 → 확인 창(`autoclose=60000`) → 삭제 순서로
    한다. 응답이 없거나 실패하면 다음 시작으로 미룬다(상태 저장 없음, research R3 6번).
  - 구현 완료(2026-11-27, tdd-agent, 게이트 4종 통과, 4262개. 개수는 4210에서 52개 늘었다: 자동 업데이트 45, 동시성 7). `library/autoupdate.py`의 `run()`은 설정이 꺼져 있으면 라이브러리를 열지도 않고 아무것도 하지 않는다. 켜져 있으면 진행 창 하나(`DialogProgressBG`)로 ① `1/2 스캔`: 모든 Source 루트를 접근 경로로 `scan.scan(..., notify=False)` 한 번에 스캔한다(Source가 없으면 건너뜀, 결과가 없으면 거기서 멈춤). ② `2/2 정리`: `auto_update` 쓰기 작업 하나 안에서 `plan_clean(delete_empty_roots=False)` → (설정이 켜져 있으면) `clean.confirm(plan, autoclose=60000)` → `apply_clean`. ③ 결과 알림 하나(스캔의 추가·갱신·실패와 삭제한 레코드 수) 뒤 빈 루트 Source가 있으면 그 알림을 시작마다 따로 보인다. `entry.run_service`는 메뉴 속성 → `_update_library()` → 종료 대기 순서이고 업데이트의 오류는 로그만 남기고 서비스를 멈추지 않는다. 바뀐 기존 코드: `clean.plan_clean`의 `delete_empty_roots`(빈 루트 레코드를 계획과 모의 실행에서 뺌, R15 addendum 8), `clean.confirm`(수동·자동 정리가 같은 질문과 요약), `scan.scan`의 `notify`, `ui.Progress.part`(백그라운드 창 제목이 `PictureLib: 1/2 스캔 — 폴더 확인`처럼 됨, 모달 창은 그대로)와 `shows_notes`(안내를 보일 수 없는 창은 세션당 한 번의 몫을 쓰지 않음: 처음 구현은 쓰고 있어서 고쳤다). 알려진 한계와 결정은 research R15 addendum(2026-11-27)에 있다.
- [X] T129 [US6] T126에서 드러난 결함을 `resources/lib/picturelib/library/writer.py`와
  `resources/lib/picturelib/storage/jobs.py`에서 고친다. 결함이 없으면 이 작업을 완료로 표시한다.
  - 끝남(2026-11-27): T126의 시험 7개가 모두 처음부터 통과해 `writer.py`와 `jobs.py`는 바꾸지 않았다(결함 없음). 알아 둘 점: Kodi가 스캔을 `SystemExit`로 멈추면 작업 행은 `running`으로 남고, 같은 세션의 다음 작업이 `failed`로, 다음 세션의 첫 작업이 `discarded`로 바꾼다(PRD §7.1과 같음).
- [X] T130 [US6] US6 문자열을 `strings.po` 두 언어에 추가한다.
  - 정리 단계 이름("유효성 검사", "삭제"), 자동 업데이트 단계 이름(`1/2 스캔`, `2/2 정리`)
  - 정리 요약(함께 삭제될 앨범 목록 포함), 확인, 결과
  - 빈 루트 경고와 수동 정리 안내
  - 자동 업데이트 진행·결과
  - 일부 완료(2026-11-19): 정리 문자열 30400–30410(영어·한국어)은 T127과 함께 추가했다. 자동 업데이트 문자열(단계 이름 `1/2 스캔`·`2/2 정리`, 진행·결과, 빈 루트 시작 알림)은 T128 때 추가한다.
  - 끝남(2026-11-27): 30411–30415(단계 이름 `1/2 스캔`·`2/2 정리`, 작업 이름 "자동 업데이트", 결과 알림, 빈 루트 시작 알림)를 영어·한국어로 추가했다. 30416–30419는 비어 있다. 결과 알림의 한국어는 스캔을 파일로, 삭제를 레코드로 세는 것을 `tests/unit/test_strings.py`가 지킨다.
- [X] T131 [US6] Tier 2: quickstart Q17–Q21을 확인하고 `specs/001-picturelib/research.md`에 기록한다. T065에서 넘어온 R15의 백그라운드 부분(자동 업데이트·정리 삭제 단계의 스킨 퍼센트와 문구가 겹치지 않음, quickstart §4 R15 행)도 이때 본다.
  - 준비(2026-11-27): 자동 업데이트(T125·T128·T130)와 T126·T129가 끝났다. 사용자 결정(2026-11-27)대로 Q17–Q21과 R15 백그라운드 확인을 한 번에 한다. Q18·Q19는 자동 업데이트가 있어야 해서 이제 할 수 있다. Q20은 수동 스캔의 진행 창이 모달이라 그동안 앨범 관리자를 열 수 없을 것으로 보고(추정) 자동 업데이트의 백그라운드 스캔 중에 하며, Q21은 `kill -9`로 강제 종료한다. 판정은 `kodi.log`의 `auto update:` 줄과 DB(`write_job`, 레코드 수)로 한다(research R15 addendum 2026-11-27).
  - 끝남(2026-11-28, 사용자, 개발 PC Kodi 21.3·Estuary): Q17–Q21과 R15 백그라운드 확인이 모두 통과했다. 추가한 Q18a(자동 업데이트의 삭제 질문, 60초)와 Q21a(자동 업데이트 중 정상 종료)도 통과했다. 결과 표와 근거는 research R15 addendum 2026-11-28. 이 확인에서 실제 Kodi에서만 드러난 결함 셋(종료가 끝나지 않음, 종료하며 닫힌 질문의 "예"로 삭제, 종료 신호 뒤에도 작업 계속)을 TDD로 고쳤다. 사용자 결정으로 알림이 바뀌었다: 0인 건수는 쓰지 않음(모든 건수 알림, 모두 0이면 "변경 없음"), 빈 소스 알림은 짧게 하고 이유는 로그 두 줄에, 표시 시간은 결과 8초·빈 소스 15초(PRD §7.3.1·§7.4.1·§7.4.3). SMB는 서버를 끄는 대신 쓰이지 않는 LAN 주소와 응답 없는 주소의 Source로 시험했다(꺼진 SMB는 오류로 오고 레코드 삭제 0건). 확인 창 마지막 줄이 3~5 px 잘리는 것은 환경 한계로 수용했다. 중첩 Source의 안쪽이 마운트되지 않은 빈 폴더일 때 바깥 Source의 같은 파일 레코드는 지금처럼 삭제 대상으로 둔다(2026-11-28 사용자 결정, 예와 대안은 research R15 addendum 2026-11-28).

**Checkpoint**: US1–US6이 각각 동작한다.

---

## Phase 11: User Story 7 - 가져오기와 내보내기 (Priority: P4)

**Goal**: 내보내기 형식 v1로 라이브러리 레코드와 사용자 앨범을 내보내고, PRD §7.13 충돌 표대로 가져온다.

**Independent Test**: 내보낸 파일을 빈 DB로 가져와 사용자 앨범과 구성원 순서가 복원되는지 확인한다.

**사전 점검과 결정(2026-12-03)**: export-format.md와 PRD §7.13에 반영했다(research R16 addendum). 커밋은 Phase 11을 마친
뒤에 한다(사용자 결정 2026-12-03, 앞서 정한 두 커밋 분할을 대신한다).

### Tests for User Story 7 ⚠️

- [X] T132 [P] [US7] `tests/contract/test_export_format_v1.py`를 작성한다(export-format.md §2, §6, AC 23, 25).
  - 구조와 필드 규칙
    - 시스템 앨범 제외
    - 유효성과 관계없이 전체 사진
    - 필수·선택 필드, 시각 형식. 값이 없는 선택 필드는 쓰지 않음
    - `location_state`와 위치 필드는 현재 위치 설정과 관계없이 DB 값 그대로
    - 구성원 순서. 같은 파일의 두 레코드가 구성원이면 앞의 하나만
    - 스마트 `query`의 앨범 참조는 공개 ID
  - 손상된 앨범(정의를 읽을 수 없음, 공개 ID 형식이 틀림)은 빼고 로그 경고와 결과 건수
  - `pictures[]`는 `key` 오름차순(같으면 `source_root` 오름차순), 레코드마다 한 항목(같은 파일이 여러 Source의 레코드를 가지면 둘 이상),
    `albums[]`는 `created_at`·`public_id` 오름차순(export-format §2). 같은 DB를 두 번
    내보내면 `exported_at` 말고 같음
  - 내보내는 동안 다른 연결이 사진을 추가·삭제해도 파일은 한 시점의 스냅샷
  - 같은 이름의 파일이 있으면 `-2` 접미사. 기록 중 예외·취소 시 대상 폴더에 임시 파일과 부분 파일이 남지 않음
  - 파일 안에 `//...@` 없음
- [X] T133 [P] [US7] `tests/integration/test_import.py`를 작성한다(export-format.md §3–§4, AC 12, 24–26, FR-043–FR-045).
  - 왕복(`tests/contract/test_export_format_v1.py`에 더한다): 내보내기 → 빈 DB 가져오기 → 다시 내보내기. `exported_at`과 사진
    ID를 빼면 같음. 스마트 정의(`rep_date`, 조건별 `join`, 괄호) 포함
  - 시작 전 거부 사례(§3 목록 전부). `query`의 모르는 키는 거부, 다른 곳의 모르는 필드는 무시
  - 위치(§4 "위치" 표): 새 레코드와 기존 레코드 각각에서 파일·레코드 상태와 현재 설정의 조합
  - 스캔 제외 규칙과 비디오 제외 설정은 적용하지 않음
  - 구성원·포스터는 병합 결과 DB 기준(파일의 레코드를 건너뛰어도 DB의 다른 현재 Source 레코드에 연결)
  - 빈 앨범: 만들고 연쇄 삭제하지 않음("빈 앨범 자동 삭제" 켜짐에서도). 결과에 새로 만든 빈 앨범 이름
  - 사진 내용을 읽지 않음. 열리지 않는 Source 루트는 한 번만 확인
  - `system.*` 공개 ID 앨범 행과 사용자 UUID 앨범이 섞인 파일: 형식 검증을 통과하고 `system.*` 행만 무시됨(미리보기와
    로그에 무시 건수). `system.`이 아니면서 UUID도 아닌 공개 ID는 파일 전체 거부(specs-review H-03)
  - 취소(research R15 취소 표): 형식 검증·접근 확인 중 취소하면 DB 변경 없음, 병합 중 취소하면 전체 롤백하고 백업은 남음
  - 미리보기 건수와 확인. 거부하면 변경 없음.
  - 충돌 표의 모든 행
  - 소속 Source가 현재 Source 목록에 없는 레코드: 건너뛰고 미리보기에서 Source 루트 안내(같은 루트 1회). Source를
    추가하지 않음.
  - 같은 `key`에 레코드가 둘(소속 Source가 다름)인 파일: 둘 다 가져옴. 구성원·포스터는 대표 레코드로 풀림(2026-11-12)
  - 접근할 수 없는 사진과 그 구성원·포스터 건너뜀
  - 건수: 결과의 N·M·K·L(export-format §4 "결과"), 미리보기와 로그의 이유별 건수
  - 시작 전 백업 생성. 중간 실패 시 전체 롤백.
  - 이전 `format_version` 변환 훅
  - 파일·폴더 불변
  - 진행률: 형식 검증은 percent `-1`, 접근 확인은 폴더 수 기준, 병합은 레코드 수(사진 + 앨범) 기준(research R15 표)
- [X] T134 [P] [US7] `tests/integration/test_transfer_ui.py`를 작성한다.
  - 설정의 `export`·`import` 동작이 `browse_folder`·파일 선택으로 경로를 받음
  - 진행 창. 결과는 알림이 아니라 OK 대화상자(export-format §1, §4 "결과")
  - 내보내기가 끝나면 대화상자에 레코드·앨범 수. 손상되어 뺀 앨범이 있으면 한 줄 더
  - 내보내기 진행률은 기록한 레코드 수(사진 + 앨범) / 전체이며, 문구에 `NN%`가 없음
  - 쓰기 작업 대기열 경유(import)
  - 가져오기 파일은 `browse_file`에 필터 `".json"`을 주어 고름
  - 가져오기가 끝나면 OK 대화상자에 레코드·앨범 수. 건너뛴 것이 있으면 한 줄 더. 새로 만든 빈
    앨범이 있으면 개수·이름·안내 줄을 더하고 로그에 남김(export-format §4 "결과")
  - 내보내기 중 취소하면 대상 폴더에 파일이 남지 않음

### Implementation for User Story 7

- [X] T135 [US7] T132를 통과시키는 `resources/lib/picturelib/transfer/export.py`를 구현한다(2026-12-03, 6471 passed).
  - `export_library(dest_folder, progress)`: 파일명 `picturelib-export-YYYYMMDD-HHMMSS.json`. 레코드마다
    `progress.advance`.
    - 전체 읽기는 읽기 트랜잭션 하나에서 한다(스냅샷).
    - 쓰기는 `kodi/vfs.write_text_atomic`(임시 파일 → `rename`, 이름 충돌 시 접미사)으로 한다.
    - 배열 순서는 export-format §2를 따른다.
  - 모든 경로는 동일성 키
  - 손상된 앨범은 빼고 로그 경고와 결과 건수(export-format §2)
- [X] T136 [US7] T133을 통과시키는 `resources/lib/picturelib/transfer/importer.py`를 구현한다(2026-12-03, 6646 passed).
  - `load_and_validate(path, progress)` → `ImportPlan`, 취소하면 `None`. 거부는 처음 걸린 곳에서 `ImportRejected(kind,
    where)`. 접근 확인 단계에서 폴더마다 `progress.advance`.
  - `preview(conn, plan, progress)`: 병합을 실행하고 되돌림.
  - `apply_import(job, plan, progress)`: 백업 → 쓰기 잠금을 먼저 잡는 한 트랜잭션. 레코드마다 `progress.advance`.
    - 같은 `(source_root, key)` 레코드는 기존 값 우선, 빈 칸만 보완(위치는 export-format §4 "위치")
    - 앨범 병합, 빈 앨범 유지와 목록
    - 순환은 파일 순서대로 건너뜀
    - 이름 접미사는 `domain/names.with_suffix`
    - 괄호 정리
- [X] T137 [US7] (2026-12-03, 6715 passed) T134를 통과시키는 `resources/lib/picturelib/ui/transfer.py`를 구현하고 `entry.py` 동작 표에 `export`·`import`를
  추가한다.
  - `ExportResult.path`는 고른 폴더를 그대로 담아 자격 증명이 있을 수 있다. 보일 때는 `redact`를 거친다.
  - 가져오기 순서: 진행 창에서 `load_and_validate` → `run_write_job("import", ..., bump_version=False)` 안에서
    `preview` → 확인 창 → `apply_import`. 보고서가 돌아온 때만 라이브러리 버전을 올린다(병합 중 취소는 `None`이고 작업은
    `succeeded`로 끝난다).
  - 알릴 실패: `ImportRejected`의 세 종류, `BackupError`(백업 실패 문구), 읽을 수 없는 `sources.xml`.
- [X] T138 [US7] US7 문자열(30500번대, 30500–30521; 이후 확인창·결과창 수정으로 30527까지)을 `strings.po` 두 언어에 추가한다.
  - 단계 이름("형식 검증", "접근 확인", "병합", "기록"): 30500–30503은 T135·T136에서 추가함
  - 미리보기, 충돌 결과, 건너뜀 이유
  - Source 등록 안내
  - 거부 사유
  - 백업 실패
  - 내보내기·가져오기 결과 대화상자(export-format §1, §4 "결과"). 영어는 세는 명사에 `(s)`
  - 미리보기 확인 창과 거부·백업 실패 알림은 export-format §3, §4 "확인 창"의 문구를 그대로 쓴다
- [X] T139 [US7] Tier 2: quickstart Q22–Q24를 확인하고 `specs/001-picturelib/research.md`에 기록한다.
  - SMB 폴더로 내보내는 시간을 잰다. 내보내기는 레코드마다 `write`를 한 번 부른다(research R16 addendum 2026-12-03).
  - 2026-12-03: Q22–Q24 통과, SMB 내보내기 13.7초 → 약 64 KiB씩 모아 쓰게 고친 뒤 0.6초. 쓰기 실패 문구를 사용자 승인
    문구로 바꿈. 긴 대화상자의 눈 확인 통과(사용자). 그때 확인창·결과창은
    bullet 배치와 줄바꿈으로 바꿨다(export-format §4, research R16 addendum "Tier 2 결과").

**Checkpoint**: 모든 사용자 스토리가 각각 동작한다.

---

## Phase 12: Polish & Cross-Cutting Concerns

**Purpose**: 여러 스토리에 걸친 검증, 현지화, 패키징, 전체 Tier 2

- [X] T242 지연 트랜잭션의 `database is locked`를 고친다(2026-12-03 재현, research R3 addendum). 다른 interpreter가
  작업을 대기열에 넣는 사이에, 읽은 뒤 쓰는 트랜잭션이 기다리지 않고 실패한다. 전체 Tier 2(T146)보다 먼저 한다. 테스트가
  먼저다(tdd-agent).
  - 시작할 때 쓰기 잠금을 잡게(`immediate=True`) 바꿀 곳: `library/albums.py`의 `save_standard`,
    `plan_save_standard`, `save_smart`, `plan_save_smart`, `plan_album_deletion`, `delete_albums`,
    `library/deletion.py`의 `plan_deletion`, `library/remove.py`와 `library/clean.py`의 삭제 트랜잭션.
  - 첫 문장이 쓰기인 트랜잭션(스캔 저장, 스캔 제외 해제)과 읽기만 하는 내보내기는 바꾸지 않는다.
  - 2026-12-03 완료: 위 9곳을 바꿨고 이 밖에 고칠 곳은 없었다. 시험 `tests/integration/test_write_lock_at_start.py`.

- [X] T140 [P] `tests/unit/test_strings.py`(T004에서 만듦)에 다음 검사를 더하고 통과시킨다.
  - 코드와 XML이 참조하는 모든 문자열 ID가 `en_gb`·`ko_kr` 두 파일에 있음
  - 두 파일의 ID 집합이 같음
  - `.py` 안에 사용자에게 보이는 한글·영문 리터럴 문자열이 `ui/`·`lookup/`에 직접 쓰이지 않음(허용 목록 방식)
  - 2026-12-03 완료: 두 파일의 ID 집합 검사는 이미 있었고 나머지 둘을 더했다. 직접 쓴 글은 없었다. 검사가 보지 못하는
    것(소문자 한 단어, 실행 중에 계산하는 ID 등)은 시험의 docstring에 있다.
- [X] T141 [P] `tests/integration/test_no_credentials.py`를 작성하고 통과시킨다(SC-005, AC 10).
  - 인라인 자격 증명 SMB Source로 모든 쓰기 작업을 실행한다: 스캔, 정리, 앨범, 가져오기·내보내기, 슬라이드쇼.
  - 그 뒤 다음 위치에서 자격 증명 문자열을 검색한다.
    - DB 파일 바이트(WAL 포함)
    - 백업 파일
    - 토큰 파일
    - 내보내기 파일
    - fake 로그 전체
    - 모든 `/v1/` 출력
    - 진행 창 `update` 기록 전체
  - 2026-12-03 완료: 결함 없음. 앨범 쓰기는 관리 창을 거치지 않고 같은 쓰기 작업으로 실행한다. 시나리오에 실패하는
    작업이 없어 작업 실패·알림 경로의 redaction은 이 시험이 보지 않는다.
- [X] T142 [P] `tests/integration/test_originals_untouched.py`를 작성하고 통과시킨다(SC-004).
  - 모든 쓰기 작업 전후로 Source 트리의 파일 목록, 크기, 수정 시각, 해시가 같음
  - 2026-12-03 완료: 결함 없음. 로컬 Source와 인라인 자격 증명 SMB Source를 폴더까지 비교한다.
- [X] T143 [P] 개발 도구 `tools/package.py`를 만든다.
  - 최상위 폴더가 `script.picturelib`인 zip을 만든다.
  - **포함 목록(allowlist) 방식**으로 담는다(specs-review H-07). 포함 대상: `addon.xml`, 진입점 4개(`default.py`,
    `service.py`, `context_library.py`, `context_slideshow.py`), `resources/`(아래 제외 규칙 적용), `README.md`,
    `LICENSE.txt`(2026-11-19: `NOTICE.txt`를 합쳐 라이선스 파일은 이것 하나다). 그 밖의 파일은 모두 뺀다.
  - 저장소 루트의 `.gitattributes`(`export-ignore`, T172)는 `git archive`와 GitHub 소스 zip용 제외 목록이다. 이 도구의 포함 목록과 같은 결과(애드온 파일만)를 내야 한다.
  - `resources/` 안에서도 `__pycache__`, `*.pyc`, 이름이 `.`으로 시작하는 파일·폴더는 뺀다.
  - 결과 zip의 파일 목록을 출력한다.
  - 테스트는 `tests/unit/test_package.py`에 먼저 쓴다. 저장소 루트에 `.git/`, `.claude/`, `tests/`, 임의의 숨김 폴더와
    이전 빌드 zip이 있어도 결과 zip에는 포함 목록의 파일만 있고 숨김 항목·`__pycache__`·빌드 결과 자신이 없는지 확인한다.
  - 2026-12-03 완료: `python -I tools/package.py`가 `dist/script.picturelib-<버전>.zip`을 만든다. 포함 목록의 항목이
    하나라도 없으면 만들지 않으므로 저장소에서는 T144(README) 뒤에 만들어진다. `resources/` 안의 숨김 파일을 커밋하면
    `git archive`에는 들어가고 이 zip에는 빠진다(지금은 그런 파일이 없다). T173에서 `icon.png`·`fanart.jpg`를 만들면
    포함 목록에도 넣는다.
  - 2026-12-04 도구 삭제(사용자 결정, T247): 배포는 GitHub Releases의 소스 zip을 쓴다(research R14 addendum 2026-12-04).
- [X] T144 [P] `README.md`를 작성한다.
  - 설치(zip, 심볼릭 링크)
  - 지원 환경과 보증 범위(PRD §9.1): 지원 대상은 Kodi 20 이상의 모든 운영체제이고, 검증은 개발 PC의 Kodi 21.3에서만 했으며,
    그 밖의 환경은 보증하지 않는다
  - 백업에서 복원하는 절차(AC 12, research R16):
    1. Kodi를 종료한다.
    2. `addon_data/script.picturelib/backups/`의 백업 파일을 `MyPictures.db`로 복사한다.
    3. 같은 폴더의 `MyPictures.db-wal`, `MyPictures.db-shm`을 지운다.
    4. Kodi를 다시 시작한다.
  - 외부 조회 계약 링크
  - 제한사항: PRD §7.2 자격 증명·대소문자, 잠긴 Source 결과
  - GeoNames CC BY 4.0 출처
  - 2026-12-06 완료: 한국어판 `docs/README_kr.md`(사용자 작성, Claude와 Codex 검토를 반영)와 영문판 `README.md`(프로젝트
    루트, 배포 ZIP에 들어가는 파일)를 만들었다. 영문판은 Codex가 번역하고 Claude가 한국어판과 구조(헤더 25개, 표 행 30개,
    코드 블록 9개)와 화면 이름(애드온 en_gb 문자열, Kodi 21.3 영어 문자열)을 대조해 다듬은 뒤 사용자가 확인했다. "외부 조회
    계약 링크"는 계약 문서(`specs/`)가 배포 ZIP에 없어서 링크 대신 3장에 조회 경로와 인자를 직접 풀어 썼다. 심볼릭 링크
    설치는 쓰지 않고 git clone으로 바꿨다(1-1).
- [X] T145 `ko_kr` 문자열을 검토한다. 화면 폭 안에 들어가는지, 용어가 PRD와 맞는지 확인하고
  `resources/language/resource.language.ko_kr/strings.po`를 고친다.
  - 진행(2026-12-04, 사용자 결정): 용어를 고쳤다. "Source"를 Kodi 한국어 화면의 "소스"로(문자열 11개와 `addon.xml`의
    한국어 소개 두 줄), 설정 도움말의 "기록"을 "레코드"로(30653, 30654, 30661–30663), 30009와 30506의 문장을 고쳤다.
    30437·30438은 사용자가 한국어를 직접 고쳤고 영어를 맞췄다. 그 문장을 인용한 PRD, 계약, quickstart와 시험도 맞췄다.
    게이트 4종 통과(6784개). **남은 것:** 화면 폭 확인(T146의 실기 화면에서 하고 닫는다).
  - 2026-12-05: 설정 화면(2026-12-04)과 관리 화면(T146 화면 캡처)에서 잘리는 한국어 문구 없음. 긴 알림은 Estuary에서 옆으로
    흐른다.
  - 2026-12-05 완료: 긴 알림은 옆으로 흐르는 대로 둔다(사용자 결정).
- [X] T146 Tier 2 전체: quickstart Q1–Q24와 §4 표 전체를 검증 환경(개발 PC의 Kodi 21.3)에서 실행한다.
  - 잠긴 Source 노출 여부(PRD §9.4)의 결과를 PRD에 반영한다. 판별할 수 없으면 제한사항으로 적는다.
  - 결과를 `specs/001-picturelib/research.md` "미해결 항목" 표와 addendum에 반영한다.
  - 진행(2026-12-04 시작): 실행 기록은 `checklists/tier2-final.md`. 새 시험 프로필에 zip으로 설치해 애드온 열기, 설정
    화면(구조와 한국어 폭), Q1–Q3a를 통과했다. 2026-12-04에 SMB(서버 켠 상태)의 Q4, Q7, R-1과 Q21, 서버 끈 상태의 Q8, Q18, Q19a, Q21a를 통과했다(Q8은 다시 켠 확인까지).
  - 진행(2026-12-04 오후): Q5, Q6, Q9–Q17, Q18a, Q19, Q20, Q22–Q24와 §4의 컨텍스트 메뉴, 수정 시각, 비디오 시간대,
    스캔 제외 glob, multipath, 중첩 Source, 백그라운드 진행, 앨범 제목·목록 갱신, 관리 키를 통과했다. 잠긴 SMB
    Source의 노출은 T246으로 고치고 실기에서 통과했다. 실행하지 않은 행(Q9a–n,
    Q13a–c, Q15 하위 행 등)과 눈 확인 항목은 `tier2-final.md`에 적었다.
  - 2026-12-05 사용자 결정: Q9a–n, Q13a–c, Q15 하위 행은 이전의 사용자 확인으로 갈음한다.
  - 2026-12-05: 제한 Source 안의 열린 Source(T248)와 저장 목록(T249), 대소문자만 다른 제한 Source의 정리(T250)와
    목록·슬라이드쇼(T251)를 실기에서 통과했다.
  - 2026-12-05 완료: 남은 행(프로필별 `sources.xml`, 쓰기 작업 하트비트, `InfoTagPicture`·앨범 목록 모양·사진 미리보기)을
    실행해 통과했다. NFS·SFTP·WebDAV는 서버가 없어 미확인(2026-11-24 사용자 결정, 릴리스 차단 아님).
- [X] T243 유효성 검사: 폴더를 못 읽으면 Source 루트를 한 번 읽고, 루트도 못 읽으면 그 목록에서 그 Source의 나머지 폴더를
  건너뛴다(PRD §7.9, research R13 addendum 2026-12-04). 테스트가 먼저다(tdd-agent).
  - 2026-12-04 완료: `library/validity.py`의 `Folders`, 새 시험 8개, 기존 시험 2개 수정(루트 읽기가 늘어남). 게이트 통과
    (6810개). 서버를 끈 실기 확인은 자동 시험으로 갈음한다(사용자 결정 2026-12-04).
- [X] T244 재귀 슬라이드쇼: 개수 제한이 없는 목록에서 재생할 100건이 확정된 뒤 네트워크 Source의 사진은 확인하지 않고
  넣는다. 재생하는 비디오가 든 폴더는 모두 확인한다(PRD §7.12, research R13 addendum 2026-12-04). 테스트가 먼저다.
  - 2026-12-04 완료: `slideshow/playlist.py`(`TRUST_AFTER`), 새 시험 `tests/integration/test_slideshow_trust.py` 16개. 실기
    (SMB 2,080개·27폴더): 비디오 제외 1.64초(폴더 3, 재생 목록 1,987), 비디오 포함 15.79초(폴더 26, 2,080).
- [X] T245 유효성 검사: SMB Source의 파일은 파일별 `xbmcvfs.exists`로 확인하고, "없음"이면 폴더 목록으로 판정한다. 슬라이드쇼의
  SMB 비디오도 파일별로 확인한다(PRD §7.9·§7.12, research R5·R13 addendum 2026-12-04). 테스트가 먼저다(tdd-agent).
  - 2026-12-04 완료: `Folders`의 파일별 확인과 `validity.files` 측정 줄, 슬라이드쇼의 SMB 신뢰 규칙. 게이트 통과(6837개).
    실기(SMB 2,080개): 2024년 외부 목록 990건 2.88초(이전 16.1초), 슬라이드쇼 비디오 제외 0.62초, 비디오 포함 1.01초.
- [X] T246 제한된 Source(공유 허용 꺼짐, 지금 잠김)를 외부 조회와 재귀 슬라이드쇼에서 없는 것처럼 다루고, 정리가 그 아래
  레코드를 삭제 대상으로 보지 않게 한다(PRD §7.4.1·§9.4, spec FR-060, research R5 addendum 2026-12-04 잠금; 사용자 결정
  2026-12-04). 테스트가 먼저다(tdd-agent). 끝나면 잠근 로컬·SMB Source로 실기 확인한다(T146).
  - 2026-12-04 구현 완료(tdd-agent): 새 시험 `test_restricted_lists.py`, `test_restricted_slideshow.py`,
    `test_restricted_clean.py`와 fake의 잠금·공유 모델. 게이트 통과(6911개). 실기 통과(`checklists/tier2-final.md`).
- [X] T247 배포 패키지 도구(`tools/package.py`, `tests/unit/test_package.py`)를 지우고, 저장소를 GitHub에 올리기 전에 문서와
  시험의 개인 환경 정보(내부망 IP, SMB 공유 이름, 홈 경로, 임시 경로)를 일반 값으로 바꾼다(사용자 요청 2026-12-04).
  - 2026-12-04 완료: 도구와 시험 삭제, README·quickstart의 설치 절차, `.gitattributes` 설명. 추적·새 파일 246개에 내부망
    IP·공유 이름·홈 경로·메일 주소 0건(저작자 표기 `dks`는 둠). GitHub 방식 zip의 실기 설치 통과. 과거 커밋에는
    남아 있어 공개는 새 이력 하나로 한다(사용자 결정, 커밋 요청 뒤).
- [X] T248 제한된 Source 안에 따로 등록한 열린 Source를 외부 조회와 슬라이드쇼에서 보인다: 파일이나 폴더를 담은 가장 안쪽
  Source가 제한되었을 때만 없는 것으로 보고, 제한된 Source 소속 레코드·접근 경로·자격 증명은 쓰지 않는다(PRD §9.4, spec
  FR-060, 사용자 결정 2026-12-05). 테스트가 먼저다(tdd-agent). 끝나면 실기 확인한다.
  - 2026-12-05 완료: 새 시험 `test_restricted_nested_open.py`, 정리 시험 4개. 게이트 통과(6971개). 실기 통과(research R5
    addendum 2026-12-05).
- [X] T249 잠금이 설정됐거나 공유 허용이 꺼진 Picture Source가 하나라도 있으면 외부 목록을 `cacheToDisc=False`로 끝낸다:
  Kodi 사진 창이 저장한 목록은 다시 잠근 뒤에도 애드온 없이 보인다(2026-12-05 실기 재현, research R5 addendum 2026-12-05).
  테스트가 먼저다(tdd-agent). 끝나면 같은 절차로 실기 확인한다.
  - 2026-12-05 완료: 새 시험 `test_list_cache.py`. 같은 절차의 실기에서 저장 목록 없음, 잠긴 항목 0.
- [X] T250 정리(수동·자동 업데이트)는 Kodi처럼 Source 경로를 ASCII 대소문자 구분 없이 맞춰, 제한된 Source가 담을 수 있는 폴더의
  레코드를 판정하지 않는다: 대소문자를 구분해 맞추면 Kodi의 거절을 "파일 없음"으로 읽어 있는 파일의 레코드를 삭제 대상으로
  본다(PRD §7.4.1, spec FR-018, research R5 addendum 2026-12-05, 사용자 결정 2026-12-05). 테스트가 먼저다(tdd-agent). 끝나면
  실기 확인한다. 목록과 슬라이드쇼의 같은 문제는 T251.
  - 2026-12-05 완료: `paths.kodi_refuses`, `clean.py`, fake의 비교. 게이트 통과(7007개). 실기: 수정 전 "삭제 대상: 4레코드"
    재현, 수정 후 삭제 대상 없음, 실제로 치운 파일 1건은 삭제 대상.
- [X] T251 외부 조회와 재귀 슬라이드쇼도 제한된 Source의 경로를 Kodi처럼 ASCII 대소문자 구분 없이 맞춘다(정리와 같은 판정,
  PRD §9.4, spec FR-060, 계약 external-lookup §1, research R5 addendum 2026-12-05, 사용자 요청 2026-12-05). 제한이 없으면
  더 실행하는 것이 없고, 라이브러리를 훑지 않는다. 테스트가 먼저다(tdd-agent). 끝나면 실기 확인한다.
  - 2026-12-05 완료: `representative.hide_below()`의 폴더 표기 탐색, 새 시험 `test_restricted_case.py` 33개. 게이트
    통과(7040개). 실기: 수정 전 폴더 항목 노출 재현, 수정 후 0, 설정 없이 대조하면 다시 나옴. T248과 SMB 잠금 재확인.
- [X] T252 라이브러리에 파일 크기를 저장해(스키마 3) 목록 항목에 준다: Kodi 사진 정보창이 PictureLib 항목의 "파일 크기"를
  0.00 B로 보였다(PRD §4.3·§7.3.1, spec FR-007·FR-012, data-model §3·§6.1·§7, export-format §2, research R20 addendum
  2026-12-05, 사용자 결정 2026-12-05). 기존 레코드는 다음 스캔이 파일을 읽지 않고 채운다. 테스트가 먼저다(tdd-agent). 끝나면
  실기 확인한다.
  - 2026-12-05 완료: 게이트 통과(7084개). 실기: 업그레이드와 백업, 스캔으로 채움(로컬 10,017건 디스크와 일치), 정보창
    102.4 kB, 동영상은 그대로 재생.
- [X] T253 애드온을 설치·활성화한 뒤 라이브러리 파일이 없으면 만들지 묻고, "예"면 모든 Picture Source를 재귀 스캔한다.
  "아니요"면 빈 라이브러리를 만들어 다시 묻지 않는다. 자동 업데이트의 기본값은 꺼짐 그대로다(PRD §7.3.4, spec FR-061,
  research R15 addendum 2026-12-05, 사용자 요청 2026-12-05). 테스트가 먼저다(tdd-agent). 끝나면 실기 확인한다.
  - 2026-12-05 완료: `library/first_run.py`, `entry.py`, 문자열 30416. 게이트 통과(7111개). 실기 통과(quickstart Q25).
- [X] T254 스크립트 동작 `action=update`를 더한다: 자동 업데이트 설정과 무관하게 같은 갱신(스캔과 정리)을 실행해 cron이
  `kodi-send`로 부를 수 있게 한다(PRD §7.4.3, spec FR-062, research R15 addendum 2026-12-05, 사용자 요청 2026-12-05).
  테스트가 먼저다(tdd-agent). 끝나면 실기 확인한다.
  - 2026-12-05 완료: `autoupdate.update()`, `entry.py`, `monitor.ensure()`, 새 시험 `test_update_action.py`. 게이트
    통과(7119개). 실기 통과(quickstart Q26).
- [X] T255 "자동 업데이트 시 삭제 전 확인" 설정의 잠금(자동 업데이트에 의존)을 풀고, 도움말에 `action=update`에도
  적용된다고 적는다(PRD §7.14, spec FR-062, 사용자 결정 2026-12-05). 테스트가 먼저다(tdd-agent). 영어 도움말은 150자 제한에
  맞춰 "Also applies to action=update."로 줄였다.
  - 2026-12-05 완료: `settings.xml`, 문자열 30654. 설정 창의 모양은 실기에서 아직 확인하지 않았다.
- [X] T256 스크립트 동작 `action=update`에 `confirm=true|false` 인자를 더한다. 그 실행에 한해 "자동 업데이트 시 삭제 전
  확인" 설정보다 우선한다(PRD §7.4.3, spec FR-062, research R15 addendum 2026-12-06, 사용자 요청 2026-12-06). 테스트가
  먼저다(tdd-agent).
  - 2026-12-06 완료: `entry.py`, `autoupdate.update(confirm)`, `test_update_action.py`. 게이트 통과(7148개). 실기 통과
    (quickstart Q27).
- [X] T257 설정 "스캔에서 제외"에 토글 "Case sensitive"(`exclude_case_sensitive`, 기본값 꺼짐)를 File (glob) 위에 더하고,
  File (glob)의 기본값을 `folder.jpg`로 바꾼다. 토글은 File (glob)과 Path (glob) 두 패턴의 대소문자 비교를 정한다. 제외 경로
  목록(동일성 키)은 영향이 없다(PRD §7.3.3, spec FR-016, research R20 addendum 2026-12-06, 사용자 요청 2026-12-06).
  테스트가 먼저다(tdd-agent).
  - 2026-12-06 완료: `settings.xml`(#30629, #30679), 두 언어 `strings.po`, `settings.exclude_case_sensitive()`,
    `exclusions.compile_globs`·`compile_path_globs`의 `case_sensitive` 인자(`re.IGNORECASE`), `scan.py`가 설정을 넘김. 게이트
    통과(7238개, Claude가 다시 돌림). 변경 실험 17종을 모두 시험이 잡았다(tdd-agent 보고). 실기 통과(설정 화면의 새 줄과
    스캔, quickstart Q28).
- [X] T147 PRD §10 수용 기준 1–28을 하나씩 대조해 충족 근거(테스트 이름 또는 Tier 2 시나리오)를
  `specs/001-picturelib/checklists/release.md`에 적는다. 미충족 항목은 이 파일에 새 작업으로 추가한다.
  - 2026-12-03 완료: 29·30까지 대조했다. 남은 것은 R-1(SMB 슬라이드쇼와 외부 항목 열기, 실기), R-2(백업 복원 절차,
    실기), R-3(성능 재측정 여부 결정)이다. R-1·R-2는 T146에서 함께 한다. R-2는 같은 날 통과했다. R-3은 2026-12-04에 로컬
    지표를 다시 재서 통과했다(research R19 addendum 2026-12-04).
- [ ] T173 (선택, 사용자 결정 2026-11-19: 지금은 공식 Kodi 저장소에 제출할 계획이 없다. 제출하기로 하면 진행한다) 공식 Kodi 저장소 제출을 준비한다. 점검 결과와 출처는 research R14 addendum 후속(2026-11-19)에 있다. 테스트가 먼저다(tdd-agent).
  - `icon.png`(256x256 또는 512x512, 투명 없는 단색)와 `fanart.jpg`(1280x720, 1920x1080 또는 3840x2160)를 만들고 `addon.xml`에 `<assets>`를 둔다. 직접 만든 이미지로 하고 라이선스를 `LICENSE.txt`에 적는다. `tests/unit/test_gitattributes.py`의 `_ADDON_TOP_LEVEL`에는 이미 이름이 올라 있다.
  - 파일명 규칙: 대문자 이름은 README, COPYING, `LICENSE.txt`와 `resources/skins/Default`만 허용된다. `resources/skins/Default/media/LICENSE-icons.txt`를 소문자 이름으로 바꾸거나 `LICENSE.txt`에 합친다(참조하는 `LICENSE.txt` 항목 2, `addon.xml`, `test_licenses.py`, `test_resources_xml.py`도 함께).
  - `<license>`를 SPDX 식별자로 바꾼다. 선택지 (a) `GPL-2.0-or-later`만, (b) `GPL-2.0-or-later AND MIT AND CC-BY-4.0`, (c) 그대로. 공식 저장소의 add-on은 단일 식별자를 쓴다(research). 소스 파일 머리글(`SPDX-License-Identifier`)은 요구되지 않으며 하려면 스크립트와 지키는 테스트로 한꺼번에 한다. `tests/unit/test_licenses.py`가 `<license>` 문자열을 정확히 지키므로 같이 바꾼다.
  - 로그: 규칙은 debug 수준만 쓰라고 한다. `kodi/log.py`의 `info`·`warning`·`error` 호출 14곳을 `debug`로 낮출지 정한다(오류를 사용자가 못 보게 되는 대가가 있다).
  - 지원 Kodi 버전: Kodi 22 Piers(RC 단계)에서 시험하고, 제출 분기(`piers`)와 `addon.xml`의 `xbmc.python` 버전을 정한다(PRD §9.1은 Kodi 21.3만 보증한다).
  - 압축 데이터 `resources/data/geonames-cities15000.tsv.gz`를 비압축 TSV(약 1 MB)로 바꿀지 정한다(이진 파일 금지 규칙에 걸릴 수 있다).
  - 제출 전 확인: `repo-scripts`와 `repo-plugins` 중 어디에 올릴지(포럼에 문의), 사용자 Source를 읽는 동작이 "프로필 밖 파일 접근" 규칙의 예외 요청이 필요한지, 수동 패키지(T143)와 `.gitattributes`의 결과가 같은지.

---

## Phase 13: 빈 앨범 재정의와 스마트 앨범 Path 조건 (2026-12-07 사용자 요청)

**Purpose**: 빈 앨범을 "결과 0"이 아니라 "구성원 0(표준)·조건 0(스마트)"으로 다시 정의하고(PRD §7.5, spec FR-021), 스마트 앨범에
Path 범주를 더한다(시안 `docs/drafts/path.pdf`). Path 조건은 T260–T264다(결정 2026-12-07, 구현은 커밋 03e82e7).

- [ ] T258 빈 앨범 판정을 결과 사진 수 대신 구성원 수(표준)와 조건 수(스마트, 미디어 유형 조건 제외)로 바꾼다(PRD §7.5,
  §7.4.1, spec FR-021, Clarifications 2026-12-07). 테스트가 먼저다(tdd-agent).
  - 문서는 2026-12-07에 고쳤다: PRD §7.4.1·§7.5·§7.8·§7.11.2·§7.13·§8, spec, data-model §6.1, album-manager-ui, export-format,
    smart-album-query 규칙 5, 두 README.
  - `library/albums.is_empty_album`: 표준은 `album_member` 행이 없을 때, 스마트는 날짜·장소·폴더·앨범 조건이 없을 때(읽을 수
    없는 정의는 지금처럼 빈 앨범이 아니다)만 참이다. 이 판정을 쓰는 연쇄 삭제(사진 삭제, 앨범 삭제와 그 미리보기)와 가져오기의
    "새로 만든 빈 앨범" 알림이 함께 바뀐다.
  - 관리자 저장의 연쇄 삭제를 없앤다: `_delete_if_emptied`, `plan_save_standard`, 두 관리자의 저장 전 확인(30246)과 "연쇄 삭제된
    빈 앨범" 알림(30248), `SaveResult.deleted`. 쓰지 않게 된 문자열은 두 언어 `strings.po`에서 지운다.
  - 표준 관리자 저장에서 FR-054로 뺀 뒤 구성원이 하나도 남지 않으면 "앨범이 비어 있습니다."(30247)로 알리고 저장하지 않는다
    (스마트 관리자는 이미 조건 없음으로 거절한다).
  - 시험: 결과 0이지만 구성원·조건이 있는 앨범이 사진 삭제·앨범 삭제·정리에서 남음, 구성원·조건을 모두 잃은 앨범은 설정이 켜져
    있을 때만 삭제(연쇄 포함), 미디어 유형만 남은 스마트 앨범은 빈 앨범, 저장이 앨범을 지우지 않음, 가져오기의 빈 앨범 이름.
    결과 0 기준을 기대하던 기존 시험은 새 정의에 맞게 고친다.
  - 2026-12-07 구현 완료(tdd-agent, 게이트 4종 Claude가 다시 돌려 통과, 7236개): `is_empty_album(conn, album_id)`(`roots` 인자
    없음), 연쇄 삭제는 더 지울 앨범이 없을 때까지 모든 앨범을 다시 판정, 관리자 저장의 확인·연쇄 삭제·알림과 문자열 30246·30248
    제거, 표준 관리자는 FR-054로 뺀 뒤 구성원이 없으면 `EmptyAlbumError`로 30247을 알리고 저장하지 않음(트랜잭션 되돌림).
    새 시험 `tests/integration/test_empty_album_definition.py`, 기존 시험 9개 파일 수정(결과 0 기준 시험을 새 정의로 바꾸거나 저장
    연쇄 시험을 지움). 변이 실험 9종을 모두 시험이 잡았다.
  - 남은 것: 실기 quickstart Q9o(사용자와 함께). `save_standard`의 빈 목록 거절과 FR-054 거절 뒤 창 상태는 T259에서 고쳤다.


- [X] T259 [US3] 표준 앨범 저장에서 FR-054로 뺀 뒤 구성원이 하나도 남지 않을 때와 구성원 목록이 빈 저장을 다듬는다(PRD §7.11.2,
  spec FR-054, album-manager-ui §3, 사용자 결정 2026-12-07). 테스트가 먼저다(tdd-agent).
  - 관리자가 거절할 때 "앨범이 비어 있습니다."(30247) 대화상자에 사라진 구성원의 이름을 덧붙인다(새 문자열 30249 "편집하는 사이
    삭제되어 빠진 항목: {names}", 이름은 5개까지 쉼표로 나열하고 넘으면 새 문자열 30258 "외 {count}개"; 30250은 이미 "All albums"다). 영어 문구는 구현 때 정했다.
  - 거절한 뒤 창으로 돌아오면 사라진 구성원을 앨범 패널에서 뺀 채로 보인다(다시 저장하면 구성원이 없으므로 앞의 "앨범이 비어
    있습니다."가 뜬다).
  - `save_standard`(라이브러리)는 구성원 목록이 비어 있어도 거절한다(`EmptyAlbumError`). 관리자가 앞에서 막는 것과 중복이다. 구성원
    목록이 비어 있다고 가정한 기존 시험은 구성원이 있는 목록으로 바꾼다.
  - 스마트 관리자는 이번 범위가 아니다(사용자에게 같은 손질을 할지 물었다).
  - 2026-12-07 완료(tdd-agent, 게이트 4종 Claude가 다시 돌려 확인, 7243개): `EmptyAlbumError.members`, `_refused_as_empty`가 패널 라벨로
    이름을 나열하고 패널·편집 상태에서 뺀다, `save_standard`는 빈 목록도 같은 트랜잭션 안에서 거절한다(이름·구성원 그대로). 빈 앨범이
    필요한 시험은 `empty_standard_album` 도우미(저장소 직접 쓰기)로 만든다. 변이 실험 4종을 모두 시험이 잡았다. 알아 둘 점: 거절 뒤
    "바뀌었는가"는 창을 열었을 때와 다른지로 판정하므로, 저장된 앨범이 구성원을 잃으면 취소 때 "변경 내용을 버릴까요?"를 묻고
    새 앨범은 열었을 때와 같아져 묻지 않는다. 지정한 포스터는 거절 때 지우지 않는다(다음 저장이 닿지 않는 포스터를 지운다).


- [X] T260 [US5] 스마트 앨범 정의에 경로 범주를 더한다(PRD §7.8, spec FR-063, 계약 smart-album-query v2, data-model 버전 4, 사용자
  결정 2026-12-07). 테스트가 먼저다(tdd-agent).
  - `domain/smart.py`: 범주 `path`(맨 뒤), 필드 `items`, 연산자 `under`·`in`, 값 검증(동일성 키 경로, 1–2000자, 조건 최대 6),
    `in` 규칙(`path_in_not_alone`: 정의 전체에서 유일한 조건. 미디어 조건은 조건으로 세지 않고 허용), 빈 정의 판정에 `path` 포함, 괄호 최대 3으로
    다섯 범주의 모든 묶음이 표현되는지 시험으로 확인(전수), JSON v2 읽기·쓰기와 v1(다섯 범주) 읽기.
  - `storage/schema.py`·`migrations.py`: 스키마 버전 4(`smart_category`·`smart_condition` 재작성, 기존 행 이동; 외래 키는 켠 채로 임시 표를 거친다,
    백업과 트랜잭션은 기존 마이그레이션 규칙). `storage/smart.py`·`library`의 저장·읽기와 `is_empty_definition`.
  - 내보내기·가져오기: `format_version` 2, v1 파일 가져오기(조건 없는 `path` 범주를 더함), `path_in_not_alone` 위반은 다른 형식 위반처럼
    파일 전체를 거부함(export-format §3). 경로 값은 검사하지 않음(PRD §7.13). 계약 시험 `tests/contract/test_smart_album_query_v1.py`와 내보내기 형식 시험을 v2로 확장.
  - 이 작업은 평가와 화면을 만들지 않는다. `path` 조건이 있는 정의는 T261 전까지 결과가 비어 있어도 된다(저장·왕복만 시험한다).
  - 2026-12-07 완료(tdd-agent, 게이트 4종 Claude가 다시 돌림, 7349개): `domain/smart.py`(범주 `path`, `under`·`in`, 값 규칙 = `identity_key(값) == 값`
    그리고 1–2000자, 최대 6개, `path_in_not_alone`, `SmartQuery.without_path_in_order()`), 스키마 버전 4(`schema.add_path_category`, 임시 표를
    거쳐 두 표를 다시 만들고 모든 스마트 앨범에 `path` 행 추가), JSON v1 읽기·v2 쓰기, 내보내기 `format_version` 2와 가져오기 v1→v2,
    경로 조건이 있는 앨범이 오류 없이 결과 0으로 열리는 임시 평가(`_compile_term`의 `0`, T261이 바꾼다). `ui/smart_edit.py`는 `path` 범주를
    건너뛰고 저장 때 빈 `path`를 붙이도록 최소로 고쳤다(T263 전까지 경로 조건이 든 앨범을 관리자에서 저장하면 그 조건이 빠진다). 괄호 최대 3은
    다섯 범주의 모든 묶음(529가지)이 표현됨을 전수 시험으로 확인했다. 변이 실험 30종을 모두 시험이 잡았다.
- [X] T261 [US5] 경로 조건의 평가와 결과를 만든다(PRD §7.8, §7.10, §7.11.1, §7.12, spec FR-063; T260 뒤). 테스트가 먼저다(tdd-agent).
  - `storage/smart.py`: `under`는 사진의 폴더 경로가 값과 같거나 값 + `/`로 시작하는 레코드(`LIKE` 없이 `substr` 비교, 대소문자 구분,
    NFC), 다른 범주와 결합, 정렬·개수 제한 적용. 중첩 Source는 대표 레코드로 한 번만.
  - `in` 결과: `/v1/folders?path=`와 같은 목록(`storage/browse.py`의 하위 폴더 + 바로 안의 사진, 같은 순서, 제한된 Source 제외).
    `/v1/albums?id=`가 이 목록을 내고 `limit`·`offset`은 사진에만 적용한다(external-lookup). 앨범 목록의 결과 수와 `Check` 결과 수는
    항목 수(폴더 포함, 폴더 2 + 사진 4 = 6). `album_view`의 결과 수도 같다. `in`에 미디어 유형이 있으면 폴더 항목은 늘 넣고 사진·비디오만 그 유형으로
    거른다(수와 목록, `Check`, 슬라이드쇼 목록 모두). `/v1/folders`에 선택 인자 `media=image|video`를 더한다(사진 항목과 폴더 항목의 `count`를
    그 유형으로 거르고, 폴더 항목의 주소에 같은 값을 이어 붙인다. 모르는 값은 무시). "are in" 앨범의 폴더 항목 주소에도 앨범의 미디어 유형을 붙여
    Kodi 자체의 "Recursive slideshow"와 사진 창의 하위 폴더 탐색도 같은 유형만 내게 한다. 계약 시험에 `media`를 더한다.
  - 다른 앨범의 구성원·"앨범" 조건·포스터 후보·자동 포스터는 폴더 바로 안의 사진만. 재귀 슬라이드쇼는 그 폴더의 재귀 슬라이드쇼와 같다
    (`slideshow/launch.py`, 하위 폴더 포함, 경로 오름차순). 시험은 중첩 Source, 제한된 Source, `/Photos`와 `/Photos2`, `%`·`_`가 든 폴더
    이름, 대소문자, NFC·NFD를 포함한다.
  - 2026-12-07 완료(Codex가 두 번에 걸쳐 구현, 첫 실행은 사용량 한도로 끊겨 같은 세션을 재개; 게이트 4종 Claude가 다시 돌림, 7382개; Claude가 평가 SQL과
    lookup·슬라이드쇼 diff를 읽고 스펙에서 쓴 확인 시험 3개와 변이 3종(`/` 경계 제거, NOCASE, `in`을 `under`처럼)을 직접 돌려 통과): `under`는
    `identity_key >= 값 + "/" AND identity_key < 값 + "0"`(인덱스 범위, 대소문자 구분), `in`은 `parent_key = 값`. `/v1/folders`의 `media`, 폴더 항목 주소로
    이어지는 `media`, "are in" 앨범의 `/v1/albums?id=` 목록, 항목 수(폴더 포함), `resolve_album`(바로 안의 사진), `CheckListing`·`check_smart_album_listing`,
    `playlist.build_album`의 "are in" 재귀 목록과 미디어 거름. `slideshow/launch.py`는 바꿀 필요가 없었다. 미디어로 거른 폴더도 썸네일은 첫 이미지(계약 그대로).
    Codex 변이 실험 16종을 모두 시험이 잡았고 선형성 시험 2개(`under` 평가, `in` 항목 수)가 있다.
- [X] T262 [US6] 사라진 폴더의 경로 조건을 지운다(PRD §7.4.1, §7.4.2, spec FR-064, research R6 addendum 2026-12-07; T260 뒤, T261과
  독립). 테스트가 먼저다(tdd-agent).
  - `kodi/vfs.py`에 디렉토리 존재 확인(접근 경로 끝에 `/`를 붙인 `xbmcvfs.exists`; fake도 같은 규칙으로 파일과 디렉토리를 구분해
    답한다)을 더한다. 판정은 `library/clean.py`·`autoupdate.py`(`action=update` 포함)가 쓰며 목록 생성과 스캔은 쓰지 않는다.
  - 사라짐: 경로가 현재 어떤 Source 아래에도 없음(Kodi처럼 ASCII 대소문자 무시), 또는 Source가 접근할 수 있고 비어 있지 않고 제한되지
    않았는데 `exists(경로 + "/")`가 거짓. 폴더가 있으면 안이 비어 있어도 유효. 접근할 수 없는·빈 루트·제한된 Source의 폴더는 판정하지 않음
    (FR-018·FR-020의 같은 판정을 쓴다).
  - 조건 행을 지우고 괄호 정리(data-model §6.3), 조건이 없어진 앨범은 빈 앨범으로 "빈 앨범 자동 삭제" 연쇄(T258). 정리 확인 창과 자동
    업데이트의 삭제 전 확인 창 요약에 "경로 조건이 지워지는 스마트 앨범"을 더한다(새 문자열, 두 언어). 확인을 받지 못하면 아무것도 바꾸지
    않는다. 시험은 원격 Source가 꺼진 경우, 빈 루트, 제한된 Source, 경로가 Source 밖인 경우, "are in"·"are under", 조건이 둘 이상인
    앨범의 괄호 정리, 설정 끔을 포함한다.
  - 2026-12-07 완료(Codex, 첫 실행이 한도로 끊겨 같은 세션을 재개; 게이트 4종 Claude가 다시 돌림, 7408개): `clean.vanished_path`(소스 밖이면 사라짐, 열린 가장
    깊은 소스 아래에서 `vfs.exists(접근 경로 + "/")`가 거짓이면 사라짐, 접근 불가·빈 루트·제한된 소스는 판정하지 않음), `CleanPlan.vanished_paths`,
    `deletion.delete/plan_deletion(path_values)`(조건 삭제 → §6.3 괄호 정리 → 레코드 삭제 → 연쇄, 레코드 0건이어도 연쇄 실행), `smart.path_conditions`/
    `delete_path_conditions`, 새 문자열 30439(요약 줄)·30440(조건만 지운 결과 알림). 레코드가 없어도 조건을 지울 것이 있으면 확인 창을 묻는다. 목록·스캔·삭제·저장·
    가져오기는 판정하지 않는다. Claude의 변이 3종(가장 얕은 루트 선택, 요약의 앨범 이름 중복, 값 접두 일치)을 Codex 시험이 놓쳐 시험 3개를 Claude가 추가했다.
- [X] T263 [US5] 스마트 앨범 관리자의 경로 행과 폴더 선택 창을 만든다(PRD §7.11.3, spec FR-065, album-manager-ui §4; T260, T261 뒤).
  테스트가 먼저다(tdd-agent).
  - `tools/gen_smart_skin.py`의 ID 대역과 스킨 생성을 경로 범주(앨범 아래, 마지막)까지 넓히고 스킨을 다시 만든다. 행은 `[(] 항목 [연산자]
    [경로] [AND/OR 또는 )] [-]`, 연산자 기본 "are under", 값 단추는 앞을 자른 경로(예: 폭 380에 맞춰 끝부분 `…`).
  - 폴더 선택 창(새 `WindowXMLDialog`, 새 스킨 파일): Source 루트 목록에서 시작, 폴더만(폴더 아이콘), `..`, 현재 폴더 선택(Source
    목록에서는 비활성)과 취소, 목록은 `storage.browse`로 만든다.
  - "are in"이면 정렬·개수 제한 컨트롤 비활성(저장값은 기본값), `Check`가 `path_in_not_alone`을 알리고 그 행으로 포커스. `Check` 결과 창은
    "are in"에서 폴더 항목과 사진을 항목 수와 함께 보인다. 문자열은 두 언어(영어 "are under"·"are in", 한국어 "하위 경로에 있음"·"폴더 안에
    있음"은 구현 때 다듬을 수 있다).
  - 2026-12-07 T263a 완료(경로 행·"are in" 규칙·Check 창, 폴더 선택 창은 T263b): Codex가 한도에 걸려 끊긴 중간 결과를 합친 뒤 Claude의 tdd-agent가 마무리했고
    게이트 4종 Claude가 다시 돌림(7527개), 변이 15종과 Claude 변이 2종을 시험이 잡았다. `smart_controls.BASES["path"] = 700`(504↔703, 704↔600 이동), 생성기·스킨 재생성,
    `smart_edit`(범주 `path`, 연산자 `under`·`in`, `path_label`(앞을 자름; 열 폭은 T264 실기 뒤 26), `in`이면 정렬·개수 제한 입력 거절과 `to_query`의 기본값, `in`이 없어지면
    저장해 둔 값 복원, `check_target` 포커스), `smart_manager`(경로 행, 비활성 컨트롤, 거절 대화상자, Check가 `check_smart_album_listing`을 부름), `check_window`(폴더 행
    먼저, 아이콘 `DefaultFolder.png`, 항목 수 제목), 문자열 30366–30370(30359 갱신), 자리표시 `ui/folder_picker.choose_folder`(항상 `None`, T263b가 바꿈).
    고친 버그: `path_label`이 열 폭 대신 글자 수로 재던 것, `SmartEdit._touch`가 `in`일 때 모든 편집을 "변경 없음"으로 돌려주던 것. 실기에서만 확인할 것: 폴더 아이콘과 긴 이름의
    겹침, `DefaultFolder.png` 표시, (36열은 T264 실기에서 380px에 안 들어가 26열로 줄였다) 연산자 단추의 긴 한국어 라벨, 비활성 컨트롤의 모양과 경로에서 정렬로 내려갈 때의 포커스.
    남은 것: T263b(폴더 선택 창).
  - 2026-12-07 T263b 완료(폴더 선택 창; Claude의 tdd-agent, 게이트 4종 Claude가 다시 돌림, 7602개): `ui/folder_picker.py`의 `FolderPickerWindow`와
    `choose_folder(current)`(자리표시 교체), 새 스킨 `script-picturelib-folder.xml`(손으로 쓴 XML), `common.FOLDER_*` 컨트롤 ID, 문자열 30371(제목)·30372(선택 단추;
    사진 소스 목록의 위치 문구는 기존 30243을 씀). Picture Source 목록에서 시작(`current`는 시작 위치를 바꾸지 않음), 폴더만 폴더 아이콘과 개수 라벨, OK로 들어가면 `..`과 하위 폴더,
    `..`로 한 단계 위, 현재 폴더 선택(`Select`, Source 목록에서는 비활성)과 취소·뒤로 가기, 위치 줄은 `path_label`로 앞을 자르고 `redact`를 거침, 제한된 Source도 나옴(관리 창, FR-060),
    항목은 한 번에 `addItems`로 넣고 포커스는 마지막에. 변이 18종을 시험이 잡았다(`redact` 제거 변이는 처음에 놓쳐 시험을 더했다). 실기에서만 확인할 것: 비활성 `Select`를 건너뛴
    화살표 이동(`CGUIWindow::OnMove` 가정), 비활성 단추의 모양, 위치 줄 100열이 1120px에 들어가는지, `DefaultFolder.png`·`DefaultFolderBack.png` 표시, 폴더를 열 때 커서가 맨 위로 가는지,
    큰 라이브러리와 SMB에서 폴더를 열 때의 속도(단계마다 DB를 한 번 엶). 남은 것: T264(실기 Q15j, 사용자와 함께).
- [X] T264 [US5] 문서 마무리와 실기(T260–T263 뒤): quickstart Q15j를 사용자와 함께 실행하고 결과를 research에 기록한다. README 두 개에 경로
  조건 설명을 더한다(영어·한국어). 선택: 가져오기·내보내기 실기(Q22)에 경로 조건이 든 스마트 앨범을 더한다.
  - 2026-12-07 완료(실기는 Claude가 `tier2-claude` 프로필에서 JSON-RPC로 조작하고 화면 캡처를 봤다, 합성 사진뿐; 결과는 research R14 addendum 2026-12-07): Q15j ①②③④⑥⑦⑧ 통과(⑤ 제외),
    Q9o ② 통과, 시작 질문(FR-061)과 기존 정리 흐름 확인. 실기에서 결함 하나를 찾아 고쳤다: 경로 값 단추의 36열이 380 px에 안 들어가 끝이 `...`로 잘렸다 → 26열(`PATH_VALUE_COLUMNS`),
    폴더 창 위치 줄 100열 → 88열, Check 창 폴더 행 이름 폭 800 → 740. 게이트 4종 통과(7602개). 실기에서 아직 안 한 것(자동 시험은 있음): Q15j ⑤(앨범 조건으로 쓰기), Q9o ①③④⑤, T259의 이름 나열,
    가져오기·내보내기, 자동 업데이트/`action=update`의 조건 정리, 꺼진 SMB.


- [X] T265 [US2] 외부 조회 `/v1/albums`에 선택 매개변수 `name`을 더한다(사용자 요청 2026-12-07: 시스템 앨범과 앨범 노드는 지금처럼 `id`로, 사용자 앨범은
  `?name=<이름>`으로 연다; external-lookup §2·§3, PRD §7.10, spec FR-033). 테스트가 먼저다(tdd-agent).
  - `name`은 사용자 앨범(표준·스마트)만 찾는다. 앨범 이름 규칙처럼 앞뒤 공백을 떼고 NFC로 정규화해 대소문자를 무시하고 비교한다(저장소의 이름 키와 같은 규칙을
    쓴다). 시스템 앨범의 표시 이름("All pictures" 등)과 앨범 노드의 이름으로는 찾지 않는다.
  - `id`가 함께 있으면 `id`가 우선이고 `name`은 무시한다. 맞는 앨범이 없으면(빈 `name=` 포함) 성공한 빈 목록과 경고 로그(이름 값은 로그에 남기지 않는다).
  - 결과는 그 앨범의 `id=<공개 ID>` 조회와 같다(`limit`·`offset`, "are in" 앨범의 폴더 목록, `reload` 무시 포함). 앨범 항목의 주소는 그대로 `?id=`다.
  - 시험: 일치(대소문자, NFC·NFD, 앞뒤 공백, 한글, URL 인코딩), 표준·스마트, 시스템 앨범 이름과 노드 이름이 맞지 않음, `id` 우선, 없는 이름·빈 이름, 로그에 이름이
    없음, `limit`·`offset`, 계약 시험(`tests/contract/test_external_lookup_v1.py`)과 라우터 시험.
  - 2026-12-07 완료(Claude의 tdd-agent, 게이트 4종 Claude가 다시 돌림): `storage.readmodels.user_album_row`(`name_key = ?`, 시스템 앨범은 이름이 없어 스키마 CHECK 때문에 맞을 수 없다),
    `library.albums.find_user_album`(`names.cmp_key(names.normalize_name(name))`로 앨범 이름 규칙을 그대로 쓴다. 없으면 이름 없는 경고 한 줄), `lookup/v1._albums`가 `id`가 없을 때만
    `name`을 쓴다(빈 `id=`도 `id`로 본다). 시험 38개와 변이 10종(대소문자, NFC, strip, 시스템 앨범 이름, 이름으로 못 찾을 때 id 대체, name 우선, 빈 id, 로그에 이름, LIKE, name 무시)을
    모두 시험이 잡았다. 문서는 external-lookup §2·§3·§6, PRD §7.10, spec FR-033, 두 README, quickstart Q6a.

- [X] T266 [US1] 손상된 라이브러리 파일을 처리한다(2026-12-08 전체 코드 리뷰, external-lookup §3, research R16 addendum). 테스트가
  먼저다(tdd-agent). SQLite가 손상이나 "데이터베이스가 아님"을 보고하면 `db.DamagedLibraryError`를 내고 모든 진입점이 알림 #30013을
  한 번 띄운다(플러그인 목록은 `succeeded=False`). 파일은 지우거나 덮어쓰지 않는다. 연 뒤의 조회에서 처음 드러나는 손상은 범위 밖이다.
  - 2026-12-08 완료(Claude의 tdd-agent, 게이트 4종 Claude가 다시 돌림).

- [X] T267 [US4] 레코드 삭제가 건수의 제곱으로 느려지는 것을 고친다(2026-12-08 전체 코드 리뷰, research R16 addendum, data-model §7).
  테스트가 먼저다(tdd-agent). 스키마 버전 5가 `album_member(picture_id)`, `album_member(folder_path)` 색인을 더한다. N과 2N 레코드의
  SQLite VM 단계 수 비율이 2.6 미만이어야 한다(수정 전 3.8~3.9, 수정 후 2.1).
  - 2026-12-08 완료(Claude의 tdd-agent, 게이트 4종 Claude가 다시 돌림).

- [X] T268 [US1] 폴더 링크 순환에서 스캔을 멈춘다(2026-12-08 전체 코드 리뷰, 사용자 결정, PRD §7.3.1, research R5 addendum). 테스트가
  먼저다(tdd-agent). 상위 폴더와 (장치 번호, inode)가 같은 폴더는 경고 로그를 남기고 건너뛴다. 번호는 로컬 경로는 `os.stat`,
  `smb://`·`nfs://`는 `xbmcvfs.Stat`으로 읽고, 그 밖의 프로토콜과 번호 0은 검사하지 않는다.
  - 2026-12-08 완료(Claude의 tdd-agent, 게이트 4종 Claude가 다시 돌림). 같은 날 T266~T268을 실제 Kodi 21.3에서 확인했다(로컬
    Source, research R16·R5 addendum). SMB·NFS의 순환 검사는 실기 확인이 남아 있다.

- [X] T269 [US2] 대표 날짜에 파일 수정 시각을 쓴다(2026-12-14 사용자 결정, PRD §7.2, research R8 addendum, data-model §3·§7). 테스트가
  먼저다(tdd-agent). 대표 날짜는 유효한 `taken_at`, 없으면 유효한 `file_mtime`(현지 시각)과 `added_at` 중 이른 쪽이다(유효: 1990-01-01
  00:00:00 이상, `added_at` + 1일 미만, `file_mtime`은 UTC 형식만). 스키마 버전 6이 `picture`를 새로 만들어(구성원·포스터는 임시 표로 보존) `rep_date`를 트리거가 채우는
  저장 열로 바꾸고 기존 행을 채운다. 연도 탐색, 대표 날짜 정렬, 스마트 앨범 날짜 필드, 외부 조회 `picturelib.date`·`year`가 따라 바뀐다.
  - 2026-12-15 완료(Claude의 tdd-agent, 게이트 4종 Claude가 다시 돌림). 같은 날 실제 Kodi 21.3(프로필 `tier2-claude`, 합성 데이터)에서
    마이그레이션과 `picturelib.year`를 확인했다(research R8 addendum의 Tier 2 확인).

- [X] T270 [US6] 정리와 자동 업데이트가 제외 glob 패턴에 맞는 레코드도 삭제한다(2026-12-24 사용자 결정, PRD §7.4.1, §7.4.2, spec FR-018,
  research R20 addendum). 테스트가 먼저다(tdd-agent). 대조는 스캔의 `library/exclusions`를 그대로 쓰고 레코드의 소속 Source 루트
  기준이다. 확인 창에 따로 한 줄(문자열 30441)이 나오고, 자동 업데이트는 삭제 전 확인이 꺼져 있으면 묻지 않고 삭제한다.
  - 2026-12-24 구현 완료(Claude의 tdd-agent). 실기 확인(quickstart Q29)은 남아 있다.

- [X] T271 [US5] "are in" 경로 조건 스마트 앨범에서 정렬을 고를 수 있게 한다(2026-12-25 사용자 요청, PRD §7.8, §7.12, spec FR-063,
  FR-065, 계약 smart-album-query §3 규칙 7). 테스트가 먼저다(tdd-agent). 개수 제한은 그대로 비활성이고 저장하지 않는다.
  - 정렬은 폴더 바로 안의 사진(`/v1/albums?id=`, `Check`, 구성원·"앨범" 조건)과 PictureLib 재귀 슬라이드쇼(모든 깊이의 사진을 한 번에
    정렬)에 적용한다. 하위 폴더 항목은 이름순으로 먼저 오고 `/v1/folders`는 바뀌지 않는다.
  - 이미 저장된 "are in" 앨범의 정렬은 기본값(촬영 시각 오름차순)이라 앨범 목록의 순서는 그대로이고, 재귀 슬라이드쇼의 순서는 경로순에서
    촬영 시각순으로 바뀐다. 실기 확인은 남아 있다.

- [X] T272 [US2] 사진 목록에 Kodi 정렬 방법(기본, 이름, 경로, 크기, 날짜)을 등록한다(2026-12-25 사용자 요청, PRD §7.10, spec FR-066,
  계약 external-lookup §1). 날짜는 촬영 시각이 아니라 대표 날짜다. 테스트가 먼저다(tdd-agent). 실기 확인(quickstart Q30)은 남아 있다.
- [X] T273 [US5] 스마트 앨범 정렬에 "날짜"(대표 날짜, `rep_date`)를 "등록 시각" 위에 더한다(2026-12-25 사용자 요청, PRD §7.8, 계약
  smart-album-query §5). `smart_album.sort_field`의 CHECK를 바꾸는 스키마 버전 7 마이그레이션이 필요하다. 테스트가 먼저다(tdd-agent).
- [X] T274 [US2] 외부 목록의 비디오 항목에서 사진 정보(`InfoTagPicture`)를 뺀다(2026-12-25 사용자 요청, research R12 addendum,
  계약 external-lookup §4, 문서 버전 1.3.1). 태그가 있으면 Kodi가 촬영 시각이 있는 클립을 그림으로 판정해 재생하지 못한다.
  테스트가 먼저다(tdd-agent). 실기 확인 완료(Claude, 임시 프로필, 수정 전후 비교).
- [X] T275 [US2] 스캔이 나열한 폴더마다 `folder.jpg`와 직접 그림 파일의 지문을 `folder_art`에 기록한다(DB 스키마 버전 8,
  data-model §3, 2026-12-26 사용자 요청). 테스트가 먼저다(tdd-agent).
- [X] T276 [US2] 외부 조회 `/v2/`: `/v1/`의 모든 경로, 폴더 항목 아트를 Kodi 폴더 썸네일 순서로, `picturelib.added_at`
  삭제. 애드온 자신의 화면도 `/v2/`를 연다(계약 external-lookup §8, research R12 addendum). 테스트가 먼저다(tdd-agent).
- [X] T277 [US2] 스캔에서 직접 그림 파일이 바뀐 폴더의 4장 모음 캐시를 `Textures.RemoveTexture`로 지운다(계약 §8.2).
  테스트가 먼저다(tdd-agent).
- [X] T278 README에 `/v2/` 주소와 폴더 아트 순서를 쓰고 Kodi 21.3 실기로 T275–T277을 확인한다.
- [X] T279 [US1] File (glob) 기본값에 `*-thumb.*`를 더한다(2026-12-26 사용자 요청, research R20 addendum). 테스트가
  먼저다(tdd-agent).
- [X] T280 [US2] 외부 조회 `/albums` 루트(`/v1/`·`/v2/`)가 앨범 노드 뒤에 사용자 앨범 폴더를 모두 보인다
  (2026-12-26 사용자 요청, external-lookup §2·§6). 테스트가 먼저다(tdd-agent).

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: 의존 없음
- **Foundational (Phase 2)**: Setup 이후. 모든 사용자 스토리를 막는다.
- **US1 (Phase 3)**: Foundational 이후
- **US2 (Phase 4)**: Foundational 이후. 테스트 데이터를 만들 때 US1의 `storage/pictures.py`(T058)를 쓴다. 따라서 T058
  이후에 시작하는 것이 편하다.
- **중첩 Source 변경 (Phase 4a)**: US1, US2 완료 후(2026-11-12 결정을 이미 구현한 US1·US2 코드에 반영). **성능 PoC 1단계를 막는다.**
- **성능 PoC 1단계 (Phase 5)**: US1, US2, Phase 4a 완료 후. **US3 이후를 모두 막는다.**
- **US3 (Phase 6)**: Phase 5 통과 후
- **성능 PoC 2단계 (Phase 7)**: US3 완료 후. **US4 이후를 모두 막는다.**
- **US4 (Phase 8)**: Phase 7 통과 후. 앨범 슬라이드쇼 테스트(T103)가 표준 앨범을 쓰므로 US3이 필요하다.
- **앨범 노드 (Phase 8a)**: Phase 8 이후(사용자 요청 2026-11-26, US5 앞). 앨범 목록 창(T095)과 외부 조회(T077 이후)를 고친다.
- **US5 (Phase 9)**: Phase 7 통과 후. 앨범 목록 화면(T095), `ui/common.py`(T094), 앨범 저장소(T092)를 쓴다.
- **US6 (Phase 10)**: US5 이후. 정리 요약 테스트(T124)가 스마트 앨범의 빈 앨범 연쇄 삭제를 검사한다(specs-review M-06).
- **US7 (Phase 11)**: US3과 US5 이후. 표준·스마트 앨범을 내보내고 가져온다.
- **Polish (Phase 12)**: 모든 스토리 이후

plan.md 권장 순서: US1·US2 → (Phase 4a) → 성능 PoC 1단계 → US3 → 성능 PoC 2단계 → US4 → US5 → US6 → US7 → 마무리

### Within Each User Story

- 테스트 작성 → 예상한 이유로 실패 확인(RED) → 구현 → 통과(GREEN) → 리팩터링 → 커밋 전 품질 게이트 4종 통과
- `domain/` → `storage/` → `library/` → `lookup/`·`ui/` 순
- 문자열은 그 문자열을 쓰는 구현 작업 안에서 추가한다. 스토리의 문자열 작업은 검토와 정리다.
- Tier 2 작업은 그 스토리의 마지막에 한다. 실패하면 AGENTS.md Tier 2 워크플로를 따른다(fake를 고쳐 실패하는 테스트를
  먼저 만든다).

### Parallel Opportunities

- Setup: T002–T006
- Foundational:
  - fake 모듈 T008–T012(T007 이후)
  - 도메인 테스트 T015–T019
  - 저장소 테스트 T024–T027
  - 어댑터 구현 T033–T039
- US1: 테스트 T044–T048, 구현 T052–T054, T056, T057
- US2: 테스트 T066–T070
- US3: 테스트 T086–T090
- US4: 테스트 T103–T105
- US5: 테스트 T112–T116
- US6: 테스트 T124–T126
- US7: 테스트 T132–T134
- 스토리 사이는 순서대로 진행한다(Phase Dependencies). 병렬은 같은 스토리 안의 [P] 작업에 한정한다.

---

## Parallel Example: User Story 1

```bash
# 테스트를 함께 작성한다(모두 실패해야 한다).
Task: "tests/unit/test_exif.py — EXIF 파서 경계 사례"
Task: "tests/unit/test_mp4.py — mvhd creation_time"
Task: "tests/unit/test_exclusions.py — glob 문법과 제외 경로"
Task: "tests/integration/test_sources.py — sources.xml 읽기"
Task: "tests/unit/test_geocode.py — 최근접 도시"

# 서로 독립인 구현을 함께 진행한다.
Task: "resources/lib/picturelib/media/exif.py"
Task: "resources/lib/picturelib/media/mp4.py"
Task: "resources/lib/picturelib/library/exclusions.py"
Task: "resources/lib/picturelib/library/sources.py"
```

## Parallel Example: User Story 2

```bash
Task: "tests/contract/test_external_lookup_v1.py — 계약 v1 전체"
Task: "tests/integration/test_validity.py — 최종 단계 유효성 검사"
Task: "tests/integration/test_system_albums.py — 시스템 앨범 5개"
Task: "tests/integration/test_read_models.py — picture/folder/album view"
Task: "tests/unit/test_router.py — 플러그인 URL 파싱"
```

---

## Implementation Strategy

### MVP (US1 + US2)

1. Phase 1 Setup → Phase 2 Foundational
2. Phase 3 US1: 스캔·등록. Tier 2 Q1–Q4로 확인한다.
3. Phase 4 US2: 외부 조회 v1. Tier 2 Q5–Q8로 확인한다.
4. **멈추고 검증**: 스킨 위젯에 시스템 앨범을 띄울 수 있으면 MVP다.
4a. Phase 4a: 중첩 Source 모델 변경(레코드를 Source마다)을 US1·US2 코드에 반영한다.
5. Phase 5 성능 PoC 1단계로 목표를 확정한다. 이 게이트를 통과해야 다음으로 간다.

### Incremental Delivery

- MVP → US3(표준 앨범) → 성능 PoC 2단계 → US4(슬라이드쇼) → US5(스마트) → US6(정리·자동 업데이트) →
  US7(가져오기·내보내기) → 마무리
- 각 단계 끝의 Checkpoint에서 이전 스토리의 테스트가 모두 통과해야 한다.

---

## Notes

- 모든 구현 작업은 tdd 스킬을 따르고 tdd-agent로 실행한다(헌법 원칙 IV). 테스트 작업은 건너뛰지 않는다.
- [P] 작업은 서로 다른 파일을 고치며 끝나지 않은 작업에 의존하지 않는다.
- 같은 파일을 고치는 작업(`library/albums.py`, `entry.py`, `strings.po`, `addon.xml`)은 작업 ID 순서대로 한다.
- Tier 2와 성능 측정은 개발 PC의 Kodi 21.3에서만 한다. 그 밖의 환경은 보증하지 않는다(PRD §9.1).
- 커밋은 사용자가 직접 한다. 작업이나 논리 묶음이 끝나면 커밋할 시점임을 알린다.
- Tier 2에서 Kodi 동작이 research와 다르면 Kodi C++ 소스로 원인을 찾는다. 그 뒤 research.md에 날짜를 붙인 addendum을
  남기고, 계획이 바뀌면 이 파일에 작업을 추가한다(AGENTS.md).
