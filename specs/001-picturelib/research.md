# Research: PictureLib 0.1.0

**Feature**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-09

설계가 기대는 결정과 그 근거를 모은다. Kodi 동작은 헌법 원칙 V에 따라 Kodi C++ 소스(20.5-Nexus 기준, 필요하면
21.3-Omega 대조)나 PoC([docs/poc.md](../../docs/poc.md))로 확인했다. 소스로만 확인하고 실기기 확인이 남은 항목은
**Tier 2 확인 필요**로 표시하고 [quickstart.md](quickstart.md)에 확인 절차를 둔다. 실행 확인(PoC, Tier 2, 성능 측정)은
개발 PC의 Kodi 21.3에서만 하며 그 밖의 환경은 보증하지 않는다(PRD §9.1).

이 파일은 이후 실기기 버그 조사 기록(AGENTS.md Tier 2 워크플로)도 날짜를 붙여 덧붙인다.

## R1. 실행 환경과 의존성

- **Decision**: Python 문법 하한 3.8, 런타임 의존성은 Python 표준 라이브러리와 Kodi 모듈(`xbmc*`)만 쓴다. EXIF·MP4·
  역지오코딩은 직접 구현한다(R9, R10, R11).
- **Rationale**: Kodi는 플랫폼마다 Python이 다르다. 20.5-Nexus의 `tools/depends`는 Python 3.11.2를 번들하지만 Linux는
  시스템 Python을 쓴다. Kodi 애드온 저장소의 바이너리 모듈(예: Pillow)은 모든 플랫폼에 있지 않다.
- **Alternatives considered**: Pillow(`script.module.pil`) – 플랫폼별 바이너리 문제로 기각. exifread 등 순수 Python
  라이브러리 동봉 – 필요한 태그가 몇 개뿐이라 유지 비용 대비 이득이 작아 기각.

## R2. SQLite 기능 하한과 연결 설정

- **Decision**: Python `sqlite3`를 쓰고 SQLite **3.31** 이상의 기능만 쓴다(생성 열, 윈도 함수, UPSERT, 부분 인덱스).
  `RETURNING`(3.35), `STRICT`(3.37)는 쓰지 않는다. 연결마다 `PRAGMA foreign_keys=ON`, `journal_mode=WAL`,
  `busy_timeout=5000`을 설정한다. 시작 시 `sqlite3.sqlite_version`이 하한보다 낮으면 DB를 열지 않고 알린다.
- **Rationale**: Kodi `tools/depends`는 SQLite 3.39.4를 번들한다(`SQLITE3-VERSION=3390400`). Linux는 시스템 라이브러리를
  쓰며, Kodi 20을 지원하는 배포판(Ubuntu 20.04 = 3.31, Debian 11 = 3.34)이 하한을 정한다. WAL은 쓰기 작업 중에도 읽기
  조회를 허용하라는 PRD §7.1을 만족한다. DB는 로컬 `addon_data`에 있으므로 WAL의 공유 메모리 제약에 걸리지 않는다.
- **Alternatives considered**: rollback journal – 쓰기 트랜잭션 동안 읽기가 막혀 기각.

## R3. 쓰기 작업 직렬화(프로세스 간 조정)

- **Decision**: 쓰기 작업 조정은 DB 안의 `write_job` 표로 한다([data-model.md](data-model.md#write_job)).
  1. 요청자는 `queued` 행을 넣는다. 행에는 현재 Kodi 세션 ID를 기록한다.
  2. 요청자는 자기 행이 가장 오래된 `queued`이고 `running` 행이 없을 때 `BEGIN IMMEDIATE` 안에서 상태를 `running`으로
     바꿔 실행권을 얻는다. 기다리는 동안 "대기 중" 진행 창(취소 버튼 포함)을 보이고 1초마다 다시 확인한다.
  3. 실행 중인 작업의 생존 신호(하트비트)는 DB가 아니라 홈 창 속성 `PictureLib.Job.<id>.Alive`에 2초마다 현재 시각
     (epoch 초)으로 기록한다(2026-11-10 변경, specs-review H-02).
     - 이유: SQLite는 한 번에 한 연결만 쓸 수 있다. 정리·가져오기처럼 30초가 넘는 단일 쓰기 트랜잭션 동안에는 다른
       연결이 `write_job`을 갱신할 수 없다. 홈 창 속성은 같은 Kodi 프로세스의 모든 인터프리터가 공유하고 DB 잠금과
       무관하다.
     - 실패 판정: 다른 확인자는 `BEGIN IMMEDIATE`를 얻은 뒤 속성을 **다시 읽고**, 30초 넘게 갱신되지 않았거나 속성이
       없을 때만 `running` 행을 `failed`(비정상 종료)로 바꾼다. 쓰기 트랜잭션이 길면 확인자는 잠금을 기다릴 뿐이고,
       그동안에도 속성은 갱신되므로 살아 있는 작업을 실패로 보지 않는다.
     - 종료 경쟁 방지: 하트비트 타이머는 `finish`가 커밋된 뒤에 멈춘다. 단일 트랜잭션 작업(정리, 가져오기)은 작업 결과와
       `succeeded` 기록을 같은 트랜잭션에서 커밋한다. 그래서 "데이터는 커밋됐는데 상태는 `running`"인 틈이 없다.
     - 끝난 작업의 속성은 `finish` 뒤에 지운다.
     - **Tier 2 확인 필요**: 작업 스크립트의 보조 스레드(타이머)에서 `Window(10000).setProperty`가 지연 없이 동작하는지.
  4. 세션 ID가 현재와 다른 `queued`·`running` 행은 `discarded`로 바꾼다(Kodi가 종료되면 대기 작업을 버린다).
     - **같은 세션의 죽은 대기 행**(2026-11-11 추가): 대기자가 정리(`_cancel`) 없이 죽으면(예외, Kodi의 스크립트 중단) 그 `queued`
       행이 가장 오래된 대기 행으로 남아 이후 모든 쓰기 작업을 막았다. 세션 ID가 같아 4번이 버리지 않았고, 하트비트가 없어 3번의
       실패 판정도 `running`에만 적용됐다.
     - 대기자도 폴링할 때마다(1초) 자기 행의 하트비트를 쓴다(`writer._try_start`). 확인자는 `BEGIN IMMEDIATE` 안에서 같은 세션의
       `queued` 행의 마지막 하트비트(없으면 `requested_at`)가 30초보다 오래되면(`>`) `discarded`로 바꾼다. `started_at`은 비어
       있고 `finished_at`은 확인 시각이다. 방금 넣은 행은 아직 하트비트가 없으므로 `requested_at`을 기준으로 삼아 지우지 않는다.
     - `running` 행의 판정(하트비트가 없거나 30초 넘게 멈추면 `failed`)과 다른 세션 행의 `discarded`는 그대로다.
     - 알려진 한계: 살아 있는 대기자가 30초 넘게 폴링하지 못하면(예: 시스템 절전 뒤 시계가 튐) 그 행이 `discarded`가 되고,
       대기 창은 사용자가 취소할 때까지 남는다. 같은 상황에서 `running` 작업은 `failed`가 되므로 노출은 같다.
  5. 실제 DB 쓰기는 작업 안에서 짧은 트랜잭션(스캔은 배치 단위)으로 하므로 WAL 읽기는 막히지 않는다.
  6. 삭제 확인이 있는 작업(제거, 정리, 자동 업데이트의 삭제)은 요약 계산 → 확인 창 → 삭제를 **하나의 쓰기 작업 안에서**
     한다(2026-11-09 추가).
     - 요약은 실제 삭제를 시험 실행한 뒤 롤백해 만든다. 대기열 밖에서 하면 다른 쓰기 작업과 SQLite 쓰기 잠금을 다투고,
       요약과 실제 삭제 사이에 DB가 바뀔 수 있다.
     - 확인 창이 열려 있는 동안 다른 쓰기 작업은 대기한다. 하트비트(3번의 홈 창 속성)는 계속 갱신되므로 작업이 실패로
       처리되지 않는다.
     - 사용자가 실행한 제거·정리의 확인 창은 자동으로 닫지 않는다.
     - 자동 업데이트의 확인 창은 `Dialog().yesno(..., autoclose=60000)`으로 연다. 60초 안에 답이 없으면 `False`가
       돌아오므로 "아니요"와 같이 삭제하지 않고 다음 시작 때 다시 묻는다(PRD §7.4.3). 60초는 구현 판단이다.
- **마이그레이션은 이 대기열을 쓰지 않는다**: 대기열 표가 없는 옛 DB에서도 동작해야 하므로 R16의 부트스트랩 절차를
  따른다(specs-review H-06).
- **세션 ID**: `xbmcgui.Window(10000)`의 속성 `PictureLib.Session`에 둔다. 비어 있으면 처음 읽는 쪽이 UUID를 만들어
  넣는다. 홈 창 속성은 Kodi가 재시작할 때 사라진다.
- **Rationale**: Kodi는 애드온 실행마다 같은 프로세스 안에 하위 인터프리터를 만든다(`CPythonInvoker`가
  `Py_NewInterpreter` 호출, `xbmc/interfaces/python/PythonInvoker.cpp`). 그래서 `fcntl`/`lockf` 같은 POSIX 레코드 잠금은
  프로세스 단위라 서로를 막지 못하고, `threading` 잠금은 인터프리터 사이에 공유되지 않는다. SQLite는 한 프로세스 안의
  여러 연결 사이에서도 잠금을 올바르게 처리하므로 조정 수단으로 쓸 수 있다.
- **Alternatives considered**: 잠금 파일 – 하위 인터프리터 사이에서 동작하지 않아 기각. 서비스가 모든 쓰기를 대신 실행
  (IPC) – 서비스가 꺼져 있거나 늦게 시작하면 동작하지 않고 구조가 복잡해져 기각.

### R3 addendum (2026-12-03): 지연 트랜잭션의 `database is locked`(tasks T242)

- **현상**: 지연 트랜잭션(`BEGIN`) 안에서 읽은 뒤 쓰는 동안 다른 interpreter가 DB에 쓰면(작업을 대기열에 넣음) SQLite는
  busy timeout을 기다리지 않고 `SQLITE_BUSY_SNAPSHOT`을 낸다. 다른 연결이 쓰기 잠금을 잡고 있는 순간에도 바로
  `SQLITE_BUSY`다.
- **재현**: 저장소 복사본에서 실행기의 대기열 등록을 첫 쓰기 직전에 끼워 넣었다(SQLite 3.53.3, 가짜 Kodi). 앨범 삭제, 기존
  표준·스마트 앨범 저장, 레코드 삭제(제거·정리)와 각각의 dry run이 실패했다. 새 앨범 저장, 스캔 저장, 스캔 제외 해제처럼 첫
  문장이 쓰기인 트랜잭션은 성공했다. 자동 업데이트의 삭제는 정리와 같은 함수를 쓰며 따로 돌려 보지는 않았다.
- **영향**: 작업이 `failed`로 끝나고 실패 창이 뜬다. 라이브러리는 바뀌지 않는다. 위험한 구간(`BEGIN`부터 첫 쓰기까지)은 개발
  PC에서 10,000레코드·앨범 40개일 때 1 ms 미만이었다.
- **Decision**: 읽은 뒤 쓰는 트랜잭션은 시작할 때 쓰기 잠금을 잡는다(`db.transaction(conn, immediate=True)`, 가져오기와
  같다). 그 순간 대기열에 넣지 못한 작업은 실행기가 1초 뒤 다시 넣는다.
- **수정 확인(2026-12-03)**: 9곳을 바꿨다. 새 시험 9개는 수정 전에 모두 실패했고, 한 곳씩 되돌려도 실패하는 시험이 있다.
  다른 연결이 쓰기 잠금을 0.3초 잡은 상태에서 시작하면 수정 전에는 바로 실패하고 수정 뒤에는 기다렸다 성공한다(복사본에서
  확인). 6739 passed. 실제 Kodi에서는 확인하지 않았다(경합 시점을 만들 수 없다).

## R4. Picture Source 읽기

- **Decision**: Source 정의는 `sources.xml`의 `<pictures>`에서 읽는다. 현재 프로필에 `special://profile/sources.xml`이
  있으면 그것을, 없으면 `special://masterprofile/sources.xml`을 쓴다. 다만 `special://masterprofile/profiles.xml`에서 현재 프로필의
  `<hassources>`가 false(소스를 마스터와 공유)이면 남아 있는 프로필의 파일을 무시하고 마스터의 것만 쓴다(T193, 아래 addendum). `multipath://`는 경로별로 나눈다. `special://`
  경로는 `xbmcvfs.translatePath`로 바꾼다. 가상 경로(`plugin://`, `upnp://`, `addons://`, `*db://`)는 지원하지 않고
  스캔에서 건너뛰며 알린다.
- **Rationale**: `CMediaSourceSettings::GetSourcesFile()`은 프로필에 자체 Source가 있으면 프로필 폴더, 없으면 마스터
  폴더의 `sources.xml`을 쓴다. JSON-RPC `Files.GetSources`는 SMB 자격 증명을 지우므로 실행 시 접근 경로를 만들 수 없다
  (PoC C1a).
- **Tier 2 확인 필요**: ~~자체 Source를 쓰다가 공유로 바꾼 프로필에 옛 `sources.xml`이 남는 경우~~(2026-11-24 확인, 버그 T193으로 고침; 아래 addendum). `Files.GetSources`가
  `sources.xml`보다 1개 더 반환한 원인(PoC 미해결).
- **Alternatives considered**: `Files.GetSources`를 기준 목록으로 쓰고 자격 증명만 `sources.xml`에서 보충 – 원인 모를
  추가 항목 때문에 보류.

### R4 addendum (2026-11-24): Tier 2 Q4, 자격 증명이 어디에 남는가 (tasks T065)

사용자가 측정 프로필에 SMB Source 두 개를 등록해 확인했다. 하나는 `sources.xml`의 경로에 자격 증명을 넣은 `share-1`(Source 이름 `smb-inline`), 하나는 경로에 자격 증명이 없고 Kodi 비밀번호 저장소(`passwords.xml`)를 쓰는 `공유-2`(`smb-outline`)다(PoC 서버, docs/poc.md의 구성과 공유가 반대로 짝지어졌다). 각각 재귀 스캔했고(`share-1` 80레코드, `공유-2` 75레코드), 정리, 표준 앨범 저장, 플러그인 목록 탐색을 지나갔다. 점검은 읽기만 하는 스크립트(`check_credentials.py`, scratchpad, 저장소 밖)로 했다. 비밀번호는 숨겨 입력받고 개수와 파일 이름만 출력한다.
- **DB.** 모든 표의 모든 글자 열에서 `://…@…` 형태의 경로가 0행이다. 비밀번호 문자열은 `MyPictures.db`, `-wal`, `-shm`, `settings.xml`에 0번이다(계정 이름은 로컬 Source의 `/home/<계정>/…` 경로에 들어 있어 세는 의미가 없다).
- **외부 목록.** `plugin://script.picturelib/v1/folders`를 두 단계 읽은 14항목에 자격 증명이 든 경로가 없다. 점검 스크립트의 첫 판은 계정 이름이 `/home/<계정>/`에 들어 있는 로컬 항목 6개를 잘못 걸러 냈고, 계정 이름 검사를 목록에서 뺐다.
- **로그.** 애드온이 쓴 줄(`[script.picturelib]` 접두, 189줄)에는 자격 증명이 든 URL이 없다. 같은 `kodi.log`에서 비밀번호가 보이는 곳은 4줄이고 모두 Kodi 코어의 `CUtil::GetMatchingSource: no matching source found for [smb://계정:비밀번호@…/share-1/…]`다(`<general>` 구성요소, 경로에 자격 증명을 넣은 Source `share-1`의 URL을 `sources.xml`에 적힌 그대로 Kodi가 찍는다). 이 줄은 애드온이 막을 수 없다. 같은 로그의 다른 703줄은 Kodi가 `USERNAME:PASSWORD`로 가려 쓴 줄이다.
- **의미.** PRD §9.4와 AC 10의 "로그"는 애드온이 쓰는 로그 줄이다(`kodi/log.py`가 가린다). Kodi 코어가 디버그 로그에 쓰는 줄은 범위 밖이므로 PRD §9.4에 이를 적었다. 디버그 로그를 남에게 보낼 때는 경로에 자격 증명을 넣은 Source의 줄을 확인해야 한다.
- **한계는 그대로.** 경로에 자격 증명을 넣은 Source의 사진은 외부 목록에서 열면 실패한다(PRD §7.2 제한사항). 이번 점검의 대상이 아니다.
- **자동 시험.** AC 10 전용 시험 `tests/integration/test_no_credentials.py`(T141)는 아직 쓰지 않았다.

### R4 addendum (2026-11-24): Tier 2 R4, 프로필별 `sources.xml`과 옛 파일 (tasks T193)

사용자가 측정 프로필에 Kodi 프로필 둘을 만들어 확인했다: `own`(소스 별도, 데이터베이스 별도)와 `shared`(소스 공유, 데이터베이스 공유). 각 프로필 폴더는 `userdata/profiles/<이름>/`이다.
- **시험 1(`own`, 프로필 자신의 Source).** 프로필에서 Source `tier2-p1`을 등록하고(`own/sources.xml`에 그 Source 하나) 재귀 스캔하니 예상대로 등록됐다. 시작할 때 컨텍스트 메뉴 "PictureLib…"이 안 보였는데, 별도 데이터베이스를 쓰는 프로필은 자기만의 `Addons33.db`를 만들고 거기서 직접 설치한 애드온이 꺼져 있기 때문이다(`own`의 `script.picturelib` `enabled=0`, 마스터는 1). 애드온 > 내 애드온에서 켜자 메뉴가 나왔다. 애드온 코드 문제가 아니라 Kodi의 정상 동작이다.
- **시험 2(`shared`).** 사진 창에 마스터의 Source가 보이고 그 Source를 스캔하면 등록된다. `shared`는 프로필 폴더에 `sources.xml`이 없으므로 마스터의 것으로 되돌아가는 규칙이 맞았다. 이 프로필은 Kodi가 소스 복사를 물을 때 복사하지 않아야 한다(복사하면 프로필 폴더에 사본이 생겨 시험 의미가 없다).
- **시험 3(`own`을 소스 공유로 바꾼 뒤) = 버그 T193.** 프로필 설정에서 소스를 공유로 바꾸면 `profiles.xml`의 `<hassources>`만 false가 되고 `profiles/own/sources.xml`은 디스크에 남는다. Kodi는 마스터의 Source를 보여 주는데(kodi.log: `special://profile/ is mapped to: special://masterprofile/profiles/own/`, `CMediaSourceSettings: loading media sources from special://masterprofile/sources.xml`), 애드온은 파일이 있다는 이유로 남은 파일을 읽어 마스터 Source의 스캔을 "사진 Source에 속하지 않습니다"로 거부했다.
- **원인(Kodi 21.3 소스).** `CMediaSourceSettings::GetSourcesFile()`은 `GetCurrentProfile().hasSources()` 플래그로 `GetProfileUserDataFolder()`(참) 또는 `GetUserDataFolder()`(거짓, 마스터 폴더)를 고르고 파일이 있는지는 보지 않는다. `CProfile::Load`는 `<hassources>`(태그가 없으면 참)와 `<directory>`를 `special://masterprofile/profiles.xml`에서 읽고, 마스터 폴더 아래의 프로필 폴더는 `profiles/<이름>/`처럼 상대 경로로 적힌다. 원래 R4 결정은 이 플래그를 파일 존재로 근사했다.
- **수정.** `library/sources.py`의 `_profile_has_sources()`가 `profiles.xml`에서 `special://profile/`과 같은 폴더를 가진 `<profile>`을 찾아 `<hassources>`를 읽는다(경로는 로컬 경로로 바꿔 정규화해 비교하므로 끝의 `/` 유무, `special://` 표기, 절대 경로, 한글 폴더 이름을 모두 받는다). false이면 마스터의 `sources.xml`만 읽는다. `profiles.xml`이 없거나 깨졌거나 맞는 항목이 없거나 true이면 이전 규칙(프로필 파일이 있으면 그것, 없으면 마스터)을 그대로 쓴다. 이 마지막 부분은 Kodi와 다르다(Kodi는 자기 Source를 쓰는 프로필에서 파일이 없으면 Source 없음으로 본다). 최소 변경을 위해 마스터로 되돌아가는 기존 동작을 안전하게 남겼다.
- **시험.** `test_sources.py`에 15개를 더했다(공유 프로필이 옛 파일을 무시, 별도 프로필은 자기 파일, 파일 없으면 마스터, 공유인데 마스터 파일도 없으면 Source 없음, 마스터 프로필, `profiles.xml`이 없거나 깨졌거나 맞는 항목이 없는 경우, 태그가 없으면 참, 디렉토리 표기 세 가지, 여러 프로필 중 현재 프로필의 항목만 반영, 한글 프로필 이름). 변경 실험 11종 가운데 10종을 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다. 살아남은 하나(마스터로 로그인했을 때만 거짓을 돌려주는 변형)는 마스터에서는 `special://profile`과 `special://masterprofile`이 같은 폴더라 눈에 보이는 차이가 없는 동등 변경이다. `<hassources>`는 "false"라는 글자(대소문자 무시)만 거짓으로 읽는다(Kodi의 `XMLUtils::GetBoolean`은 off, no, 0 같은 표기도 거짓으로 보지만 Kodi 자신이 true/false로 쓴다).
- **알아 둘 점.** 같은 프로필의 소스 설정을 되돌려(공유 → 별도) 옛 파일이 다시 쓰이는 경우는 Kodi와 같다. 프로필마다 `addon_data`의 DB가 따로이므로 `shared`로 스캔한 사진은 마스터의 라이브러리에 들어가지 않는다.
- **시험 3 재확인(2026-11-24, 사용자): 통과.** 소스를 공유로 바꾼 `own`에서 마스터의 `t2-mtime`을 재귀 스캔하니 등록됐다(`own`의 DB에 `tier2/mtime` 3건과 앞서 스캔한 `tier2-p1` 2건).

## R5. 디렉토리 나열과 변경 감지

- **Decision**: 스캔과 폴더 단위 유효성 검사는 폴더마다 JSON-RPC `Files.GetDirectory`를
  `{"directory": <실행 시 접근 경로>, "media": "files", "properties": ["lastmodified", "size"]}`로 한 번 호출한다.
  반환 경로는 쓰지 않고(SMB는 자격 증명이 지워져 있다) 파일명만 취해 루트와 다시 결합한다. 수정 시각은 반환 문자열을 UTC 문자열
  `YYYY-MM-DDTHH:MM:SSZ`로 바꿔 비교한다(Kodi가 현지 시각으로 돌려줘서; T194, 아래 addendum).
- **Rationale**: 파일마다 `xbmcvfs.Stat`을 부르면 SMB에서 왕복이 파일 수만큼 생긴다. `Files.GetDirectory`는
  `CFileUtils::RemoteAccessAllowed`로 경로가 Source 아래인지 검사하며, 자격 증명을 넣은 루트도 목록을 읽었다(PoC C3).
- **성능 PoC에서 확인**: 10,000개 규모의 SMB 스캔 시간(PRD §9.3).
- **Alternatives considered**: `xbmcvfs.listdir` + `xbmcvfs.Stat` – 왕복 횟수 때문에 기각(성능 PoC에서 비교 측정).

### R5 addendum (2026-11-24): Tier 2 R8, 시간대를 바꾸면 모든 파일이 갱신으로 처리되던 문제 (tasks T194)

R8 시험(비디오 촬영 시각과 Kodi 시간대)에서 나온 버그다. 합성 MP4(UTC 2024-05-12 05:30 생성) `clip-a`를 기본 시간대(KST)로 스캔하니 `taken_at`이 14:30:00이었다. Kodi 시간대 설정을 America/New_York로 바꾸고 `clip-b`를 더해 다시 스캔하니 `PERF scan.total … added=1 updated=1`로, 바뀌지 않은 `clip-a`가 갱신으로 처리되어 두 클립이 모두 01:30:00이 되었다.
- **원인.** 스캔은 JSON-RPC `Files.GetDirectory`의 `lastmodified` 문자열을 저장된 `file_mtime`과 그대로 비교했다. Kodi는 이 문자열을 Kodi 시간대의 현지 시각으로 만든다(POSIX 디렉토리 코드의 `FileTimeToLocalFileTime`). Kodi는 시간대 설정을 프로세스 전체의 `TZ`와 `tzset()`으로 적용하므로 애드온의 `time.mktime`과 `time.localtime`도 그 설정을 따른다. 그래서 설정을 바꾸면 모든 파일의 문자열이 달라져 모두 갱신으로 보이고, 비디오의 촬영 시각이 새 시간대로 다시 계산된다. spec FR-055(이미 처리한 비디오의 촬영 시각은 시간대가 바뀌어도 다시 계산하지 않는다)와 어긋난다. 서머타임 전환은 영향이 없다(날짜별 규칙으로 계산).
- **사용자 결정.** 수정 시각을 UTC로 비교하고 저장한다(FR-055 유지, 시간대를 바꾼 뒤 라이브러리 전체를 다시 읽는 낭비 없음). FR-055를 현실에 맞게 고쳐 쓰는 안은 고르지 않았다.
- **수정.** `kodi/jsonrpc.py`의 `_utc_text()`가 `_entry`에서 Kodi의 문자열(`YYYY-MM-DD HH:MM:SS`, 19자)을 현재 시간대로 읽어(`time.mktime`; `strptime`은 항목당 22.5 µs로 몇 배 느려 쓰지 않았다) UTC `YYYY-MM-DDTHH:MM:SSZ`로 내보낸다. 모양이 다르거나 플랫폼이 변환하지 못하는 값은 그대로 둔다. 스캔과 저장소의 논리는 그대로이고 같은 값을 쓴다. 항목당 약 6.6 µs(다시 스캔 예산 약 50 µs의 13%)다. 기존 라이브러리의 `file_mtime`은 현지 시각 문자열이라 고친 뒤 첫 스캔에서 한 번 모든 파일을 다시 읽는다(릴리스 전이라 받아들였다).
- **시험.** 어댑터 변환(서울, 뉴욕 EST·EDT, 모양이 다른 값, 변환하지 못하는 값), 시간대를 서울 → 뉴욕 → 서울로 바꿔도 다시 읽지 않음, 바뀐 한 파일만 다시 읽음, 비디오의 `taken_at` 유지, 저장 값이 UTC, 옛 현지 시각 레코드는 한 번 다시 읽히고 UTC로 저장됨. 변경 실험 14종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다.
- **알려진 한계.** 서머타임이 끝나는 날 같은 현지 시각이 두 번 나오는 한 시간(뉴욕 `2024-11-03 01:30:00` 등)의 파일은 `mktime(isdst=-1)`이 프로세스의 앞선 호출에 따라 두 UTC 중 하나를 고를 수 있다. 그 한 시간의 파일이 1년에 한 번 다시 읽힐 수 있고(시간대가 같으므로 촬영 시각은 같다) 그 밖의 영향은 없다. 항목당 약 1 µs를 더 들여 일관된 쪽(앞선 순간)을 고르는 방법이 있으나 하지 않았다.
- **R8 재시험(2026-11-24, 사용자): 통과.** 옛 `clip-*` 레코드를 지우고 기본 시간대(KST)에서 `clip-a`를 스캔하고(14:30:00), 시간대를 바꾼 뒤 `clip-b`를 더해 다시 스캔하니 `clip-a`는 그대로이고 `clip-b`는 바뀐 시간대로 계산됐다.

### R5 addendum (2026-12-04): SMB의 유효성 검사는 파일 하나씩 (T245)

R5의 "파일마다 확인하면 왕복이 늘어난다"는 전제는 Kodi의 SMB에는 맞지 않는다. 폴더 목록이 파일마다 두 번 묻는다. SMB의
유효성 검사만 파일별 `xbmcvfs.exists`로 바꾼다(스캔은 수정 시각·크기가 필요해 목록을 유지한다). 실측과 결정은 R13 addendum
(2026-12-04).

### R5 addendum (2026-12-04, Tier 2 T146): 잠금 Source와 SMB 파일별 확인

- **증상.** 시험 프로필에 마스터 잠금과 Source 잠금(합성 데이터, 시험 코드)을 걸었다.
  - 잠긴 **로컬** Source: Kodi에서 열면 코드를 묻고, `Files.GetSources`에서 빠진다. 외부 목록의 폴더 항목은 DB 기준이라
    보이지만 열면 사진 0장이다(로그 `validity: cannot list …: Invalid params.`). 코드를 입력해 풀면 9장이 보인다.
  - 잠긴 **SMB** Source: 잠긴 채로 외부 목록에 그 폴더의 사진 3장이 나온다(`validity.files files=3 found=3`).
- **원인(Kodi 21.3-Omega 소스).** `CFileOperations::GetDirectory`는 `CFileUtils::RemoteAccessAllowed`가 거짓이면
  `InvalidParams`다. 그 함수는 경로가 속한 Source가 `LOCK_STATE_LOCKED`이거나 `allowsharing`이 꺼져 있으면 거짓이다
  (`xbmc/utils/FileUtils.cpp`, `xbmc/interfaces/json-rpc/FileOperations.cpp`). 애드온의 폴더 목록은 이 검사를 거치지만 T245의
  `xbmcvfs.exists`는 `CFile::Exists`라 거치지 않는다. T245 전에는 SMB도 폴더 목록이라 잠긴 동안 빠졌을 것이다(전의
  빌드를 실기에서 시험하지는 않았다). `allowsharing`이 꺼진 SMB Source도 같은 길로 지나갈 것으로 보인다(소스로만 확인).
- **판별 가능 여부(PRD §9.4).** 지금 잠겨 있는지는 `Files.GetSources`(잠긴 Source를 뺌)와 `Files.GetDirectory`의 거절로
  알 수 있고, 잠금이 설정돼 있는지는 `sources.xml`의 `lockmode`로 알 수 있다.
- **함께 찾은 것(코드).** ① 폴더·마지막 폴더·날짜·장소·앨범 항목은 확인 없이 DB에서 개수와 대표 사진을 만들어, 로컬
  Source도 잠긴 채로 이름과 썸네일이 나갈 수 있다(화면으로는 보지 않았다). ② `library/clean.py`는 루트가 열리는데 하위
  폴더 목록이 거절되면 그 폴더의 레코드를 무효로 본다. 열린 Source 안에 잠긴 Source가 있으면 바깥 Source의 레코드가 삭제
  대상이 된다.
- **Kodi의 규칙(소스).** `<lockmode>` 요소가 있으면 시작할 때 `LOCK_STATE_LOCKED`다(`MediaSourceSettings.cpp`, 값과
  무관). 코드를 입력하면 `LOCK_STATE_LOCK_BUT_UNLOCKED`가 된다(`GUIPassword.cpp`). `allowsharing`은
  `off`·`no`·`disabled`·`false`·`0`이면 꺼짐이다(`XMLUtils::GetBoolean`). Kodi의 비디오 라이브러리는 연도·배우 같은 묶음에서도
  잠긴 Source의 항목을 빼고 풀리면 보인다(`CGUIPassword::IsDatabasePathUnlocked`).
- **결정(사용자, 2026-12-04).** 제한된 Source(공유 허용 꺼짐은 항상, 잠금은 잠긴 동안)는 외부 조회와 슬라이드쇼에서 처음부터
  없는 것처럼 다룬다. 확인(파일·폴더)도 하지 않는다. PRD §9.4, spec FR-060, tasks T246.
- **검토하고 버린 것.** ① 제한된 SMB Source만 폴더 목록으로 확인(Claude의 처음 추천): 폴더 항목의 이름·썸네일 노출이 남는다.
  ② 잠긴 Source는 풀어도 항상 제외: 잠금을 건 본인도 그 사진으로 앨범과 슬라이드쇼를 쓸 수 없다.
- **구현(T246, tdd-agent).** `library/sources.restricted_roots()`가 판정한다. `Files.GetSources`는 `<lockmode>`가 있을 때만 목록당
  한 번 부르고, 실패하면 잠금이 있는 Source를 모두 숨긴다(경로 없는 경고 로그). 같은 루트를 둘 이상 정의하면 하나라도 빠졌을 때
  제한이다. 숨김은 SQL에서 한다: `representative.hide_below()`가 연결의 임시 표에 폴더 범위를 넣고, `visible(conn)`은 숨길 것이
  있는 연결에서만 조건을 더한다(그 밖에는 전과 같은 SQL). 쓰는 곳은 외부 조회(지정 포스터와 네트워크 안내 포함), 슬라이드쇼
  만들기, `/internal/slideshow`(다시 판정), 정리(제한 루트 아래 폴더는 판정하지 않음)다. 관리 창, 스캔, 가져오기·내보내기는
  부르지 않는다.
- **측정(tdd-agent, 합성 10만 레코드; Claude가 다시 재지 않음).** 숨길 것이 없으면 같다(연도 수 230.2 → 230.3 ms, 전체 사진
  357.9 → 358.2 ms). 루트 하나를 숨기면 질의가 6~22% 늘고, 그때만이다. 버린 것: 항상 붙는 조건(질의마다 1~8%), 조건마다 확인
  질의(앨범 노드의 질의 3번 시험을 깸).
- **선택.** 제한된 Source 안에 둔 열린 Source도 숨긴다(규칙 "경로 아래 전부"; Kodi 자신은 가장 긴 Source를 따라 열어 준다).
  → **2026-12-05에 바뀜**(아래 addendum, T248). 다른 종류(파일, 비디오)의 Source가 같은 경로를 열어 두어도 사진 Source의
  설정을 따른다.
- **실기(2026-12-04).** 로컬·중첩·SMB 잠금과 공유 꺼짐에서 모든 외부 목록·슬라이드쇼에 제한된 것 0건, 정리 삭제 대상 0,
  코드로 풀면 그 Source만 돌아옴(SMB 포함). 결과는 `checklists/tier2-final.md`.
- **애드온 밖에 남는 것.** 풀었을 때 만든 느린 목록의 Kodi 목록 캐시(`endOfDirectory`의 `cacheToDisc` 기본값; 다시 잠근 뒤
  보이는지는 확인하지 않음), 풀었을 때 만든 썸네일(`Textures13.db`), 이미 읽은 위젯. 내용이 모두 숨은 사용자 앨범의 이름(개수
  0)과, 열 수 없는 제한 루트의 정리 안내("접근할 수 없어 검사하지 않은 소스")는 그대로다. 목록 캐시는 2026-12-05에 재현해
  고쳤다(아래 addendum, T249).

### R5 addendum (2026-12-05, Tier 2 T146): 제한된 Source 안의 열린 Source(T248), Kodi의 저장 목록(T249)

- **결정(사용자, 2026-12-05).** ① 제한된 Source 안에 따로 등록한 열린 Source는 보인다. ② 애드온 밖에 남는 노출(저장 목록)을
  고친다. ③ README에는 넣지 않는다.
- **Kodi의 규칙(21.3-Omega 소스).** `CUtil::GetMatchingSource`는 경로에 맞는 Source 가운데 가장 긴 것을 고른다(대소문자 무시).
  `CGUIMediaWindow::GetDirectory`는 저장한 목록(`special://temp/archive_cache/*.fi`)이 있으면 플러그인을 부르지 않는다. 저장은
  목록을 만드는 데 1초가 넘고 `endOfDirectory`의 `cacheToDisc`가 True일 때다(`PluginDirectory.cpp`).
- **재현(실기, 수정 전 빌드, 합성 데이터).** 로컬·중첩·SMB Source를 잠근 프로필에서 마스터 모드(내장 명령 `Mastermode`)로 풀고
  `ActivateWindow(Pictures,<All pictures>,return)` → 목록 저장. 홈 → 다시 잠금 → 같은 목록: 로그 `Loading items`, 애드온 실행
  없음, 창에 잠긴 Source의 항목 18개. 같은 순간 `Files.GetDirectory`(애드온이 답함)에는 0개.
- **T248 구현.** 파일이나 폴더를 담은 가장 안쪽 Source가 제한되었을 때만 없는 것으로 본다. `representative.hide_below()`는 임시
  표에 겹치지 않는 범위(제한 루트의 폴더 범위에서 그 안의 루트 범위를 뺀 것)와 제한 루트를 넣고, 숨기는 연결의 대표 레코드는
  제한 루트 소속이 아닌 것 가운데 고른다. 그래서 제한 Source의 접근 경로와 자격 증명은 항목·확인에 쓰이지 않는다. 숨길 것이
  없으면 SQL은 전과 같다.
  - 따라오는 동작: 안쪽 열린 Source의 파일은 열린 Source 소속 레코드가 있어야 보인다(바깥만 스캔했으면 안쪽을 스캔해야 함).
    표준 앨범의 폴더 구성원이 없는 것으로 보는 폴더를 가리키면, 아래에 열린 Source가 있어도 아무것도 내지 않는다. 3단
    중첩(/A 열림, /A/B 제한, /A/B/C 열림)에서 /A의 개수와 재귀 슬라이드쇼에는 C의 파일이 들어가지만 /A 아래로 훑어서는
    갈 수 없고 루트 폴더 목록의 C로 간다.
- **T249 구현.** 사진 Source 가운데 `<lockmode>`가 있거나 공유 허용이 꺼진 것이 하나라도 있으면(지금 잠김과 무관) 외부 목록과
  `/internal/`을 `cacheToDisc=False`로 끝낸다(`sources.restrictions().possible`). 없으면 전과 같다(T171).
- **측정(tdd-agent, 합성 10만 5천 레코드; Claude가 다시 재지 않음).** 숨기는 연결에서 T246의 SQL보다 1~2% 느리다.
- **실기(2026-12-05).** ① 위 재현 절차: 목록이 저장되지 않고, 다시 잠근 뒤 애드온이 실행되며 잠긴 항목 0. 제한이 없으면 같은
  목록이 저장된다. ② `n-photos`를 잠그고 그 안의 `n-trip`은 열어 둠: 루트 폴더에 `Trip`만, 바깥 루트의 `path=`는 빈 목록, 모든
  외부 목록에서 바깥에만 있는 파일 0, `n-trip` 재귀 슬라이드쇼 4장, 정리는 질문 없이 접근 불가 알림이고 레코드 12,226 그대로.
  코드로 풀면 바깥 파일 2장이 돌아온다. 자격 증명이 다른 SMB의 중첩은 자동 시험만 한다.
- **관찰.** 앞 실행의 저장 목록 하나가 Kodi를 켠 뒤에는 없었다(시작할 때 지우는 것으로 보이며, 그 코드는 읽지 않았다).
- **남는 것.** 잠금이나 공유 꺼짐을 처음 걸기 전에 저장된 목록은 Kodi가 버릴 때까지 읽힐 수 있다. 이미 만든 썸네일, 이미 읽은
  위젯, 내용이 모두 숨은 사용자 앨범의 이름은 그대로다.
- **알려진 구멍(T246부터).** Kodi는 Source 경로를 대소문자를 무시해 맞추지만 애드온의 동일성 키는 구분한다. 제한
  Source `/A/f` 옆에 다른 폴더 `/A/F`가 있거나(Linux), Source 경로의 대소문자가 디스크와 다르면(주로 Windows·macOS) 목록에서
  숨기지 못할 수 있고, 정리는 Kodi가 거절한 폴더를 "파일 없음"으로 읽어 있는 파일의 레코드를 삭제 대상으로 볼 수 있다(소스
  분석). 정리 쪽은 같은 날 재현해 고쳤다(아래 addendum, T250). 목록 쪽도 같은 날 고쳤다(아래 addendum, T251).

### R5 addendum (2026-12-05): 정리가 Source 경로의 대소문자를 Kodi처럼 맞춤 (T250)

- **결정(사용자, 2026-12-05).** 위 구멍 가운데 정리의 잘못된 삭제 대상을 고친다. 내용이 모두 숨어 빈 사용자 앨범의 이름은
  그대로 둔다.
- **Kodi의 규칙(21.3-Omega 소스).** `CUtil::GetMatchingSource`는 두 경로에서 사용자 정보를 지우고 끝에 `/`를 붙여
  `StringUtils::StartsWithNoCase`로 비교한다. `ToLowerAscii`라 ASCII 글자만 접는다(`Ä`와 `ä`는 다르다). 더 긴 Source가
  이기고, 길이가 같으면 앞의 것이다. `CFileUtils::RemoteAccessAllowed`는 그 Source가 잠겼거나 공유 꺼짐이고 다른 종류의
  Source도 열어 주지 않으면 거절한다.
- **원인.** 애드온은 제한 루트가 폴더를 담는지 대소문자를 구분해 봤다(`paths.matching_root`). 바깥 열린 Source의 루트는
  읽히고 그 아래 폴더만 거절되면, 정리는 거절을 빈 목록으로 읽어 그 폴더의 레코드를 모두 무효로 봤다. 자동 업데이트의
  계획도 같은 코드다.
- **재현(실기, 수정 전 설치본, 합성 데이터).** 시험 `sources.xml`에 경로 `.../tier2-nest/photos/trip/day2/`(실제 폴더는
  `Photos/Trip/Day2`)인 공유 꺼짐 Source를 더했다. `Files.GetDirectory`는 `Photos`와 `Photos/Trip`에는 답하고 `Day2`와
  `Day2/Night`는 거절했다. 수동 정리는 "삭제 대상: 4레코드"를 물었다(파일은 모두 있음). "아니요"로 답했다.
- **구현(tdd-agent).** `domain/paths.kodi_refuses(restricted, roots, path)`: ASCII 대소문자를 접어 폴더를 담는 현재 루트
  가운데 가장 긴 것들 중 하나라도 제한이면 참. `library/clean.py`가 `matching_root` 대신 쓴다. 길이가 같은 후보가 여럿이면
  Kodi는 앞의 것만 보지만, 정리는 순서에 기대지 않고 판정하지 않는다(삭제는 의심스러우면 하지 않는다). 제한 루트 소속
  레코드를 판정하지 않는 규칙은 그대로다. fake Kodi의 `remote_access_allowed`도 Kodi와 같은 비교로 고쳤다.
  - 따라오는 동작: 대소문자만 다른 두 Source 가운데 제한된 것이 `sources.xml`에서 앞이면 Kodi는 열린 쪽 루트도 거절하므로,
    정리 안내에 열린 Source가 "접근할 수 없어 검사하지 않은 소스"로 나온다.
- **게이트.** ruff, format, mypy 통과, pytest 7007개 통과(Claude가 다시 돌림). 변경 실험 11종은 시험이 모두 잡았다고
  tdd-agent가 보고했다(직접 다시 돌리지 않음).
- **실기(수정본).** 같은 설정에서 같은 거절, 정리는 질문 없이 "정리할 레코드가 없습니다."(화면 캡처). 대조로 합성 파일
  `Photos/b.jpg`를 잠시 치우면 "삭제 대상: 1레코드"를 물었다("아니요"). 파일과 `sources.xml`을 되돌렸고 레코드 12,226,
  사용자 앨범 7 그대로.
- **남는 것(고치지 않음).**
  - 외부 목록과 슬라이드쇼는 이때 여전히 대소문자를 구분해 제한 루트를 맞췄다(→ 같은 날 T251에서 고침).
  - 애드온은 동일성 키(NFC, 겹친 `/` 접기)를 비교하고 Kodi는 접근 경로의 바이트를 비교한다. 유니코드 정규화만 다른 경로는
    여전히 어긋날 수 있다(시험하지 않음).

### R5 addendum (2026-12-05): 외부 조회와 슬라이드쇼도 Source 경로의 대소문자를 Kodi처럼 맞춤 (T251)

- **결정(사용자, 2026-12-05).** 목록과 슬라이드쇼도 고친다.
- **재현(실기, 수정 전 설치본, 합성 데이터, T250과 같은 설정).** 외부 목록의 폴더에서 4건, 마지막 폴더에서 2건이 `Day2` 쪽
  항목·썸네일이었고, `path=.../Trip`에 `Day2` 폴더가, `path=.../Trip/Day2`에 항목 1개가 나왔다. 로컬 파일의 사진 항목과
  `Trip` 재귀 슬라이드쇼는 유효성 검사(Kodi가 폴더 목록을 거절)로 이미 빠졌다. SMB Source의 파일은 파일별
  `xbmcvfs.exists`로 확인하므로 사진도 나올 수 있다(소스 분석, 재현하지 않음).
- **규칙.** 정리와 같은 `paths.kodi_refuses`를 쓴다. T248의 "가장 안쪽 Source" 판정이 ASCII 대소문자를 구분하지 않게 바뀐다.
  - 길이가 같은 후보 가운데 하나라도 제한이면 순서와 관계없이 숨는다.
  - 대소문자만 다르게 맞는 **더 긴 열린 Source**는 제한 Source 안에서도 보인다(Kodi와 같다, 열린 Source 소속 레코드로만).
    T248에서는 숨었다.
  - 비ASCII 글자의 대소문자는 구분한다.
- **구현(tdd-agent).** `representative.hide_below()`가 제한 루트 이하의 루트마다 라이브러리에 저장된 폴더 표기를
  `identity_key` 인덱스에서 한 후보에서 다음 후보로 건너뛰며 찾고(`_spellings`), 루트와 그 표기를 경계로 숨길 범위를 만든다.
  목록의 SQL은 전과 같고, 제한이 없으면 탐색을 하지 않는다. 루트 폴더 목록은 숨은 폴더 아래의 루트(라이브러리 표기 포함)를
  올린다. `/internal/` 토큰 목록과 네트워크 안내도 같은 판정을 쓴다. 쓰는 곳이 없어진 `paths.matching_root`는 지웠다.
- **측정(tdd-agent, 합성 1만·10만 레코드; Claude가 다시 재지 않음).** 제한이 없으면 실행하는 문장이 전과 같다. 대소문자만
  다른 제한 1개: `hide_below` 0.39 ms(탐색 6회). 제한 4개: 1.1 ms(18회). 라이브러리 크기와 무관하다. 전체 사진 질의는 T248의
  범위와 차이가 흔들림(±10%) 안이다.
- **게이트.** ruff, format, mypy 통과, pytest 7040개 통과(Claude가 다시 돌림). 변경 실험 13종은 시험이 모두 잡았다고
  tdd-agent가 보고했다(직접 다시 돌리지 않음).
- **실기(수정본).** 같은 설정에서 모든 외부 목록(폴더 88, 마지막 폴더 163, 날짜·장소·앨범 노드)에 `Day2` 쪽 0,
  `path=.../Trip/Day2`는 빈 목록. 설정을 빼고 대조하면 폴더 목록에 7건, `path=`에 항목이, `Trip` 슬라이드쇼에 4장(`Day2` 2장
  포함)이 나온다. T248 중첩 시나리오를 다시 돌려 같은 결과, 로컬·중첩·SMB(`smb-b`) 잠금에서 폴더 72·마지막 폴더 156 목록에
  제한된 것 0이고 All pictures에는 열린 `smb-a`의 항목이 나온다. 설정은 되돌렸다.
- **남는 것.**
  - 제한 루트와 대소문자만 다른 이름의 **파일**(폴더가 아님)은 숨기지 않는다(범위가 `루트/`부터다, T248과 같다).
  - 유니코드 정규화만 다른 경로(T250과 같다).
  - 슬라이드쇼 컨텍스트 메뉴가 "Picture Source 안인지" 보는 판정은 대소문자를 구분한다(제한과 무관, "소스 밖" 알림).
  - 대소문자를 구분하지 않는 파일 시스템에서 두 표기의 레코드가 함께 있으면 루트 폴더 목록에 둘 다 나올 수 있다.

### R5 addendum (2026-12-08, T268): 폴더 링크 순환

**문제.** Kodi 21.3은 폴더를 가리키는 링크를 폴더로 나열하고 순환을 검사하지 않는다(`CPosixDirectory`는 링크 대상을 `stat`하고,
`CWin32Directory`는 디렉터리 속성만 본다). 자기 폴더를 가리키는 링크 하나가 있으면 사진 1개가 41건으로 등록되었고(리눅스가 약
40단계에서 경로를 거절한다), 둘이면 스캔이 사실상 끝나지 않는다.

**결정(사용자, 2026-12-08).** 폴더의 (장치 번호, inode)가 상위 폴더 중 하나와 같으면 그 폴더의 항목을 처리하지 않는다. 버린 대안:
링크를 모두 건너뛰기(정상 링크의 사진이 빠지고, Kodi 목록은 링크 여부를 알려주지 않는다), 깊이 제한(중복을 막지 못하고 링크가 둘이면
여전히 멈춘다).

**번호를 읽는 법**(Kodi 21.3, Samba 4.24.4 소스 확인):

- 로컬 경로는 `os.stat`. Kodi의 `CWin32File::Stat`은 inode를 항상 0으로 주지만 Python의 `os.stat`은 NTFS 파일 번호를 준다.
  사용자가 Windows PC에서 정션으로 확인했다(2026-12-08: 원본, 정션, 정션 두 번의 번호가 같고 0이 아님).
- `nfs://`, `smb://`는 `xbmcvfs.Stat`. NFS는 서버의 번호를 준다. libsmbclient는 서버의 파일 번호를 주고, 없으면 경로의 해시를
  만들어 서로 다른 폴더가 같아 보이지 않는다(검사가 듣지 않을 뿐이다). Windows의 SMB는 0이라 검사하지 않는다.
- 그 밖의 프로토콜은 확인하지 않았으므로 번호를 쓰지 않는다.
- Kodi의 Python `Stat`은 `stat`이 실패하면 값을 믿을 수 없으므로, 폴더를 나열하는 데 성공한 뒤에만 읽는다.

**남는 것.** 순환이 아닌 중복(두 링크가 같은 폴더를 가리킴)은 Kodi처럼 둘 다 나온다. 이미 생긴 중복 레코드는 파일이 계속 나열되므로
라이브러리 정리가 지우지 않는다. 네트워크 폴더마다 왕복이 하나 늘며 SMB 성능은 다시 재지 않았다.

**Tier 2(2026-12-08, 개발 PC Kodi 21.3, 프로필 `tier2-claude`, 합성 사진, 로컬 Source).** 통과. `Files.GetDirectory`는 링크를
폴더로 나열했다. 사진 3장 앞에 자기 폴더 링크 둘, 상위로 가는 링크, Source 밖을 거치는 순환을 두고 갱신하니 1.0초에 레코드가 정확히
3건 생겼고 건너뜀 경고가 4줄(순환마다 1줄) 남았다. SMB와 NFS는 실제 Kodi에서 확인하지 않았다.

## R6. 경로 정규화와 경로 표기

- **Decision**: 동일성 키는 다음 순서로 만든다.
  1. `special://`는 실제 경로로 바꾼다.
  2. URL형 경로(`스킴://`)는 자격 증명(`user:pass@`)을 지우고 스킴과 호스트를 소문자로 바꾼다. 포트는 유지한다.
     퍼센트 인코딩은 풀지도 더하지도 않는다(Kodi는 Source 경로와 목록 이름을 인코딩하지 않은 표기로 다룬다).
  3. Windows 로컬 경로(`C:\...`)는 구분자를 `/`로 바꾸고 드라이브 문자를 대문자로 바꾼다.
  4. 후행 구분자를 지우고 전체를 NFC로 정규화한다. 경로 부분의 대소문자는 유지한다.
- 상대 경로(`rel_path`)는 디스크에서 읽은 표기를 `/`로 이어 저장한다. 실행 시 접근 경로는 현재 Source 루트(자격 증명
  포함)에 상대 경로를 루트의 구분자로 이어 만든다.
- 포함 관계는 세그먼트 단위로 판정한다(`root + "/"` 접두사 비교).
- **중첩 Source(결정 2026-11-12, 같은 날 앞선 결정을 대체함)**: 사진 레코드는 **(소속 Source, 파일)** 단위다. 예: Source `/Photos`와
  `/Photos/Trip`이 있으면 `/Photos/Trip/a.jpg`는 두 Source 아래에 모두 있으므로 `source_root = /Photos`인 레코드(`rel_path = Trip/a.jpg`)와
  `source_root = /Photos/Trip`인 레코드(`rel_path = a.jpg`)가 따로 있을 수 있다. PictureLib이 관리하는 것은 파일이 아니라 파일의
  정보이기 때문이다. "가장 긴 루트를 기준 Source로 고른다"는 규칙은 없앤다. 레코드의 `source_root`를 소속 Source라 부른다.
  - **스키마**: `identity_key`는 혼자 고유하지 않고 `UNIQUE (source_root, identity_key)`다. 릴리스 전이라 스키마 버전 1을 그대로
    고친다(마이그레이션 없음).
  - **등록(스캔, 컨텍스트 메뉴 "추가")**: 어느 폴더를 스캔하든 찾은 파일은 그 파일을 포함하는 현재 Source 각각의 레코드가 된다. 제외 판정도
    Source마다 한다. glob은 그 Source 루트 기준 상대 경로에 대조하므로 한 Source에서는 제외되고 다른 Source에서는 등록될 수 있다.
    제외 경로 목록과 비디오 제외는 Source와 무관하다. 파일에 레코드가 이미 있어도 어떤 Source의 레코드가 없으면 그 레코드를 만든다(예: 나중에
    바깥 Source를 추가한 뒤 스캔). 그래서 바깥 Source를 스캔하면 안쪽 Source의 레코드도 만들어지고, 안쪽 Source를 따로 스캔해도 새로 등록할 것이
    없다. 시작 시 자동 업데이트는 다른 Source 안에 있는 Source의 폴더 나열을 건너뛰어 같은 폴더를 두 번 훑지 않을 수 있다(구현 최적화).
  - **Source를 지우면** `source_root`가 현재 Source 목록에 없는 레코드만 정리·자동 업데이트의 삭제 대상이다. 같은 파일의 다른 Source 소속
    레코드는 남는다. 삭제할 때 그 레코드를 직접 가리키던 앨범 구성원과 등록 사진이 남지 않은 폴더 구성원도 지운다(PRD §7.4.1). 삭제 전까지는
    유효성 검사가 그 레코드를 목록에서 빼고 대표 레코드 후보에서도 뺀다. 예: `/Photos/Trip`을 지우면 `source_root = /Photos/Trip`인 레코드가
    지워지고, `/Photos` 소속 `a.jpg` 레코드가 있으면 남는다. 없으면(그 파일을 스캔할 때 `/Photos`가 아직 Source가 아니었거나 glob으로 제외했다면)
    그 파일은 DB에서 사라진다. 지운 Source를 다시 추가해 스캔하면 새 레코드가 만들어진다.
  - **사용자에게는 같은 파일이 한 번만 보인다.** 앨범 결과(시스템·표준·스마트), 폴더·last 폴더·연도·장소 목록과 개수, 외부 조회, 슬라이드쇼는
    같은 `identity_key`의 레코드 중 **대표 레코드**(현재 Source에 속한 것 중 내부 ID가 가장 작은 것) 하나만 쓴다. PRD §7.5의 "같은 사진이 여러
    경로로 포함되어도 한 번만"을 같은 파일에도 적용한 것이다. 표준 앨범의 사진 구성원은 레코드를 가리키며, 그 레코드가 삭제되면 같은 파일의 다른
    레코드가 남아 있어도 구성원은 삭제된다(다른 레코드로 옮기지 않는다. 사용자 결정). 폴더 구성원은 경로를 가리키므로 영향이 없다. 스마트
    앨범은 레코드마다 조건을 평가하고 어느 한 레코드라도 맞으면 그 파일이 한 번 나온다(폴더 1st–5th는 Source마다 다르다).
  - **폴더 탐색은 경로 기준**이다. Source 경계로 나누지 않으며 루트 목록에는 레코드가 있는 현재 Source가 모두 최상위로 나온다. 예: `Trip`은
    최상위에도 `Photos` 아래에도 나오고 두 곳에서 같은 파일이 보이지만, 개수는 파일 수로 센다. `picturelib.folder_path`는 그대로 경로다.
  - **내보내기**: `pictures[]`는 레코드마다 한 항목이고 `(source_root, key)`가 고유하다. 구성원과 포스터는 `key`로 가리키며 가져올 때 대표
    레코드로 풀린다. 소속 Source가 현재 Source 목록에 없는 레코드는 가져올 때 건너뛴다.
  - **확정(2026-11-12, 사용자)**: 위의 등록 규칙(포함하는 모든 현재 Source에 등록), 대표 레코드로 한 번만 표시, 경로 기준 폴더 탐색,
    레코드 단위 앨범 구성원(다른 레코드로 옮기지 않음)을 모두 수용했다. 구현은 tasks.md Phase 4a(T148–T154).
  - **기각한 안**: (1) 파일마다 레코드 하나를 두고 가장 긴 루트를 기준 Source로 삼는 안(앞선 구현·결정). Source를 지우면 바깥 Source가 가진 정보까지
    함께 사라지거나, 재스캔 때 소속이 바뀌어 스캔과 정리의 순서에 따라 결과가 달라진다. (2) 파일마다 `picture` 행을 하나 두고 Source 소속을 별도
    표로 두는 안. 상대 경로와 폴더 단계가 Source마다 달라 표와 질의 변경이 더 크다. (3) 같은 파일을 한 번만 보이게 하는 처리를 하지 않는 안.
    앨범, 슬라이드쇼, "모든 사진"에 같은 사진이 두 번 나온다.
- **Tier 2 확인 필요**: NFS·SFTP·WebDAV에서의 표기와 퍼센트 인코딩, `multipath` 동작(PRD §11.2 경로 표기, 비릴리스 차단).
- **Alternatives considered**: 모든 경로를 퍼센트 디코딩 – Kodi가 이미 디코딩된 표기를 쓰므로 `%`가 든 실제 파일명을
  망가뜨려 기각.

### R6 addendum (2026-11-12): 중첩 Source 구현에서 알게 된 것 (tasks T148–T154)

사진 레코드를 (소속 Source, 파일) 단위로 바꾼 결정의 구현 결과다. 코드는 US1·US2 범위(스캔, 제거, 시스템 앨범, 폴더·날짜·장소 탐색, 외부 조회)까지 바뀌었다.

- **대표 레코드(구현)**: `storage/representative.py`. 현재 Source 루트를 연결 전용 `TEMP TABLE current_root`에 `executemany`로 넣고(값 하나씩 바인딩해서
  SQLite 3.31의 변수 999개 한도에 걸리지 않는다. 1201개 루트로 시험), 모든 조회의 WHERE에 `source_root`가 현재 Source이고 같은 `identity_key`의
  현재 Source 레코드 중 `id`가 더 작은 것이 없다는 조건(`NOT EXISTS`)을 붙인다. WHERE에 있으므로 정렬·`LIMIT`·`count(*)` 앞에서 적용된다.
  `older.source_root` 앞의 단항 `+`가 필요하다. 없으면 SQLite가 `(source_root, identity_key)` 인덱스를 현재 루트마다 조회해 루트 1202개에서 목록 하나에
  3.5 s, 있으면 22 ms였다(성능 시험이 이를 고정한다). 루트 목록은 대표 후보 조건 없이 "현재 Source" 조건만 쓴다. 바깥 Source 뒤에 추가한 안쪽 Source는
  레코드는 있어도 대표 레코드는 없을 수 있지만 루트여야 하기 때문이다. `json_each`는 SQLite 3.31에서 보장되지 않고 `GROUP BY`는 정렬 열을 다시 조인해야 해서 쓰지 않았다.
- **개발 PC 기준선**(파일 10,000개, 그중 1,000개가 레코드 둘, 레코드 11,000개. 대표 레코드 처리 전 → 후. 게이트 측정이 아니라 `storage` 함수 직접 호출의 참고값): 모든 사진 id 24.7 → 32.5 ms,
  최근 추가(100) 10.6 → 20.4 ms, 무작위(100) 16.9 → 32.5 ms, 폴더 루트 목록 31.0 → 34.0 ms, `child_folders` 30.4 → 34.7 ms, last 폴더 49.4 → 48.0 ms,
  연도 50.3 → 50.2 ms. **`result_count`는 앨범마다 0.8 → 17 ms**다. `(media_type, rep_date)`의 커버링 인덱스 스캔을 쓰지 못하고 표에서 `source_root`와
  `identity_key`를 읽기 때문이다. `/v1/albums`가 이를 다섯 번 부르므로 **성능 게이트(T084)에서 먼저 볼 지점**이다. 미달이면 `(media_type, rep_date, source_root,
  identity_key)` 같은 커버링 인덱스를 검토한다(스키마 변경).
- **조회 함수 서명**: 현재 Source 루트 집합(`Collection[str]`)이 항상 둘째 매개변수다(`browse.*(conn, roots, ...)`, `readmodels.folder_view(conn, roots, key)`,
  `folder_views(conn, roots, keys)`, `album_view`, `system_albums.system_album_ids`·`result_count`, `albums.resolve_album`·`album_list`, `Resolver`).
  US3·US5의 앨범 종류 등록은 이 서명을 따라야 한다. `lookup/v1.py`는 요청마다 `sources.xml`에서 읽은 `request.roots`를 넘긴다.
- **스캔 구현 결정**: (1) 스캔 요약의 추가·갱신·제외·실패 수는 처음 구현에서 레코드(Source, 파일 쌍) 단위였으나 사용자 결정(2026-11-12)으로 **파일 단위**가 됐다(T155,
  PRD §7.3.1). 파일마다 결과 하나이며 추가 > 갱신 > 실패 > 변경 없음 > 제외 순으로 우선한다. 쓰기가 필요한 추가·갱신은 배치 커밋 뒤에 세고(한 파일의 두 레코드가 다른
  배치에 들어가도 한 번만), 쓰기가 없는 결과(제외·실패·변경 없음)는 판정할 때 센다. 취소하면 커밋된 레코드가 있는 파일은 그 레코드의 결과로 센다. 알림은 숫자 뒤에
  "파일"(영어 "files")을 붙이고 실패만 "건"("items")이다(나열하지 못한 폴더와 어떤 Source에도 없는 대상이 들어가서). `scan.total`의 `added`·`updated`·`excluded`·`failed`
  는 같은 파일 단위이고 `pictures=`와 `scan.batch`의 `files=`는 아직 레코드를 센다. 삭제 요약과 제거·정리 결과는 레코드 단위이며 "레코드"("records")를 붙인다(T156, PRD §7.4.2).
  (2) 비디오 제외는 파일 단위로 판정한다. 어느 Source에 이미 등록된 비디오는 새것이 아니라서
  나중에 추가한 Source의 레코드도 만들어진다. (3) 폴더는 그 폴더를 포함하는 **가장 바깥 Source**를 통해 한 번 나열하고, 각 Source의 `rel_path`는 그 나열의
  뒷부분이다. 중첩 Source의 자격 증명이 서로 다르면 나열은 바깥 Source 것으로 한다. 사진 파일은 레코드의 소속 Source 접근 경로로 읽는다. (4) 컨텍스트 메뉴
  "추가"의 결과는 레코드별 결과 중 추가, 갱신, 실패, 변경 없음, 제외 순으로 우선한다. 한 Source에 등록되고 다른 Source에서 제외되면 "이미 있음"이다.
  (5) 이름만 바뀐 폴더(경로 표기 NFC↔NFD)는 파일을 다시 읽지 않고 `update_rel_path`로 경로만 고친다.
- **남은 것**: `/internal/` 슬라이드쇼 재생 목록(US4)과 앨범 포스터의 대표 레코드 선택(US3)은 아직 코드가 없어 시험하지 못했다. 저장소 함수를 쓰면 같은 처리를
  받는다. `FolderView.parent_key`는 바깥 Source 아래에 나오는 안쪽 Source 루트에서도 None이다(현재 Source 루트이기 때문이며 v1은 이 필드를 읽지 않는다).
  `pictures.count`는 레코드를 센다(쓰이는 곳은 `library/deletion.py`의 삭제 레코드 수뿐이라 맞다). `lookup/items.py`의 `picture_path`에서
  `roots.get(source_root, source_root)`의 대체 값은 v1에서 더는 닿지 않아 없앴다(사용자 결정 2026-11-12, T157). 현재 Source에 없는 행이 오면 `KeyError`로 실패한다.

### R6 addendum (2026-11-24): Tier 2 R6, multipath Source 항목의 컨텍스트 메뉴 (tasks T195)

NFS, SFTP, WebDAV는 서버가 없어 미확인으로 둔다(사용자, 검증 환경 밖; 릴리스 차단 아님). 로컬 폴더 둘(`tier2/mp-a`, `mp-b`)을 하나의 multipath Source `mp`로 두고 확인했다.
- **버그.** 사진 창에서 Source 항목 `mp`에 컨텍스트 메뉴 "PictureLib…"을 열면 "사진 Source에 속하지 않습니다"가 떴고 아무것도 스캔되지 않았다. kodi.log에는 이 항목의 경로가 `multipath://%2fhome%2fuser%2f…%2fmp-a%2f/%2f…%2fmp-b%2f/`로 찍혀 있다(`CPlayerCoreFactory::GetPlayers(…)`). Kodi는 Source 항목의 경로를 Source 경로 그대로 주고, multipath 경로는 `CMultiPathDirectory::ConstructMultiPath`가 `multipath://`에 경로마다 URL 인코딩한 값과 `/`를 이어 붙여 만든다.
- **원인.** `library/sources.py`는 multipath Source를 경로마다 나눠 루트로 삼는데(R4), `ui/context_library.py`의 `run()`은 메뉴를 연 항목의 경로를 나누지 않고 통째로 루트와 대조해 어느 루트 아래도 아니라고 봤다. multipath Source 안의 항목은 평범한 경로라 이미 동작했다.
- **수정.** 나누는 코드(`split_multipath`, URL 해독과 한글 정규화는 Source 읽기와 같다)를 공개해 메뉴가 쓴다. 메뉴를 연 항목의 경로를 항상 나눠(multipath가 아니면 `[경로]`) 부분마다 식별 키를 만들고 Source 안에 있는 부분만 폴더처럼 다룬다. 한 부분도 Source 안에 없으면(가상 경로 부분 포함) 같은 알림을 띄운다. 재귀 스캔은 부분 경로들로 한 작업을, "PictureLib에서 삭제"는 키 목록으로 한 작업과 한 번의 확인을 돌린다. "삭제하고 스캔 제외"는 부분마다 제외 경로를 더한다. 메뉴는 폴더와 같은 두 가지다(multipath 경로는 `/`로 끝나 파일이 아니다).
- **시험.** `test_context_library.py`에 13개를 더했다(두 폴더 5장 등록, 메뉴 구성, 삭제 한 번의 확인과 두 부분 제외, Source 밖 부분과 가상 부분 걸러내기, 부분이 없을 때 알림, 띄어쓰기와 한글, `special://` 부분, multipath처럼 보이는 폴더 이름은 나누지 않음). 변경 실험 11종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다.
- **재확인(2026-11-24, 사용자): 스캔이 "추가 0, 갱신 0, 실패 2"로 끝났다. 코드 버그가 아니라 시험용 Source의 형식 문제였다.** 애드온 로그: `scan: cannot list ~/picturelib-perf/tier2/mp-a: cannot list …/mp-a/: Invalid params.`(mp-b도 같다). JSON-RPC `Files.GetDirectory`는 `CFileUtils::RemoteAccessAllowed(strPath)`로 경로를 검사하고 거짓이면 `InvalidParams`를 돌려준다(`FileOperations.cpp`). 직접 추가한 Source는 `CUtil::GetMatchingSource(realPath, sources, isSource)`로 대조하고(`FileUtils.cpp`), 이 대조는 Source의 `vecPaths`(`<path>` 요소마다 하나)와 `strPath`를 본다. Kodi는 multipath Source를 `<path>` 요소 하나당 부분 경로 하나로 쓰고 읽는다(`CMediaSourceSettings::SetSources`는 `vecPaths` 항목마다 `<path>`를 쓰고, `GetSource`는 모든 `<path>`를 `vecPaths`로 모은다). 시험용 Source `mp`는 내가 `<path>` 하나에 `multipath://` 주소를 통째로 적은 것이라 `vecPaths`가 그 주소 하나뿐이고, 그 안의 폴더(`mp-a`, `mp-b`)는 어느 Source 경로와도 맞지 않아 거부되었다. 즉 Kodi가 쓰지 않는 형식이다. Kodi가 쓰는 형식(UI에서 경로 둘을 가진 Source를 만들면 `<path>` 둘)이면 부분 경로가 허용된다. 사용자 앨범 항목의 경로는 두 형식에서 같은 `multipath://…`이므로 T195 수정(메뉴가 항목 경로를 나눔)은 그대로 필요하다. `library/sources.py`는 두 형식을 다 읽지만(`<path>` 둘, 또는 `multipath://` 하나) `<path>` 하나에 적은 `multipath://`는 Kodi 쪽에서 스캔 목록 읽기가 거부된다(알려진 한계, 실패로 알림). **다시 확인할 때는 Source를 Kodi가 쓰는 형식(경로 둘)으로 만든다.** quickstart §4 R6 행.
- **다시 확인(2026-11-24, 사용자): 통과.** Source `mp2`를 `<path>` 둘(`tier2/mp-a/`, `tier2/mp-b/`)로 `sources.xml`에 적고 사진 창에서 `mp2`에 컨텍스트 메뉴 "PictureLib…" > 재귀 스캔을 하니 "추가 5파일"이었고 다시 스캔하니 "추가 0, 갱신 0"이었다. DB에는 `tier2/mp-a` 3건, `tier2/mp-b` 2건이 각자의 `source_root`로 들어갔다. NFS, SFTP, WebDAV는 서버가 없어 미확인으로 남는다(검증 환경 밖).

### R6 addendum (2026-11-30): 경로의 `//`가 중복 레코드를 만들던 문제 (tasks T226)

**증상.** `source.path`가 `/`로 끝나는 Source에서 `scan([source.path + "/서울"])`처럼 대상 경로에 `//`가 들어 있으면, 같은 파일의 레코드가 하나 더 생겼다(identity key `…/pics1//서울/a.jpg`, `rel_path` `/서울/a.jpg`, 기존은 `…/pics1/서울/a.jpg`). AC 2(중복 레코드 없음)에 어긋난다. T120의 에이전트가 발견했다.

**원인은 `domain/paths.py` 둘이다.** `identity_key`가 경로 중간의 `//`를 그대로 두었고, `tail_segments`가 빈 조각을 돌려줘 스캔의 `walk_rel`과 저장되는 `rel_path`가 `/`로 시작했다.

**고친 것(`domain/paths.py`만).** `identity_key`는 경로 부분의 `/` 연속을 `/` 하나로 합친다. URL은 `scheme://authority` 뒤의 경로 부분만 합쳐서 `smb://`, `nfs://`, `special://`, `file:///`의 자기 `//`는 그대로다. Windows 드라이브 경로는 `\`를 `/`로 바꾼 뒤 합친다. 역슬래시 UNC(`\\server\share`)는 코드에 UNC 개념이 없어 건드리지 않았다. `tail_segments`는 빈 조각을 버린다. 모든 경로가 이 두 함수를 지나므로 스캔(`_resolve`, `_file_folder`, `scan_file`, `add_picture`), 컨텍스트 메뉴(등록, 제거, 다시 추가 안 함), `slideshow/launch.py`, Source 루트(`sources.py`)가 한꺼번에 바르게 되었다. 제거와 제외 경로는 같은 키 함수를 쓰므로 따로 고칠 곳이 없었고, 고치기 전에는 `…/trip//` 제거가 "지울 것이 없음"으로 끝나고 다시 추가 안 함 제외가 저장되지 않았으며, `//`로 연 대상 스캔이 폴더 제외를 우회했다. 한 호출자만 고치면 모자란다는 것을 변이(스캔의 대상 처리에서만 합침)로 확인했다.

**정한 것**
- 일반 경로의 맨 앞 `//`도 합친다(`//media/x` → `/media/x`). 슬래시 UNC(`//server/share`) 개념이 없고 양쪽이 같은 함수를 쓰므로 자기 대상끼리는 일관된다.
- `C://a`는 한 글자 스킴 `c://`로 읽혀 URL로 취급된다. 이번 변경 전부터의 일이라 고치지 않았다.

**이미 생긴 중복 레코드는 지워지지 않는다(사용자 결정이 필요).** 고치기 전에 만들어진 `//` 레코드는 정리(Clean), 자동 업데이트, 다시 스캔 어느 것도 지우지 못한다. 정리는 그 레코드의 폴더를 `…/pics1//서울/`로 나열하는데 POSIX에서는 그 경로가 열려 파일이 있다고 판정하고, `source_root`도 현재 Source여서 고아도 아니며, 스캔은 레코드를 지우지 않는다. 고친 뒤에는 메뉴 경로가 깨끗한 키만 만들어 사용자가 메뉴로도 지울 수 없고(깨끗한 폴더 범위가 `//` 키를 포함하지 않는다), Source 루트를 통째로 지워야 닿는다. 실제 SMB에서는 Kodi와 libsmbclient가 `smb://…/pics1//서울/`을 못 나열하면 레코드가 "무효"로 판정되어 정리가 지울 수도 있다(확인하지 않았다, Tier 2). 지우려면 마이그레이션이나 정리 규칙(`identity_key != identity_key(identity_key)`이거나 `rel_path`에 빈 조각이 있는 레코드를 지우되 앨범 구성원 처리를 정한다)이 필요하다. 이 버그가 실제 라이브러리를 건드렸는지 먼저 읽기 전용으로 세어 보는 것이 순서다(`identity_key`에 경로 부분의 `//`가 든 레코드 수).

**읽기 전용 집계 결과(2026-11-30, 사용자 요청).** 새 정규화(`paths.identity_key`)로 바뀌는 `identity_key`를 가진 레코드를 `~/picturelib-perf/` 안의 라이브러리 11개(사용자의 Tier 2 프로필 `kodi/…`의 10,104건과 그 `own`·`shared` 프로필 5건·3건, `tier2-us6` 703,010건, `tier2-smb` 897건, `stage2` 10,000건, `stage2-albums`의 5개 각 10,000건)에서 세었더니 **모두 0건**이었다. 바뀌는 Source 루트도 0개다. 이 버그는 실제 라이브러리를 건드리지 않았고 테스트가 만든 경로에서만 드러났다. 그래서 정리 규칙이나 마이그레이션은 만들지 않는다. 사용자의 다른 환경에서 발견되면 그때 다시 정한다(위 규칙 후보와 앨범 구성원 처리 문제는 그대로 남아 있다).

**저장된 키가 바뀔 수 있는 경우.** `sources.xml`의 Source 경로 자체에 `//`가 있으면(예: `/mnt//pics/`) 루트 키가 `/mnt/pics`가 되어, 예전 키(`source_root /mnt//pics`)로 저장된 레코드는 고아가 된다. 정리가 지우고 다음 스캔이 새 ID로 다시 넣으므로 앨범 구성원을 잃는다. 고치기 전에 `//`로 저장된 제외 경로도 더는 맞지 않는다. 둘 다 Kodi가 보통 만들지 않는 `//`가 있어야 하지만 마이그레이션 문제다.

## R7. 자연 정렬 키

- **Decision**: 정렬은 DB에 미리 계산한 정렬 키 열(`path_sort`, `name_sort`)로 한다. 키는 BINARY 비교가 자연 정렬과
  같도록 만든다.
  - 세그먼트 사이는 `\x01`로 구분한다(어떤 문자보다 작아 짧은 경로가 먼저 온다).
  - 세그먼트 안의 숫자 부분은 `\x02` + 앞의 0을 뗀 자릿수(**3자리**, 0 채움) + 숫자, 나머지는 NFC 후 `casefold()`한
    문자열이다. 파일·폴더 이름은 파일시스템에서 255바이트 이하이므로 숫자 부분은 999자리를 넘지 않는다(2026-11-10,
    specs-review M-08. 2자리면 100자리 이상의 숫자에서 순서가 깨진다).
  - 마지막에 `\x01\x01` + NFC 원본 경로를 붙여 동점을 코드포인트 순으로 정한다(spec FR-053).
- **Rationale**: 사용자 정의 collation은 모든 연결에 등록해야 하고, 없으면 인덱스가 깨진다. 미리 계산한 키는 일반
  인덱스로 정렬할 수 있다.
- **Alternatives considered**: `create_collation` – 위 이유로 기각.

## R8. 시간 표현과 비디오 촬영 시각

- **Decision**: 모든 시각은 시간대 없는 현지 시각 문자열 `YYYY-MM-DD HH:MM:SS`로 저장한다.
  - 등록 시각: `time.localtime()`.
  - 이미지 촬영 시각: EXIF `DateTimeOriginal`을 그대로 쓴다.
  - 비디오 촬영 시각: MP4/MOV의 `moov/mvhd` `creation_time`(1904-01-01 UTC 기준 초, v0 32비트·v1 64비트)을 읽어
    `time.localtime(epoch)`로 바꾼다. 0이나 읽기 실패는 값 없음. 파일 헤더 쪽 원자부터 크기를 따라 `seek`하며 찾고,
    `moov`가 끝에 있어도 읽는다. MKV는 읽지 않는다.
- **Rationale**: Kodi는 macOS를 제외한 POSIX 플랫폼(Linux, Android 등)에서 시간대 설정을 `putenv("TZ=:<이름>")`와
  `tzset()`으로 프로세스 전역에 적용한다(`CPosixTimezone::SetTimezone`, `xbmc/platform/posix/PosixTimezone.cpp`).
  애드온은 같은 프로세스에서 돌므로 C 라이브러리의 `localtime`이 Kodi 설정을 따른다. Windows와 macOS는 OS 시간대다.
  이는 spec의 "Kodi 시간대 설정에 따라, 없으면 기기 OS 시간대"와 같다.
- **Tier 2 확인 필요**: Linux에서 Kodi 시간대를 OS와 다르게 바꾼 뒤 비디오 촬영 시각이 Kodi 설정을 따르는지.
- **Alternatives considered**: `locale.timezone` 설정을 JSON-RPC로 읽어 `zoneinfo`로 변환 – `zoneinfo`는 3.9부터이고
  tz 데이터가 없는 플랫폼이 있어 기각.

## R9. EXIF 읽기

- **Decision**: JPEG의 APP1 Exif(TIFF) 구조만 읽는 최소 파서를 직접 구현한다. 읽는 태그: `DateTimeOriginal`(0x9003),
  `Orientation`(0x0112), `PixelXDimension`/`PixelYDimension`(0xA002/0xA003, 없으면 SOF 크기), GPS IFD의 위·경도.
  파일 앞 128 KiB만 읽는다. PNG·GIF·BMP는 EXIF를 읽지 않고 헤더에서 크기만 읽는다. 손상된 EXIF는 해당 필드를 값 없음으로
  두고 실패 건수에 넣지 않는다.
- **Rationale**: PRD §7.2가 요구하는 필드만 필요하다. 테스트 데이터로 경계(빅·리틀 엔디언, 잘린 IFD)를 검증하기 쉽다.
- **Alternatives considered**: R1 참고.

## R10. 오프라인 역지오코딩

- **Decision**(구현 기준. US1 Tier 2에서 아래 판정 기준으로 확정, PRD §11.2): GeoNames `cities15000`(인구 15,000 이상)과
  `countryInfo`를
  전처리해 `resources/data/`에 동봉한다(이름, 국가 코드, 위도, 경도, 영문 국가명). 1° 격자로 후보를 좁혀 최근접 도시를
  찾고, 50 km 안에 없으면 국가·도시를 값 없음으로 둔다. GeoNames는 CC BY 4.0이므로 `addon.xml` 설명과 README에 출처를
  표시한다.
- **Rationale**: 온라인 역지오코딩은 비목표(PRD §3.2)다. `cities15000`은 크기(수 MB 미만으로 압축 가능)와 정확도의
  균형이 맞는다.
- **Alternatives considered**: `cities1000`(더 정확하지만 크기 약 10배), 국가 경계 폴리곤(정확하지만 크고 계산이 무거움).
- **판정 기준**(2026-11-10 결정, specs-review H-05): 별도 PoC 없이 구현한 뒤 US1 Tier 2(tasks T065, quickstart §4)에서
  판정한다. 역지오코딩은 `media/geocode.py`와 데이터 파일 하나로 분리되어 있어, 판정 결과 데이터를 바꿔도 다른 코드는
  바뀌지 않는다.

  | 항목 | 기준 |
  |---|---|
  | 데이터 파일 크기 | 애드온에 동봉하는 압축 파일 2 MB 이하 |
  | 성능(개발 PC, Kodi 21.3, R19) | 첫 조회 때의 데이터 로드 2초 이하, 사진 한 장 조회 5 ms 이하 |
  | 정확도 | GPS가 있는 실제 사진 50장 이상(3개 국가 이상, 도시·교외·시골 포함)에서 국가 일치 98% 이상, 사용자가 도시
  표시를 수긍할 수 있는 비율 90% 이상 |
  | 출처 표시 | `addon.xml` 설명과 README에 GeoNames, CC BY 4.0 표시 |

  - **PPLX 행 제외**(2026-11-11 결정): `cities15000`의 2,393행은 feature code `PPLX`(도시의 구역)다. 최근접 도시를 고르면 도심에서
    구역 행이 이겨 로마가 "Esquilino", 베를린이 "Mitte", 브루클린이 "Bushwick"로 나왔다. 그래서 빌드 도구가 `PPLX` 행을
    뺀다(`tools/build_geonames.py`). 나머지 feature code(PPL, PPLA, PPLA2–5, PPLC 등)는 그대로 둔다. 새 데이터는 31,817행,
    452,589 바이트이고 로마 → Rome, 베를린 → Berlin, 브루클린 → Brooklyn이 된다. 서울, 부산, 런던, 뉴욕, 시드니, 로스앤젤레스는
    그대로다. `cities1000`은 구역 행이 더 많아 해결책이 아니다.
  - **PPLX 제외로 고쳐지지 않는 것**(2026-11-11 확인): 파리의 20개 구("Paris 04 Hôtel-de-Ville" 등)와 마르세유의 구는 `PPLX`가
    아니라 `PPL`이고, 도쿄의 동네("Asagaya-minami" 등)도 `PPL`이다. 그래서 파리 도심(48.8566, 2.3522)은 여전히 "Paris 04
    Hôtel-de-Ville"(0.40 km)이고 "Paris"(`PPLC`)는 0.43 km다. 도쿄 시부야 부근(35.6762, 139.6503)은 "Asagaya-minami"다. 이 데이터의
    feature code 분포는 PPL 18,336, PPLA2 6,873, PPLA3 2,828, PPLA 2,420, PPLX 2,393, PPLA4 980, PPLC 241이다.
  - **결정(2026-11-12): 지금 상태로 두고 US1 Tier 2가 판정한다.** 아래 후속 후보 규칙은 Tier 2의 도시 수긍 비율이 미달일 때만
    구현한다. 이 결정으로 파리·도쿄의 구·동 단위 표기는 알려진 한계로 남는다.
  - **후속 후보 규칙**(2026-11-24 구현함, T196; 아래 addendum. 이 항목의 결정 당시 설명을 그대로 둔다): 최근접 도시를 고른 뒤 반경 10 km 안에 인구가 10배
    이상 많은 도시가 있으면 그 도시로 올린다(데이터 파일에 인구 열이 필요하다). 덤프로 시험한 결과 파리 도심 → Paris, 도쿄
    시부야·세타가야 → Tokyo, 마르세유 → Marseille가 되고 로마, 서울, 런던, 오사카, 요코하마는 그대로다. 부작용: 파리 북쪽의
    별개 도시 Saint-Denis(인구 96k, 파리 중심에서 약 9 km)가 "Paris"가 되고, 인구가 큰 구(15구 229k는 파리의 9.3배)는 올라가지
    않는다. 반경과 배수는 임의 값이라 실제 사진으로 조정해야 한다.
  - 도시 정확도 미달: `cities5000` 또는 `cities1000`으로 바꾸고 크기 기준을 다시 확인한다.
  - 국가 정확도 미달(국경 근처 등): 0.1.0에서는 제한사항으로 문서화하고, 국가 경계 폴리곤은 다음 버전에서 검토한다.
  - 기준 값(2 MB, 2초, 5 ms, 98%, 90%)은 구현 판단이다.

### R10 addendum (2026-11-24): Tier 2 R10 판정과 큰 도시로 올리기 (tasks T196)

사용자에게 GPS가 든 실제 사진이 없어서, 유명한 장소 61곳(12개 나라; 도시 중심 42, 교외 6, 시골 9, 먼 곳 4)의 실제 좌표를 EXIF에 넣은 합성 JPEG를 `tier2/gps/<국가코드>/`에 만들어 확인했다. 사진 내용은 합성이고 좌표와 정답 도시만 실제다. 허용하는 도시 이름은 결과를 보기 전에 정했다(scratchpad의 `points.py`, 저장소 밖). 지오코더는 좌표만 보므로 판정의 의미는 같다고 보았다. 진짜 사진은 쓰지 않았다.
- **Kodi 실제 파이프라인 결과(2026-11-24).** 61장이 모두 등록됐고(추가 61파일) 애드온의 EXIF 읽기가 61개 좌표를 모두 정확히 읽었다(북·남·동·서반구 포함). 먼 곳 4곳(그랜드캐니언, 울루루, 아이슬란드 고원, 그레이트 오션 로드)은 반경 50 km 안에 인구 15,000 이상의 도시가 없어 국가와 도시가 모두 없다(설계대로). 나머지 57곳은 국가 56/57(98.2%, 기준 98% 통과; 틀린 하나는 이구아수 폭포가 아르헨티나 도시로 나옴), 도시는 정답 이름과 정확히 같은 것이 42/57(73.7%)였다. 같은 좌표를 Kodi 밖에서 번들 지오코더에 넣은 값과 한 곳도 다르지 않았다.
- **도시 판정.** 빗나간 15개는 대도시의 구·동 이름 열한 개(Minato City, Manhattan, Paris 16 Passy, Paris 01 Louvre, City of Westminster, Botafogo ×2, Foggy Bottom, Kirdāsah, Gijang, Ara-dong), 이름 꼴만 다른 둘(Seongnam-si, Nara-shi), 도시가 틀린 하나(하회마을 → Yecheon), 국가가 틀린 하나였다. 사용자 결정: 후속 규칙을 구현한다(구·동 이름을 수긍하는 쪽으로 문서화하는 안은 고르지 않았다).
- **규칙과 값.** 최근접 도시를 고른 뒤 사진에서 반경 10 km(`PROMOTE_KM`) 안에 인구가 최근접 도시의 10배(`PROMOTE_RATIO`) 이상인 도시가 있으면 가장 인구가 많은 것을 답한다. 값은 정답표 57곳과 부정 사례(Versailles, Yokohama, Kobe, Oakland, Newark, Potsdam, Cambridge, Saint-Denis, Jersey City)로 반경 10·15·20 km × 배수 10·5·3 아홉 조합과 최근접 도시 기준 반경을 비교해 골랐다. 10 km·10배(사진 기준)는 도시 정확 일치 42 → 50이고, 15 km는 Haeundae를 고치지만 Newark를 뉴욕시로, 20 km는 베르사유를 파리로 바꾼다. 배수 5는 Manhattan을 고치지만(뉴욕시는 맨해튼의 5.9배) 독립 도시도 큰 도시로 흡수한다(Higashiosaka·Amagasaki → Osaka, Yonkers → The Bronx, L'Hospitalet → Barcelona, 인구 10만 이상 106곳이 더 바뀜). 10배에서 흡수되는 독립 도시는 Niterói → Rio, Banqiao → Taipei, Jersey City → New York City 정도다. 최근접 도시 기준 반경은 안전한 이득이 없었다.
- **같은 나라 조건.** 에이전트가 더했고 내가 받아들였다. 반경 10 km·10배에서도 조건 없이는 31개 도시가 다른 나라 이름이 된다(싱가포르 주택가 → 말레이시아 Johor Bahru, 홍콩 Fanling·Sheung Shui → 선전, 바티칸 → 로마, 서안지구 → 예루살렘, 칼렉시코 → 멕시칼리, 오만 → 아랍에미리트 등; 배수 5이면 50개). 조건이 있으면 국경을 넘는 승격이 0개이고 정답표 점수는 그대로다.
- **결과(정답표 57곳).** 도시 정확 일치 50/57, 국가 56/57. 고쳐진 것: Tokyo Tower → Tokyo, Lincoln Memorial → Washington, Eiffel Tower·Louvre → Paris, Big Ben → London, Christ the Redeemer·Copacabana → Rio de Janeiro, Giza Pyramids → Giza. 남은 일곱 개: Haeundae → Gijang, Seongsan → Ara-dong, Hahoe → Yecheon, Times Square → Manhattan, Seongnam-si, Nara-shi, 이구아수. 사용자가 받아들인 부작용은 Saint-Denis → Paris이고, Jersey City도 New York City가 된다(이전 Hoboken).
- **데이터.** 인구 열을 더해 GeoNames `cities15000`(2026-11-24판)으로 다시 만들었다. 31,817행 452,589바이트 → 31,820행 561,423바이트(한도 2 MB). 조회 속도(Kodi 밖, 시스템 Python): 첫 로드 105 → 121 ms, 세계 임의 지점 평균 10.4 → 10.7 µs, 대도시 주변 평균 70 → 75 µs(한도 5 ms, 첫 로드 2 s).
- **판정 기준 적용.** 크기 ✅, 성능 ✅, 국가 정확도 98.2% ✅. 도시 수긍은 정확한 이름 기준으로 73.7%였고 규칙 뒤 87.7%(50/57)다. 남은 일곱 개 가운데 이름 꼴만 다른 둘(Seongnam-si, Nara-shi)과 맨해튼을 수긍하는지는 사용자 판단이다. 출처 표시는 `addon.xml` 설명에 있고 README는 T144에서 한다.
- **Kodi 재확인(2026-11-24, 사용자).** `t2-gps`를 "PictureLib에서 삭제"로 지우고 다시 스캔했다(옛 레코드는 바뀐 파일이 아니라 다시 읽히지 않으므로 지우고 다시 등록해야 새 규칙이 적용된다). 61/61 등록, 좌표 읽기 어긋남 0, 국가 56/57(98.2%), 도시 정확 일치 50/57(87.7%), 먼 곳 4곳은 없음으로 Kodi 밖의 계산과 같았다. 정확한 이름만 세면 기준 90%에 못 미치고(87.7%), 이름 꼴만 다른 Seongnam-si·Nara-shi를 같은 도시로 세면 52/57(91.2%), Manhattan까지 세면 53/57(93.0%)이다. 어디까지 수긍으로 셀지는 사용자가 정한다.
- **판정(2026-11-24, 사용자): 통과.** 이름 꼴만 다른 Seongnam-si·Nara-shi는 같은 도시의 표기로 세어 도시 수긍 52/57 = 91.2%(기준 90% 이상), 국가 98.2%(기준 98% 이상), 크기 561,423바이트(2 MB 이하), 속도(첫 로드 121 ms, 사진 한 장 평균 0.011~0.075 ms, 최대 0.5 ms) 모두 기준 안이다. 출처 표시는 `addon.xml` 설명에 있고 README는 T144에서 한다. Manhattan은 수긍으로 세지 않았다. **알려진 한계로 남는 것:** 사진이 사는 도시의 구·동 이름이 나오는 경우(해운대 Gijang, 제주 Ara-dong, 타임스스퀘어 Manhattan: 뉴욕시 인구가 맨해튼의 5.9배라 10배 기준에 못 미침), 국경 가까운 사진이 이웃 나라의 도시로 나오는 경우(이구아수 폭포 → 아르헨티나 Puerto Iguazú), 그 지역에서 인구 15,000 이상의 도시가 멀리 있는 경우(최근접 도시가 다른 도시, 하회마을 → Yecheon; 반경 50 km에 도시가 없으면 없음), 같은 나라의 인구 10배 이상 큰 도시가 10 km 안에 있는 독립 도시(Saint-Denis → Paris, Jersey City → New York City). 국가 정확도 미달 대응(국경 폴리곤)은 0.1.0에서 하지 않는다.

### R10 addendum (2026-11-28): 위치 설정 전환 표의 점검, 변환만 켠 뒤의 다시 처리 (tasks T115, T120)

**점검.** PRD §7.14의 전환 표를 `tests/integration/test_location_toggle.py`가 한 번에 본다. 표의 줄마다 한 행(`location-on`, `location-on-without-conversion`, `location-off`, `location-off-without-conversion`, `conversion-on`, `conversion-off`)이고, 라이브러리는 생성한 JPEG(서울·도쿄 GPS와 GPS 없는 사진)을 실제 스캔해서 만든다. 즉시 쪽(사진 항목의 위치 속성, 장소 진입점과 `/v1/places`, Albums by places 노드, 장소 조건이 있는 스마트 앨범 둘)과 다음 처리 쪽(열 값, `location_state`, 파일을 연 횟수)을 같은 라이브러리로 확인한다. 대부분 앞 단계에서 이미 있던 동작이라 처음부터 통과했고, 변이 21개로 테스트가 실제로 깨지는지 보였다.

**틈 하나(T120).** 국가/도시 변환만 켠 뒤(처리 상태 1 → 2) 다음 스캔이 모든 파일을 다시 열어 파일의 **현재 내용**에서 국가·도시를 구했다. 표는 "저장된 위/경도로 국가·도시를 채운다"고 한다. 어긋나는 결과가 둘이다. 파일이 그 사이 바뀌어 좌표가 달라졌으면 저장된 좌표와 다른 곳이 채워졌고, 변환을 켰을 뿐인데 SMB 같은 느린 Source의 파일을 전부 다시 열었다.

**고친 것.** 레코드의 처리 상태가 1이고 설정이 2를 요구하며 파일 수정 시각(`file_mtime`)과 `rel_path`가 그대로이면, 파일을 열지 않고 저장된 좌표에서 국가·도시를 찾아 `storage.pictures.update_place`로 쓴다(`updated`로 센다). 조건이 하나라도 다르면 이전처럼 전부 읽는다. 그래서 바뀐 파일의 새 GPS가 이기고, 이름이 바뀐 폴더의 새 경로가 저장된다. 좌표 없이 상태 1이던 레코드는 읽지 않고 상태 2로 간다. 다른 Source의 같은 파일 레코드는 건드리지 않는다.

**정한 것**
- 지우는 쪽(2 → 1, 모든 상태 → 0)은 지금도 파일을 다시 읽는다. 기존 동작이고 `test_scan.py`가 기대한다. 표는 지우기만 요구하므로 바꾸지 않았고, 지우는 스캔이 파일을 읽는지는 새 테스트가 검사하지 않는다.
- 위치 사용을 켜는 쪽(0 → 1, 0 → 2)은 좌표가 지워져 있으므로 파일을 읽는다.
- "즉시" 칸의 "—": 위치 사용이나 변환을 켜면 장소 진입점과 Albums by places 노드가 바로 나타나지만, 다음 처리까지는 채워진 값이 없어 비어 있다(저장된 것이 없으니 표의 "—"로 읽었다). 새 테스트가 이 상태를 고정한다.

**발견한 별개 문제(2026-11-30에 고쳤다: R6 addendum, T226).** 스캔 대상 경로에 `//`가 들어 있으면 같은 파일의 중복 레코드가 생긴다. `source.path`가 `/`로 끝나는 Source에서 `scan([source.path + "/서울"])`을 하면 `…/pics1//서울/a.jpg`(`rel_path` `/서울/a.jpg`)가 기존 레코드 옆에 하나 더 생긴다. 대상 경로의 identity 정규화가 `//`를 합치지 않는다. Kodi가 주는 경로에서는 드물지만 AC 2(중복 레코드 없음)에는 어긋난다.

## R11. 컨텍스트 메뉴 표시 토글

- **Decision**: `kodi.context.item`의 `visible` 조건은 애드온 설정을 직접 읽을 수 없으므로, 서비스가 시작할 때와
  `onSettingsChanged` 때 메뉴 표시 설정(`menu_slideshow`)을 홈 창 속성 `PictureLib.Menu.Slideshow`에
  `true`/`false`로 복사한다. `visible`은
  `String.IsEqual(Window(Home).Property(PictureLib.Menu.Slideshow),true)`와 대상 조건을 함께 쓴다. (2026-11-26 이전에는
  폴더용과 앨범용 설정·속성이 둘이었다. 아래 addendum.)
- **Rationale**: `CContextMenuAddon::ParseMenu`는 `visible`을 Kodi infobool로 평가한다. 애드온 설정을 읽는 infobool은 없다.
- **Tier 2 확인 필요**: 서비스 시작 전 잠깐 동안 메뉴가 숨겨지는지(속성이 비어 있으면 숨김).
- **Alternatives considered**: 메뉴를 항상 표시하고 선택 시 설정을 확인 – 설정의 의미("메뉴 표시")와 맞지 않아 기각.

### R11 addendum (2026-11-26, Tier 2): Kodi 자체의 "Recursive slideshow" 항목과 메뉴 이름

- **Tier 2 관찰** (T111, Kodi 21.3, 영어 UI): 폴더와 앨범 항목의 컨텍스트 메뉴에 "Recursive slideshow"가 둘 보인다. 하나는
  Kodi 것, 하나는 이 애드온 것(둘 다 같은 이름)이었다. 사용자는 같은 이름 때문에 Kodi 항목을 골라 시험했고(`kodi.log`에
  `context_slideshow.py` 호출 줄이 없고 앨범이면 `plugin://script.picturelib/v1/albums?id=…`를 Kodi가 직접 읽었다),
  비디오 제외 설정이 안 먹는 것처럼 보였다. PictureLib 항목(두 번째)을 고르자 `items=2`(B1, B3)와 제외 알림이 나왔다.
- **원인(Kodi 21.3-Omega 소스)**: `xbmc/pictures/GUIWindowPictures.cpp`의 `GetContextButtons`는 소스 루트가 아닌 모든
  항목에서 `if (item->m_bIsFolder) buttons.Add(CONTEXT_BUTTON_RECURSIVE_SLIDESHOW, 13318)`를 무조건 더한다. 플러그인 항목인지
  여부는 보지 않는다(PictureLib 앨범 항목은 폴더 항목이다). 영어 13318은 "Recursive slideshow", 한국어(`resource.language.ko_kr`)는
  "순환 슬라이드쇼"다. `xbmc/windows/GUIMediaWindow.cpp`의 `OnPopupMenu`는 전역 항목, 창의 기본 항목(`GetContextButtons`), 애드온
  항목(`GetAddonItems`) 순서로 메뉴를 만든다. 그래서 애드온 항목은 언제나 Kodi 항목 뒤다. 파이썬 쪽
  `ListItem.addContextMenuItems(items, replaceItems)`의 `replaceItems`는 21.3의 `xbmc/interfaces/legacy/ListItem.cpp`에서
  받기만 하고 쓰지 않는다(항목만 더한다). 애드온이 Kodi 기본 항목을 숨기거나 바꾸는 방법은 없다(스킨이나 Kodi를 고쳐야 한다).
- **차이**: Kodi 항목은 디렉토리를 직접 읽거나(폴더) 앨범 목록을 그대로 재생한다(앨범). PictureLib의 제외 설정, 중첩 Source 중복 제거,
  유효성 검사, 비디오 제외, 빈 결과 알림을 거치지 않는다.
- **결정(사용자, 2026-11-26)**: 숨길 수 없으므로 이름으로 구분한다. 메뉴 항목을 영어 "Recursive slideshow(PictureLib)",
  한국어 "재귀 슬라이드쇼(PictureLib)"로 바꾼다(문자열 30420). 폴더용·앨범용 두 설정은 하나(`menu_slideshow`, 영어
  "Add recursive slideshow(PictureLib) context menu", 한국어 "재귀 슬라이드쇼(PictureLib) 컨텍스트 메뉴 추가", 기본 켜짐,
  문자열 30616)로 합친다. 그래서 홈 창 속성도 `PictureLib.Menu.Slideshow` 하나다(작업 T206). (이때 `addon.xml`에 항목을 둘로 두었다가
  바로 아래 2차 addendum의 버그가 드러나 하나로 합쳤다.)

### R11 addendum 2 (2026-11-26, Tier 2 버그): 같은 메뉴·라이브러리의 둘째 항목은 Kodi가 버린다

- **증상** (T111 ⑦): 이름을 바꾼 뒤에도 플러그인 앨범 목록의 "T2 Slides"에서 "Recursive slideshow(PictureLib)"가 컨텍스트 메뉴에 없었다.
  Kodi 실행 중 JSON-RPC로 읽기만 해서 확인했다: 홈 창 속성 `PictureLib.Menu.Slideshow`는 `true`, 창은 Pictures, 포커스 항목의
  `picturelib.kind`는 `album`, 앨범 항목의 `visible` 식에 든 조건이 모두 참이었다(`XBMC.GetInfoBooleans`). 즉 조건이 아니라 항목 자체가
  등록되지 않았다.
- **원인(Kodi 21.3-Omega 소스)**: `xbmc/ContextMenuManager.cpp`의 `ReloadAddonItems`는 애드온 항목을 읽으면서 이미 읽은 항목과
  같다고 비교되는 것을 버린다(`std::find`). `xbmc/ContextMenuItem.cpp`의 `CContextMenuItem::operator==`는 부모 메뉴 id, 라이브러리 경로,
  애드온 id, `args`(`<item>`의 `args` 속성과 애드온 id)만 비교하고 라벨과 `visible`은 비교하지 않는다. `addon.xml`의 슬라이드쇼 항목
  둘(폴더용, 앨범용)은 `kodi.core.main`, `context_slideshow.py`, `args` 없음이 같아서 둘째(앨범) 항목이 Kodi 시작 때 버려졌다.
  첫째(폴더) 항목만 등록되었고, 그래서 Source 폴더에서는 보이고 PictureLib 앨범 항목(`picturelib.kind`가 있어 폴더 조건이 거짓)에서는
  어떤 PictureLib 항목도 보이지 않았다. 이름을 바꾸기 전부터 있던 버그다(그때는 Kodi 기본 항목을 골랐기 때문에 드러나지 않았다).
- **왜 시험이 못 잡았나**: `addon.xml`의 `visible` 식을 글자로만 확인했고, Kodi가 항목을 읽을 때 쓰는 동일성 규칙(메뉴·라이브러리·args)과
  식의 실제 계산 결과를 시험하지 않았다. 가짜 Kodi로는 이 등록 규칙이 보이지 않는다.
- **수정(T207)**: 항목을 **하나**로 합친다. `visible`은 `String.IsEqual(Window(Home).Property(PictureLib.Menu.Slideshow),true) + Window.IsActive(pictures)
  + [String.IsEqual(ListItem.Property(picturelib.kind),album) | [ListItem.IsFolder + !ListItem.IsParentFolder +
  String.IsEmpty(ListItem.Property(picturelib.kind))]]`. 이 식은 실제 Kodi에서 `XBMC.GetInfoBooleans`로 해석되고 앨범 항목에서 참이었다.
  `args`로 두 항목을 구분하는 방법도 있으나(동일성 비교에 `args`가 들어간다) Kodi 내부 비교에 기대는 것이라 쓰지 않았다. 새 시험: Kodi의
  동일성 규칙(메뉴 id, 라이브러리, `args`)으로 중복 항목이 없는지, 그리고 작은 infobool 계산기로 `visible` 식을 Source 폴더·앨범·`..`·사진·
  PictureLib의 다른 항목·다른 창에서 계산한 결과.
- **확인(2026-11-26, T111 ⑦·⑫)**: 수정 뒤 Kodi를 재시작하자 플러그인 앨범 목록의 앨범 항목에 "Recursive slideshow(PictureLib)"가 나오고 그 항목으로 앨범 슬라이드쇼가
  열렸다(`context_slideshow.py` 호출 확인). 설정 "Add recursive slideshow(PictureLib) context menu"를 끄면 폴더와 앨범 양쪽에서 항목이 사라지고 켜면 나타났다(사용자 확인).
  서비스는 재시작 없이 `onSettingsChanged`로 홈 창 속성을 갱신했다. 처음 "Tier 2 확인 필요"로 남겼던 Kodi 재시작 직후 속성이 비어 있는 짧은 구간의 숨김은
  따로 관찰하지 못했다(미확인).

## R12. 외부 목록 항목의 메타데이터와 갱신 신호

- **Decision**: 사진 항목은 `ListItem.getPictureInfoTag()`(Kodi 20의 `InfoTagPicture`)로 해상도와 촬영 시각을 넣고,
  나머지는 `picturelib.*` 속성으로 넣는다. 라이브러리를 바꾸는 쓰기 작업이 성공하면 홈 창 속성
  `PictureLib.LibraryVersion`을 새 UUID로 바꾼다(2026-11-10 변경: 시각 값은 같은 초 안의 두 번째 쓰기에서 바뀌지 않아
  위젯이 갱신되지 않는다). 스킨은 이 값을 조회 경로의 `reload` 매개변수로 붙여 위젯을
  다시 읽게 한다([contracts/external-lookup.md](contracts/external-lookup.md)).
- **Rationale**: `ListItem.h`(20.5)에 `getPictureInfoTag()`가 있고 `setInfo`는 v20에서 일부 폐기되었다. 스킨 위젯은
  경로 문자열이 바뀌어야 다시 읽으므로 속성 값을 경로에 붙이는 방식이 일반적이다.

### R12 addendum (2026-12-25, tasks T274): 비디오 항목에는 그림 정보 태그를 넣지 않는다

- **증상.** 촬영 시각이 있는 MP4/MOV가 외부 목록(`/v1/`)에서 기본 아이콘 `DefaultPicture.png`를 받고, Pictures 창에서
  선택하면 재생되지 않고 슬라이드쇼의 그림으로 열려 `Error loading the current image`가 되풀이된다.
- **원인(Kodi 21.3 소스).** `ListItem::getPictureInfoTag`는 `CFileItem::GetPictureInfoTag`로 태그를 만든다. 태그가 있으면
  `CFileItem::IsVideo`는 false(mimetype이 `video/`거나 비디오 정보 태그가 있는 경우 제외), `IsPicture`는 true다. 이 판정을
  `FillInDefaultIcon`, `CGUIWindowPictures::OnPlayMedia`, `CGUIWindowSlideShow::PlayVideo`가 쓴다. `lookup/items.picture_item`이
  비디오에도 `taken_at`을 넘겨 `kodi/plugin._set_picture_info`가 태그를 만들었다. 촬영 시각이 없는 클립은 태그가 없어
  정상이었다. 내부 슬라이드쇼 목록은 태그를 넣지 않아 해당하지 않는다.
- **결정.** `InfoTagPicture`의 해상도와 촬영 시각은 이미지에만 넣는다. 비디오의 촬영 시각은 `picturelib.taken_at` 속성에
  남는다. 태그를 두고 mimetype을 `video/*`로 지정하는 방법은 `IsPicture`가 계속 true라 `CPictureThumbLoader`가 클립을
  그림으로 다루므로 택하지 않았다.
- **시험.** 계약 시험이 비디오 항목에 태그가 없음을 확인한다. 가짜 `ListItem`은 `getPictureInfoTag()`를 부르면 태그가
  생기므로, 만들지 않고 확인하는 `fake_has_picture_info`를 더했다.
- **실기 확인(2026-12-25, Kodi 21.3, 임시 프로필, 합성 `a.jpg`·`dated.mp4`(creation_time 있음)·`undated.mp4`, `/v1/folders`로
  연 Pictures 창).**

  | 항목 | 수정 전 | 수정 후 |
  |---|---|---|
  | `dated.mp4`의 `icon` | `DefaultPicture.png` | `DefaultVideo.png` |
  | `dated.mp4` 선택 | picture 플레이어, 슬라이드쇼 창, 이미지 읽기 오류 | video 플레이어, 전체 화면 영상 |
  | `undated.mp4` | `DefaultVideo.png`, 영상 재생 | 같음 |

## R13. 재귀 슬라이드쇼 실행

- **Decision**(PoC로 확인): 최종 목록의 사진 ID를 순서대로 `addon_data/slideshow/<토큰>.json`에 쓰고, 내부 플러그인 경로
  `plugin://script.picturelib/internal/slideshow?token=<토큰>`을 셔플 옵션 없이 `SlideShow(<경로>)`로 연다. 항목 라벨은
  `"{순번:0{w}d} {파일명}"`이며 `w = max(4, 자릿수(항목 수))`다. 항목 경로는 내부 경로가 목록을 만들 때 계산한 실행 시
  접근 경로(자격 증명 포함 가능)다. 토큰 파일에는 경로를 쓰지 않아 자격 증명이 디스크에 남지 않는다(헌법 원칙 III).
  하루가 지난 토큰 파일은 다음 슬라이드쇼 시작 때 지운다.
- **Rationale**: Kodi는 슬라이드쇼 항목을 라벨순으로 다시 정렬한다(`CGUIWindowSlideShow::AddItems`, PoC S2, S3).
  `RunSlideShow`(20.5, `GUIWindowSlideShow.cpp` 1281행)는 `(!bNotRandom && slideshow.shuffle) || bRandom`일 때만
  섞으므로, 옵션 없이 열면 사용자의 셔플 설정을 따른다(PRD §7.12, 사용자 결정 2026-11-09). JSON-RPC 사진 재생 목록은
  JPEG 외 항목을 버린다(PoC S5). 비디오 제외는 목록을 만들 때 적용한다(PoC S4).
- **Alternatives considered**: `notrandom`으로 셔플 설정을 무시하고 항상 PictureLib 순서로 재생(PoC S2에서 동작 확인) –
  사용자 결정으로 기각.
- **Tier 2 확인(2026-11-26, T111, 개발 PC Kodi 21.3·Estuary, 사용자 시험과 `kodi.log`)**: 통과. 셔플 끔 + 옵션 없는 `SlideShow(...)`로 폴더 `a`는
  1, 2, 10, 3(자연 정렬, 하위 폴더 PNG가 마지막), 앨범 "T2 Slides"는 10, 2, B1, 비디오, B3(구성원 순서)로 재생되었다. 비디오는 약 3초 재생 뒤 다음 슬라이드로
  넘어갔고 슬라이드쇼는 반복되었다. 셔플 켬에서는 폴더 `a` 4, `b` 3, 루트 7, 앨범 5개가 섞인 순서로 나왔다(중복·누락 없음, 사용자 확인).
  뒤로·Stop으로 중단한 뒤 같은 메뉴로 다시 시작하면 정상 재생된다(PRD §11.2 "사용자 취소"). 비디오 제외를 켜면 폴더 `b`가 2개(B1, B3), 앨범이 4개로
  나오고 알림 창이 뜬다. 내부 목록 항목에 썸네일·속성이 없어도 Kodi가 사진과 비디오를 확장자로 갈라 재생했다. 메뉴 표시와 이름 문제는 R11 addendum 2개.

### R13 addendum (2026-12-04, Tier 2 T146): 네트워크 슬라이드쇼의 시작 시간과 꺼진 서버 (tasks T243, T244)

- **실측(개발 PC Kodi 21.3, SMB).** 2,080파일·27폴더의 재귀 슬라이드쇼는 컨텍스트 스크립트가 17.3초 걸렸고 그중 17.1초가
  폴더 27개의 `validity.folder`(평균 0.63초)였다. 서버를 끄면 SMB 사진 182장이 든 2024년 외부 목록이 83.6초 걸렸다(SMB 오류
  28번, 폴더마다 약 3초). 수동 정리는 Source 루트를 먼저 열어(`clean.py` `_root_state`) 6.9초였다.
- **실행 중인 슬라이드쇼의 목록은 늘릴 수 없다(21.3-Omega 소스).** JSON-RPC `Playlist.Add`(사진)는 항목마다
  `CPictureInfoTag::Load`가 성공해야 넣으므로(`PlaylistOperations.cpp`) PNG·비디오가 빠진다(PoC S5). `SlideShow()`를 다시
  부르면 `RunSlideShow` → `AddFromPath`가 `Reset()`으로 목록을 비운다(`beginslide`로 이어갈 수는 있으나 다시 시작).
- **없는 파일(실기, 합성 로컬 파일, 확인하지 않은 토큰).** 없는 사진은 `set image … unplayable`로 표시되고 창 없이 건너뛴다
  (연속 2장, 첫 항목 포함. `GUIWindowSlideShow.cpp`의 `m_bErrorMessage` 처리와 `GetNextSlide`). 없는 비디오는 "재생 실패" 창이
  뜨고 슬라이드쇼를 멈출 때까지 `VideoPlayer::OpenFile`이 약 0.11초마다 되풀이됐다(452번).
- **결정(사용자 2026-12-04).** ① 네트워크 Source의 사진은 재생할 100건이 확정되고 그 Source의 폴더를 하나 이상 읽은 뒤에는
  확인하지 않고 넣는다. 재생하는 비디오가 든 폴더는 모두 확인한다(T244). ② 폴더를 못 읽으면 루트를 한 번 읽고, 루트도
  못 읽으면 그 Source의 나머지 폴더를 건너뛴다. 모든 목록에 적용한다(T243).
- **구현 뒤 실측(2026-12-04, 같은 SMB Source: 2,080개 중 비디오 93개, 27폴더 중 25폴더에 비디오).** 비디오 제외(기본):
  목록 만들기 1.64초(폴더 3개, 1.42초), 재생 목록 1,987개, 이미지 오류 0. 비디오 포함: 15.79초(폴더 26개), 2,080개.
  비디오가 폴더 대부분에 흩어진 라이브러리에서 비디오를 재생하면 빨라지지 않는다.
- **비디오 파일 하나씩 확인의 실측(2026-12-04, 구현 전 탐침).** 새로 켠 Kodi 안의 스크립트에서 SMB 비디오 93개(25폴더)에
  `xbmcvfs.exists`: 합계 0.38~0.39초, 중앙값 4.2ms, 최대 6.1ms(두 번 켜서 각 2회, 93개 모두 있음). 없는 이름 20개는 모두
  `False`, 합계 0.02초. 같은 비디오가 든 폴더를 나열하면 약 15.6초다.
- **사진도 파일 하나씩 확인한 실측(2026-12-04, 같은 SMB Source, 새로 켠 Kodi마다 한 방식, 두 번씩).** 재생 순서의 앞 100장:
  파일별 `xbmcvfs.exists` 0.42초(중앙값 4.2ms) / 그 사진이 든 폴더 3개(항목 167개) 나열 1.38~1.41초. 사진 1,987장 전부:
  파일별 7.97~8.00초 / 폴더 27개(항목 2,082개) 나열 17.08~17.10초. 이 SMB 서버에서는 폴더의 파일이 모두 필요해도 파일별이
  약 2배 빠르다(나열은 파일마다 `smbc_stat`과 `smbc_getxattr`, R19). R5의 "파일별이면 왕복이 늘어난다"는 전제는 Kodi의
  SMB에는 맞지 않는다. NFS·SFTP·WebDAV는 재지 않았다.
- **파일별 확인의 결정(사용자 2026-12-04, T245).** SMB의 모든 목록 확인(슬라이드쇼, 외부 목록, 앨범)을 파일 하나씩 한다.
  21.3-Omega 소스: `xbmcvfs.exists`(파일)는 `CFile::Exists(path, false)`라 디렉토리 캐시를 쓰지 않고, 비밀번호 저장소를 적용한 뒤
  `CSMBFile::Exists`가 `smbc_stat`을 한 번 부른다. "없음"이면 폴더 목록으로 판정해 지금보다 빠지는 파일이 늘지 않게 한다.
  로컬(나열이 파일당 0.03ms)과 재지 않은 NFS·SFTP·WebDAV는 폴더 단위를 유지한다.
  알려진 차이: `smbc_stat`은 폴더에도 참이라, 저장된 사진과 같은 이름의 폴더가 생기면 SMB에서는 남는다(목록은 뺐다).
- **T245 구현 뒤 실측(2026-12-04, 같은 SMB Source).** 2024년 외부 목록: 990건(이전과 같은 수, SMB 182), 2.88초(이전 16.1초).
  SMB 파일별 182개 0.76초, SMB 폴더 나열 0. 슬라이드쇼 비디오 제외: 0.62초(파일별 102개), 재생 목록 1,987. 비디오 포함:
  1.01초(파일별 191개), 2,080. 이미지 오류와 애드온 warning·error 0. 자격 증명은 애드온 데이터·DB·로그에 0.
- **기각.** 전체 확인 뒤 `SlideShow()`로 다시 시작(화면 다시 로드, 셔플 순서 다시 섞임), 진행 창만 추가(시작이 빨라지지 않음),
  확인하지 않은 비디오를 목록에서 빼기(뒤쪽 비디오가 재생되지 않음).

## R14. 관리 화면과 리모컨 조작

- **Decision**: 앨범 목록과 두 앨범 관리자는 `xbmcgui.WindowXMLDialog`와 애드온 자체 XML(`resources/skins/Default/1080i`)
  로 만든다. 복수 선택 토글은 다음 동작에 연결한다: `ACTION_HIGHLIGHT_ITEM`, 전역 키맵의 `Pause`(키보드 Space),
  `Number0`(리모컨 0), 컨텍스트 메뉴의 "선택/해제". 스마트 앨범 관리자의 괄호 버튼은 OK와 Space(`Pause`)로 누른다.
- **Rationale**: Kodi File Manager는 창 전용 키맵에서 Space·리모컨 0을 `Highlight`로 매핑한다(`system/keymaps/
  keyboard.xml`, `remote.xml`의 `<FileManager>`). 애드온 창에는 전역 키맵이 적용되며 전역에서 Space는 `Pause`, 리모컨
  0은 `Number0`이다.
- **Tier 2 확인 필요**: 스킨별 `WindowXMLDialog` 표시와 포커스 이동(PRD §11.2 관리 화면, 비릴리스 차단).

### R14 addendum (2026-11-16): 관리 화면의 번들 이미지, 출처와 라이선스

> **2026-11-17: 아래의 시스템 앨범 아이콘 6개와 Arctic Fuse 3·CC BY-NC-SA 4.0 표시는 삭제·대체되었다. 이 절 끝의 "후속(2026-11-17)"을 본다. 코드(GPL-2.0-or-later)와 장소 데이터(CC BY 4.0) 부분은 그대로다.**

앨범 목록·표준 앨범 관리자 창(Tier 2 관찰로 모양을 다듬음)은 `resources/skins/Default/media/`의 이미지를 쓴다. Kodi는 애드온 창을 불러올 때 이 폴더를 텍스처 검색 경로에 넣는다(21.3 `WindowXML.cpp`의 `AddTexturePath`).
- `white.png`: PictureLib용으로 만든 8x8 흰색 이미지. 창의 모든 면과 테두리는 이것을 `colordiffuse`로 칠한 것이다(사용자의 스킨에 `colors/white.png`가 없을 수 있어서 스킨 텍스처에 기대지 않는다).
- 시스템 앨범 아이콘 6개(`DefaultPicture.png`, `DefaultPicture_AllPicsVideos.png`, `_AllPictures_v13.png`, `_AllVideos.png`, `_Random.png`, `_Recent.png`): `DefaultPicture.png`는 jurialmunkey의 스킨 **Arctic Fuse 3**
  (https://github.com/jurialmunkey/skin.arctic.fuse.3, `media/DefaultPicture.png`)의 아이콘이고(저장소의 파일과 바이트는 다르다), 나머지 5개는 사용자(dks)가 그 아이콘을 바탕으로 크기와 위치를 바꿔 합성한 것이다.
  이 스킨은 **CC BY-NC-SA 4.0**(저장소 `LICENSE.txt`, 스킨 `addon.xml`의 `<license>`)이므로 6개 모두 같은 라이선스다: 저작자 표시, 변경 표시, 같은 조건으로 공유, **영리 목적 사용 금지**.
  Arctic Zephyr 계열과 Fuse 2 저장소에는 이 5개 파일이 없는 것을 확인했다(사용자의 합성 설명과 일치).
- 조치: 아이콘 폴더의 `LICENSE-icons.txt`와 `addon.xml` 설명(en_GB, ko_KR)에 출처·라이선스·변경을 적었고, 테스트가 두 곳의 표시를 지킨다(`tests/unit/test_resources_xml.py`).
- **사용자 결정(2026-11-16): 영리 목적으로 배포하지 않는다.** 이 결정이 바뀌거나 공식 Kodi 저장소에 올리려면 아이콘을 교체해야 한다(Estuary 미디어는 CC BY-SA 4.0, 코드는 GPL 2.0; 공식 저장소 규정은 확인하지 못했다).
- **애드온 자체의 라이선스(사용자 결정 2026-11-16, 방식 B: 코드와 아이콘을 나눠서 표시):** 코드는 **GPL-2.0-or-later**(Kodi 애드온에서 흔한 소프트웨어 라이선스), 아이콘은 CC BY-NC-SA 4.0, 장소 데이터는 CC BY 4.0이다.
  표시는 세 곳이다: `addon.xml`의 `<license>`("GPL-2.0-or-later (code); CC BY-NC-SA 4.0 (icons); CC BY 4.0 (place data). Details: NOTICE.txt"), 저장소 루트의 `LICENSE.txt`(GPL 2 전문, gnu.org 원문)와 `NOTICE.txt`(저작권자 "Copyright (C) 2026 dks", GPL 문구, 부분별 적용 범위·출처·조건),
  아이콘 폴더의 `LICENSE-icons.txt`. `tests/unit/test_licenses.py`가 지킨다. 아이콘의 비영리 조건은 아이콘 파일에만 걸리고 코드에는 걸리지 않는다. GPL은 다른 사람의 영리 사용을 막지 않으므로 코드의 영리 사용까지 막으려면 이 결정을 바꿔야 한다.
  소스 파일마다 SPDX 머리글(`# SPDX-License-Identifier: GPL-2.0-or-later`)은 달지 않았다(필요해지면 일괄로 추가).

### R14 addendum 후속(2026-11-17): 아이콘 교체와 `album.png`의 라이선스

사용자 요청: ① 앨범 목록에서 시스템 앨범 아이콘 5개와 그 아이콘을 보여 주던 열(포스터 열)을 없앤다(작은 유형 아이콘 열은 둔다). ② 앞으로 앨범 아이콘으로 쓸 `~/Downloads/album.png`를 프로젝트에 넣는다. ③ 그 파일의 출처 사이트(freeiconspng.com)의 라이선스를 확인해 라이선스 관련 파일을 맞춘다.
- **삭제:** `resources/skins/Default/media/`의 `DefaultPicture*.png` 6개(Arctic Fuse 3 유래)를 지웠다(`DefaultPicture.png`는 스킨 XML의 대체 이미지로도 쓰였으나 같은 이름이 사용자 스킨에도 있어 그쪽이 쓰인다). Arctic Fuse 3의 CC BY-NC-SA 4.0 표시는 `addon.xml`, `NOTICE.txt`, `LICENSE-icons.txt`에서 모두 없앴다.
- **`album.png`:** 512x411 RGBA PNG, 검은 글리프와 투명 배경, 수정하지 않고 `resources/skins/Default/media/album.png`에 둔다(Kodi가 스킨 XML의 이름을 찾는 폴더이고, `window.media_path("album.png")`가 ListItem 아트용 절대 경로를 준다). 검은색이라 어두운 목록 패널(`FF232830`) 위에서는 거의 안 보인다(`colordiffuse`는 곱셈이라 검정을 밝히지 못한다). 쓰려면 밝은 바탕이나 흰색 복사본이 필요하다.
- **라이선스 확인 결과(2026-11-17, 원문 https://www.freeiconspng.com/copyright-policy.html을 직접 받아 읽음):** 사이트는 이미지의 저작권을 소유하지 않는다고 하고, 사용 허락을 묻지 말라고 하고, 모든 이미지를 "개인 사용에 한해"(`only for personal use`) 제공한다고만 한다. 라이선스 이름도 원작자도 적지 않았다(첫 화면에도 라이선스 문구가 없다). 따라서 **이 아이콘은 오픈 라이선스가 없고 저작권자를 알 수 없으며 재배포 권한이 없다.**
  영리 여부와 상관없다: 비영리로 나눠 줘도 사이트가 허용한 범위(개인 사용)를 넘는다. 이전의 "영리 목적으로 배포하지 않는다" 결정(2026-11-16)으로는 충분하지 않다.
- **사용자 결정(2026-11-17, 같은 날 아래 "후속 2"로 대체됨):** 번들하되 '개인 사용 전용'으로 표시한다(대안은 번들하지 않고 라이선스가 명확한 아이콘으로 교체). 표시한 곳: `addon.xml`의 `<license>`("GPL-2.0-or-later (code); CC BY 4.0 (place data); album.png icon: personal use only, no redistribution. Details: NOTICE.txt")와 설명(en_GB, ko_KR), `NOTICE.txt` 2항(제목 "NOT freely licensed: personal use only"),
  `LICENSE-icons.txt`. `tests/unit/test_licenses.py`와 `tests/unit/test_resources_xml.py`가 지킨다. **이 애드온(zip, 공개 저장소, 패키지)을 다른 사람에게 주려면 먼저 `album.png`를 라이선스가 명확한 아이콘으로 바꾸거나 저작권자의 허락을 받아야 한다.** 저장소는 아직 공개하지 않았고 커밋은 푸시하지 않았다.
- **확인하지 못한 것:** 내려받은 이미지의 개별 페이지 주소를 기록하지 않았다. 페이지에 원작자나 별도 조건이 있으면 이 결론이 바뀔 수 있다. 공식 Kodi 저장소의 아이콘 규정도 확인하지 않았다.

**후속 2(2026-11-17): 라이선스가 있는 아이콘으로 교체.** 사용자가 라이선스가 명시된 비슷한 아이콘을 찾아 달라고 했고, 후보 7곳의 SVG와 `LICENSE` 원문을 GitHub에서 받아 원본과 나란히 렌더링해 비교했다(Carbon `image--copy` Apache-2.0, Ionicons `images` MIT, Phosphor `images` MIT, Bootstrap Icons `images` MIT,
Google Material `collections` Apache-2.0, Pictogrammers MDI `image-multiple`, Lucide `images` ISC). 사용자 결정: **Ionicons `images-outline`(MIT)**. 가장 닮은 것은 Carbon이지만 Apache-2.0은 라이선스 전문과 변경 표시가 필요하고 코드(GPL-2.0-or-later)와의 호환 문제를 따져야 해서, 저작권 문구와 허가 문구만 넣으면 되는 MIT를 골랐다.
- 파일: Ionicons 8.0.13의 `src/svg/images-outline.svg`(저장소 최신 변경 e0efa5f28d61, 2023-01-17)를 `rsvg-convert -w 512`로 512x512 투명 PNG로 바꾼 것이다(그림은 바꾸지 않았다). 원본 `~/Downloads/album.png`(freeiconspng.com)는 쓰지 않는다. 검은 윤곽선이라 어두운 목록 패널 위에서는 안 보이는 점은 그대로다.
- 표시: `addon.xml`의 `<license>`("GPL-2.0-or-later (code); MIT (album.png icon, Ionicons); CC BY 4.0 (place data). Details: NOTICE.txt")와 설명(en_GB, ko_KR), `NOTICE.txt` 2항(MIT 전문과 "Copyright (c) 2015-present Ionic"을 넣었다. MIT는 이 고지를 복사본마다 붙이라고 요구한다), `LICENSE-icons.txt`.
  freeiconspng.com 관련 표시("개인 사용 전용")는 모두 없앴다. 이로써 이 애드온을 공유할 때 아이콘이 막는 것은 없다(MIT 고지를 유지하면 된다). `white.png`는 PictureLib용으로 만든 단색 이미지라 라이선스 문제가 없다.
- 이전 "개인 사용 전용" 제약에 대한 "배포 전 교체 필요" 경고는 해소되었다. 공식 Kodi 저장소의 규정은 여전히 확인하지 않았다.

**후속 3(2026-11-17): 흰색 버전과 앨범 목록 연결.** `album.png`(검은 윤곽선)는 연결하지 않아 화면에 변화가 없었고, 어두운 패널(`FF232830`, 초점 `FF12B2E7`)에서는 검은색이 보이지 않는다(`colordiffuse`는 곱셈이라 검정을 밝히지 못한다). 같은 Ionicons SVG의 선 색 `#000`을 `#fff`로 바꿔 `rsvg-convert -w 512`로 렌더링한 `album_white.png`(512x512, 불투명 픽셀은 모두 흰색이고 알파는 검은 버전과 같다)를 더했다.
앨범 목록의 모든 행이 이 아이콘을 쓴다(ListItem 아트는 절대 경로가 필요해서 `window.media_path`를 쓴다). MIT 허가 문구 고지는 두 파일에 같이 적용되므로 `NOTICE.txt` 2항과 `LICENSE-icons.txt`, `<license>`, 설명(en_GB, ko_KR)이 두 파일을 함께 가리킨다. `album.png`(검은색)는 지금 쓰이지 않는다(밝은 바탕에서 쓸 때를 위해 둔다).

### R14 addendum 후속(2026-11-19): 공식 Kodi 저장소 규칙 점검, 라이선스 파일 합치기, 배포 패키지 제외 목록 (tasks T172, T173)

**사용자 결정(2026-11-19): 지금은 공식 Kodi 저장소에 제출할 계획이 없다.** 아래 점검은 나중을 위한 기록이고, 해야 할 일은 선택 작업 T173으로 올렸다.

**출처와 한계.** `kodi.wiki`는 도구의 가져오기에 403을 돌려주었다. 규칙 페이지(Add-on rules) 원문은 브라우저처럼 보이는 User-Agent로 curl 한 번 받아 읽었고, 같은 방식의 두 번째 요청(Addon.xml 위키 페이지, `<license>` 안내)은 권한 시스템이 거부해서 그만두었다. 그래서 위키의 `<license>` 표기 안내는 읽지 못했다. 규칙 페이지는 날짜를 알 수 없고 일부 문구가 오래됐다(13.x, 11.x 예시).
GitHub에서 확인한 것: `xbmc/repo-scripts`에는 `nexus`, `omega`, `piers` 분기가 있고 `omega` README는 "Kodi v21 Omega builds and higher only"라고 한다. `omega` 분기의 add-on 24개(폴더 25개에서 `.github` 제외) 중 12개의 `addon.xml` `<license>`를 읽었다(절반 표본): 모두 단일 SPDX 식별자다(`GPL-2.0-only` 4, `GPL-3.0-only` 2, `GPL-2.0-or-later` 1, `GPL-3.0-or-later` 1, `MIT` 2, `Apache-2.0` 1, 그리고 현재는 폐기된 식별자인 `GPL-3.0` 1).
Kodi 22 Piers: `xbmc/xbmc`의 pre-release 22.0rc1(2026-09-27), 22.0rc2(2026-11-10)가 있다.

**규칙(위키 원문 요약, 우리와 관련된 것).** Python 3 호환. `LICENSE.txt` 필수(스킨은 CC-BY-SA 3.0, 그 밖에는 GPL v2+ 권장, "most copy left licenses will suffice", 독점 라이선스 불가). 모든 파일이 합법적으로 자유롭게 배포 가능해야 함. 컴파일·난독화 파일 불가(이진 파일). 수익화 불가. 다른 add-on 포함 불가. 불필요한 파일(`.pdf`, `.doc` 등) 불가.
파일: 경로는 소문자(예외는 README, COPYING, `LICENSE.txt`와 `resources/skins/Default`), XML에 선언 필수, UNIX 줄 끝, BOM 없음, 실행 권한 없음, `en_GB` 메타데이터 필수, `icon.png`(256x256 또는 512x512, 투명 없는 단색)와 `fanart.jpg`(1280x720, 1920x1080, 3840x2160) 필수.
코드: 문자열은 모두 현지화, `special://` 경로는 번역, 데이터는 프로필 폴더(`addon_data`)에 두고 그 밖의 파일 접근은 사용자 확인이 필요, Kodi DB 직접 접근 불가(JSON-RPC 사용), 분석 도구 불가, `print()` 대신 `xbmc.log()`를 **debug 수준만**, 플러그인이 `Container.SetViewMode`·`SetSortMethod`로 보기를 강제하지 않을 것.
제출: 새 안정판의 첫 RC부터는 이전 버전 분기에 새 add-on을 받지 않는다(규칙 15). 갱신은 자주 하지 않는다(주 1회 넘으면 이상, 월 1~2회가 적당).

**대조 결과(2026-11-19).**
- **이미 맞음:** Python 3, `LICENSE.txt`(GPL 2 원문), 자유·합법 파일(비영리 아이콘 제거 완료, MIT 아이콘, CC BY 4.0 데이터), 문자열 현지화, `en_GB` 메타데이터, XML 선언, BOM·CRLF 없음, `xbmcvfs.translatePath`, 데이터는 프로필 폴더, Kodi DB 직접 접근 없음, `SetViewMode`·`print` 없음, 수익화 없음, 다른 add-on 포함 없음. 실행 비트는 작업 폴더(fuseblk)에서만 그렇게 보이고 git 모드는 모두 100644다(`core.fileMode=false`). 공식 저장소에 MIT add-on(`script.wetrakr`, `service.seenr`)이 있어 MIT 아이콘은 문제없을 것으로 본다.
- **안 맞음:** (1) `icon.png`와 `fanart.jpg`가 없고 `addon.xml`에 `<assets>`도 없다. (2) 대문자 파일명 `NOTICE.txt`(2026-11-19에 합쳐서 해소)와 `resources/skins/Default/media/LICENSE-icons.txt`. (3) 저장소 루트의 개발 파일(`.claude`, `.specify`, `specs`, `tests`, `tools`, `poc`, `docs`, `AGENTS.md`, `pyproject.toml`)이 패키지에 들어가면 안 됨(아래 `.gitattributes`로 해소). (4) 로그에 `info`·`warning`·`error`를 14곳에서 쓴다(`debug`는 3곳). 규칙은 debug만이라고 하지만 검토자가 얼마나 엄격한지는 모른다. (5) 새 제출은 Kodi 22 `piers` 분기가 대상이 될 수 있으나(RC1 이후 이전 분기 마감), 이 add-on은 Kodi 21.3에서만 시험했다(PRD §9.1).
- **논의될 수 있음(확신 낮음):** 사용자 Source(사진 폴더)를 읽는 것은 "프로필 밖 접근은 사용자 확인 필요" 규칙에 걸릴 수 있다(우리는 읽기 전용이고 Kodi에 등록된 Source만 읽는다). `resources/data/geonames-cities15000.tsv.gz`는 압축 데이터라 검토자가 물을 수 있다(풀면 약 1 MB, 452 KB 압축). `script.*` id라서 `repo-scripts`가 후보지만 플러그인 확장점도 있어서 `repo-plugins`일 수도 있고, 이는 확인하지 못했다.
- **SPDX.** 라이선스를 짧은 표준 식별자(`GPL-2.0-or-later`, `MIT`, `CC-BY-4.0`)로 적는 규격이다. 식은 `A AND B`로 묶는다. `addon.xml`의 `<license>`에 쓰는 것과 소스 파일 머리글(`# SPDX-License-Identifier: ...`)에 쓰는 것이 있다. 지금 `<license>`는 자유 문장("GPL-2.0-or-later (code); MIT (album icons, Ionicons); CC BY 4.0 (place data). Details: LICENSE.txt")이다. 선택지: (a) `GPL-2.0-or-later`만 적고 아이콘·데이터는 `LICENSE.txt`로 설명(공식 관행과 같고 가장 단순), (b) `GPL-2.0-or-later AND MIT AND CC-BY-4.0`(정확하나 저장소 도구가 식을 받는지 확인 못함), (c) 지금 그대로. 파일 머리글은 공식 저장소가 요구하지 않는다(규칙 본문은 `LICENSE.txt`만 요구). 파이썬 파일 약 140개에 한 줄씩 넣는 일이라 제출·공개 직전에 스크립트와 지키는 테스트로 하면 된다. 어느 쪽도 지금은 하지 않는다.

**라이선스 파일 합치기(사용자 요청, T172).** `NOTICE.txt`의 내용(항목 1 코드, 2 아이콘, 3 장소 데이터)을 `LICENSE.txt` 맨 위로 옮기고 그 뒤에 "4. GNU General Public License, version 2 (full text)" 항목으로 GPL 2 원문을 그대로 붙였다(원문 바이트는 바뀌지 않았고 파일 끝에 그대로 있다). 항목 1의 "전문은 LICENSE.txt에 있다"는 문장은 "항목 4에 있다"로 바꿨다. `NOTICE.txt`는 지웠고, 이를 가리키던 `addon.xml`(`<license>`와 설명 en_GB·ko_KR)과 `LICENSE-icons.txt`는 `LICENSE.txt`를 가리키게 바꿨다. `<license>` 문장은 끝의 "Details: LICENSE.txt"만 바뀌었다. `LICENSE-icons.txt`는 이름 규칙(대문자)이 문제될 수 있으나 요청이 없어 그대로 둔다(T173). 이 문서 앞쪽 addendum의 `NOTICE.txt` 언급은 당시 기록이라 그대로 둔다.

**배포 패키지 제외 목록(사용자 요청, T172).** 저장소 루트의 `.gitattributes`가 사용자에게 필요 없는 `.claude`, `.specify`, `specs`, `tests`, `tools`, `poc`, `docs`, `AGENTS.md`, `pyproject.toml`과 `.gitignore`, `.gitattributes` 자신을 `export-ignore`로 표시한다. `git archive`(와 그것으로 만든 zip)에는 `addon.xml`, 진입점 4개, `LICENSE.txt`, `resources/`만 남는다. 실제 저장소 HEAD로 확인: 최상위는 `addon.xml`, `context_library.py`, `context_slideshow.py`, `default.py`, `resources`, `service.py`뿐이다. `AGENTS.md`, `.claude/`, `poc/`는 이미 `.gitignore`에 있어서 추적되지 않지만(archive에도 안 들어감) 요청대로 적었다.
`tests/unit/test_gitattributes.py`가 지킨다: 임시 git 저장소에 이 `.gitattributes`와 개발용·애드온용 경로를 하나씩 두고 `git archive`가 애드온 파일만 내는지, 그리고 저장소의 최상위 항목이 새로 생기면 애드온 파일로 이름을 올리거나 표시하지 않는 한 실패하는지를 본다(변이: `/tests` 줄 삭제, `/resources` 표시 추가, `/.gitattributes` 줄 삭제가 모두 실패를 일으킴). `.gitattributes`는 `git archive`와 GitHub 소스 zip에만 영향을 준다. Kodi가 설치용으로 쓰는 zip은 T143의 `tools/package.py`(포함 목록 방식)가 만들며, 둘은 같은 결과(애드온 파일만)를 내야 한다. 개발 PC의 Kodi는 저장소 폴더를 심볼릭 링크로 쓰므로 영향이 없다.

**패키지 도구 삭제(2026-12-04, 사용자 결정, T247).** 저장소를 GitHub에 올리고 Release로 배포하므로 `tools/package.py`를 지운다.
- GitHub의 소스 압축은 `git archive`로 만들어 `export-ignore`를 따른다. 저장소 사본에서 `git archive --prefix=script.picturelib-0.1.0/`로
  만든 zip과 지우기 전 도구의 zip은 파일 105개가 바이트까지 같았다. 다른 것은 최상위 폴더 이름과 zip 주석(커밋 ID)이다.
- Kodi 21.3은 zip의 최상위 폴더가 하나면 되고(`CAddonInstaller::InstallFromZip`), `addon.xml`의 ID로 된 폴더에 푼다
  (`CFilesystemInstaller::InstallToFilesystem`, `UnpackArchive`). `ZipManager`는 zip 끝의 주석을 넘어 중앙 디렉토리를 찾는다.
- 새 최상위 항목이 배포에 섞이지 않게 하는 것은 계속 `.gitattributes`와 `tests/unit/test_gitattributes.py`가 맡는다.
- 버린 것: 커밋하지 않은 작업본의 zip(개발 중에는 심볼릭 링크), 바이트가 고정된 배포 파일(GitHub은 압축 방식이 바뀔 수 있다고
  밝힌다; 필요해지면 Release에 zip을 첨부한다).

### R14 addendum 후속(2026-11-19): 표준 앨범 만들기(Q9) 확인 뒤 화면 수정 (tasks T174)

사용자가 Q9를 확인했고(통과: 폴더 수에 하위 포함, 같은 항목을 다시 넣으면 "이미 있음" 건수 알림, Delete 단추와 컨텍스트 메뉴 "Remove"로 구성원 빼기, 저장 뒤 Trip의 포스터와 결과 수 83) 화면 수정을 여섯 가지 요청했다. tdd-agent가 복사본에서 구현했고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3098 passed, 시험 69개 추가). 실제 Kodi에서 모양은 아직 보지 못했다(Tier 2는 T098).
- **앨범 목록의 선택 막대(요청 1).** 포커스가 오른쪽 버튼으로 가면 커서 행이 보이지 않았다. Kodi의 목록 컨트롤은 포커스가 없어도 커서 행을 focusedlayout으로 그린다(`GUIBaseContainer.cpp`의 `focused = (current == GetOffset() + GetCursor())`에는 포커스 검사가 없다, 두 태그를 직접 확인). 그래서 focusedlayout 안에서 `Control.HasFocus(50)`로 갈라 그린다: 포커스가 있으면 파란 초점 막대, 없으면 연한 회색 행 `FF3C4450`과 왼쪽 6px 파란 띠. 제안한 `FF2E353F`는 목록 바탕 `FF232830`과 채널당 15밖에 차이가 나지 않아(선택 행 위에서는 11) 시험이 요구하는 20에 못 미쳤다. 시험은 Kodi의 그리기 순서와 알파 합성대로 각 행(보통 행, 선택 행, 초점 커서, 포커스 없는 커서, 선택 + 커서)이 실제로 보일 색을 계산해 서로 20 이상 다름을 확인한다.
- **키보드 Delete 키(요청 6).** `system/keymaps/keyboard.xml`은 `<delete>`를 FileManager, Pictures, Videos, AddonSettings, TV·라디오 창 등 특정 창에만 매핑하고 `<global>`에는 없다(두 태그, 19곳). Python 창은 ID 13000–13099(`WINDOW_PYTHON_START`)이고 `CWindowTranslator::GetFallbackWindow`가 이를 전역 구역(-1)으로 보내서, Delete를 눌러도 액션은 `ACTION_NONE`(0)이다. 그러나 `CAction`은 키의 버튼 코드를 보존하고 `WindowXML::OnAction`이 모든 액션을 Python `onAction`에 넘기므로 `Action.getButtonCode()`로 알 수 있다. 코드는 `KEY_VKEY(0xF000) | XBMCVK_DELETE(0x87) = 0xF087`(`XBMC_vkeys.h`와 `Key.h`/`KeyIDs.h`를 직접 확인, 두 태그 같음)이고 Shift는 글자 아닌 키에서는 떨어져 나가 같은 코드지만 Ctrl, Alt, 길게 누르기는 코드가 달라 무시한다. `XBMCVK_DELETE`는 Python에 노출되지 않아 `window.DELETE_KEY = 0xF087`을 리터럴로 두고 출처를 주석에 적었다. `ACTION_DELETE_ITEM`(80)은 두 태그에 있으나 기본 키맵으로는 스크립트 창에 오지 않아 쓰지 않았다. 사용자가 `~/.kodi`에서 Delete를 전역에 매핑했다면 동작이 다를 수 있다(확인하지 않았다). 동작: 앨범 패널(목록 50)에 포커스가 있을 때만 선택 구성원(없으면 포커스 항목)을 뺀다. `Action.getButtonCode`를 `tests/fakes/kodi_api.json`과 가짜에 넣었고 `fakekodi.key(code)`가 그 키를 전한다.
- **표준 관리자 화면(요청 2~5).** 이름 입력란은 어두운 바탕 `FF101317`과 2px 테두리(`FF555E6B`, 포커스에서 `FF12B2E7`). "Change" 단추는 없애고 썸네일 뒤의 판(1155,5 130×80)이 단추 22이며 포커스에서 파란 판이 둘레로 보인다. 자동(또는 포스터의 Source가 없어짐)이면 `poster_auto.png`를 보인다(`_show_poster`가 `media_path`로). 문자열 30223은 쓰는 곳이 없어져 두 `.po`에서 지웠고, 쓰지 않는 문자열 ID를 막는 시험이 없어서 `test_every_string_is_used_by_the_add_on`을 더했다(30223만 걸렸다). 소스 패널(탭, 경로, 목록 51)이 왼쪽(x=40), 앨범 패널(목록 50)이 오른쪽(x=880)이다. 가운데 단추 34는 100×100이고 70×70 `arrow_add.png` 이미지를 두 포커스 상태에서 모두 보인다. 앨범 패널 목록은 높이 560(8행, 이전 630)이며 그 아래(880,730)에 `Delete` 단추가 있어 앨범 패널의 것임이 보인다. OK와 Cancel은 아래 오른쪽에 그대로다. 이동: 이름 ↓ 탭, 포스터 ↓ 목록 50(탭이 아니라, 바꾸려면 컨트롤 22의 `ondown`을 31로), 51 → 34 → 50, 50 ↓ Delete 단추, OK ← 목록 51. 시험: 모든 컨트롤이 1600×900 패널 안에 있음, 포커스 가능한 컨트롤은 서로 겹치지 않음, 모든 이동 방향이 그쪽에 있는 포커스 가능한 컨트롤로 이어짐, 51에서 모든 컨트롤에 닿음, 소스 패널이 앨범 패널의 왼쪽이고 화살표가 둘 사이에 있음, 이름 입력란의 테두리와 바탕 색 차이.
- **아이콘(요청 3, 4).** Ionicons v8.0.13(MIT)에서 만들었다. `arrow_add.png` = `src/svg/arrow-forward.svg`(sha256 `6aa2a3ba…c7d3ab`, `arrow-forward-outline.svg`와 바이트 동일), `poster_auto.png` = `src/svg/color-wand-outline.svg`(sha256 `ed85003f…f02c9`). 기존 앨범 아이콘과 같은 방법이다: `sed 's/#000/#fff/g'` 뒤 `rsvg-convert -w 512 -h 512`(2.62.3). 같은 처리로 `images-outline.svg`에서 기존 `album_dark.png`와 `album_white.png`가 바이트까지 똑같이 재현됨을 확인했다. 마법봉 끝은 색이 없는 채움 도형이라 `fill="#fff"`를 더 주었다(`LICENSE-icons.txt`, `LICENSE.txt`에 적음). 자동 포스터 후보는 `color-wand-outline`, `sparkles-outline`, `image-outline`을 실제 크기(70×70)로 회색·파랑 판 위에서 보고 골랐다: 마법봉이 "자동"을 가장 흔하게 뜻하고 읽히며, 반짝임은 요즘 "AI"로 읽히고, `image-outline`은 "사진"이지 "자동"이 아니고 깨진 이미지나 앨범 아이콘처럼 보인다. 출력 PNG sha256: `arrow_add.png` `109b3906…bfbbf`, `poster_auto.png` `37d0bfe9…e1283`. 모두 512×512 투명 배경이고 시험이 흰 아이콘의 모든 불투명 화소가 흰색인지 디코딩해 확인한다. 라이선스 표시도 바뀌었다: `addon.xml`의 `<license>`는 "GPL-2.0-or-later (code); MIT (icons, Ionicons); CC BY 4.0 (place data). Details: LICENSE.txt"가 되었고(앞의 "album icons"가 "icons"로), 설명 en_GB·ko_KR이 네 파일과 세 원본 아이콘을 적고, `LICENSE.txt` 항목 2의 제목은 "2. Icons: album_dark.png, album_white.png, arrow_add.png and poster_auto.png (MIT License, Ionicons)"다.
- **미해결·결정 대기.** ① 표준 관리자의 두 목록(50, 51)에도 같은 "보이지 않는 커서" 문제가 있다: 포커스가 화살표나 Delete 단추에 있으면 소스에서 무엇을 넣을지, 앨범 패널에서 무엇을 뺄지 보이지 않는다. 앨범 목록과 같은 방법을 적용할 수 있다(요청 범위 밖이라 하지 않았다; 사용자가 같은 날 요청해 T175에서 적용했다, 아래 후속). ② 스마트 관리자(§4)도 같은 모양으로 할지는 US5 때 정한다. ③ 포스터 ↓의 이동 대상(목록 50 또는 탭).
- **실제 Kodi에서 볼 것(Q9a).** 아래 quickstart 행.

### R14 addendum 후속(2026-11-19): T174 뒤 표준 관리자 수정 다섯 가지 (tasks T175)

사용자가 T174의 화면을 보고 다섯 가지를 더 요청했다. tdd-agent가 복사본에서 구현했고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3166 passed, 시험 68개 추가, tdd-agent가 한 변경 실험 41개를 모두 시험이 잡았다고 보고했다). 실제 Kodi에서 모양은 아직 보지 못했다(Q9b).
- **두 목록의 커서(요청 1).** 앨범 목록(§T174)과 똑같이 목록 50과 51의 focusedlayout에 포커스가 없을 때의 연한 회색 행 `FF3C4450`과 왼쪽 6px 띠를 넣었다. 앨범 목록의 커서 시험을 목록별로 돌게 일반화했다(앨범 목록 50, 표준 목록 50, 표준 목록 51). 색 차이가 20 이상임을 Kodi의 그리기 순서와 알파 합성대로 계산한다.
- **포스터 간격과 오른쪽 정렬(요청 2).** 영어 "Album name"은 Estuary 글꼴(`font13` = Noto Sans 30px)에서 181px이라 이름 입력란의 테두리(x=238)까지 17px 떨어져 보인다(PIL로 측정). 포스터도 같게 하려고 "Poster" 글자를 오른쪽 정렬로 두고 상자의 오른쪽 끝을 판(plate)의 왼쪽 끝에서 17px 앞(1413)에 둔다. 판은 x=1430..1560, 썸네일은 x=1435. 1560은 Cancel과 두 목록의 오른쪽 끝이다. 글자가 오른쪽 정렬이라 이 간격은 언어와 상관없이 같다(앨범 이름 쪽은 왼쪽 정렬이라 한국어로는 간격이 더 넓다).
- **Delete 단추 오른쪽 정렬(요청 3).** x=1300(오른쪽 끝 1560). Cancel 바로 위에 오므로 이동을 위치에 맞게 고쳤다: 40 ↓ Cancel(42), 42 ↑ 40, OK(41) ↑ 목록 50. 지금 위치로는 각 방향이 가장 가까운 컨트롤로 이어지는지를 기하로 확인하는 시험도 더했다.
- **단위와 개수(요청 4).** 기존 문자열 30239("{count} items", 한국어 "{count}개")를 그대로 쓰고 `ui/common.count_text`를 앨범 목록과 표준 관리자가 함께 쓴다. 소스 패널은 두 탭 모두, 앨범 패널은 폴더와 앨범 구성원에 단위가 붙은 수를 보이고 사진은 수가 없다. 폴더는 하위 포함 등록된 파일 수(`FolderView.picture_count`), 앨범은 `Albums` 탭과 같은 결과 수(`readmodels.album_view`)이며, 창을 열 때(또는 `→`로 넣을 때) 센 값이고 갱신하지 않는다. 등록된 사진이 없어진 폴더는 "0 items".
  단위가 붙어 수 칸을 늘려야 했다. Estuary 글꼴로 "10,000 items"는 179px, "1,000,000 items"는 221px(PIL 측정)이라 수 칸을 230px(430..660)로 했다. 그러면 사진 파일 이름까지 좁아지므로 이름 칸을 둘 둔다: 수가 없는 행(`String.IsEmpty(ListItem.Label2)`)은 580px, 수가 있는 행은 340px(포커스 행은 둘 다 글자가 흐른다). 사진 이름은 전보다 넓다(440 → 580).
- **경로 막대(요청 5).** ① 어두운 막대(`FF12151A`)를 경로 뒤에 깔았다. 처음 제안한 범위의 밝은 쪽 `FF171B21`은 패널 `FF232830`과 15밖에 차이가 나지 않아 시험의 기준(20)에 못 미쳤다. ② 글꼴은 한 단계 작은 `font12`다. Estuary의 Default 글꼴 세트는 font10=23, font12=25, font13=30이고 Arial 세트는 18, 22, 27이다. 단계가 정해져 있어 3pt 규칙은 쓰지 않았다. 스킨에 `font12`가 없으면 `GUIFontManager::GetFont`가 `font13`으로 돌아가(20.5, 21.3 소스 확인) 작아지지 않을 뿐 문제는 없다. ③ 자동 스크롤은 일반 `label`로는 안 된다: `CGUILabelControl`의 생성자가 `SetScrollLoopCount(2)`를 부르고 `CGUILabel::Process`가 두 바퀴 뒤 스크롤을 영구히 끈다(`scroll`이 `ALWAYS`일 때 `SetWidthControl(minWidth, true)`로 켜지만 다시 켜지 않는다, 두 태그 같음). `fadelabel`(`CGUIFadeLabelControl`)은 하나뿐인 라벨도 계속 돌려 쓰고 포커스를 받지 않는다. 그래서 컨트롤 33을 `fadelabel`로 바꾸고 `scrollout`을 끄고(끝이 보일 때까지 흐름, 마지막 폴더가 중요하다) `pauseatend` 2000ms(기본값은 0, 확인: `GUIControlFactory.cpp`)를 주었다. 막대 안쪽에 양옆 10px를 두었다(멈춰 있는 글자는 `textoffsetx`만큼 들어가 그려지지만 스크롤하는 글자는 `RenderScrolling(m_posX, …)`로 컨트롤의 왼쪽 끝에서 그려지므로, `textoffsetx` 대신 컨트롤 자체를 안쪽에 두었다).
  Python은 `ControlFadeLabel`의 `reset()`과 `addLabel()`을 쓴다(`setLabel`은 없다). 두 태그의 `legacy/Control.h`, `Control.cpp`(`addLabel`은 `GUI_MSG_LABEL_ADD`, `reset`은 `GUI_MSG_LABEL_RESET`), `Window.cpp`(`GUICONTROL_FADELABEL`)에서 이름과 동작이 같음을 확인했고 `tests/fakes/kodi_api.json`과 가짜 `ControlFadeLabel`에 넣었다. `setScrolling`은 쓰지 않아 넣지 않았다.
- **알아 둘 점(고치지 않음).** ① 영어 "1 items"(단수 처리 없음, 앨범 목록과 같다). ② 스마트 앨범은 아직 결과 수 함수가 없어(US5) 스마트 앨범이 구성원이 되면 `album_view`가 `UnknownAlbumTypeError`를 낸다. 앨범 목록과 `Albums` 탭이 이미 같다. ③ `addLabel`의 글자는 Kodi가 정보 라벨로 읽으므로 이름이 `$INFO[...]`인 폴더는 해석된다(이전 `setLabel`도 같다). ④ 경로에 `redact`를 부르는 것은 방어일 뿐이다(경로는 identity key라 자격 증명이 없다).
- **미해결.** ① 최상위와 `Albums` 탭에서 경로 막대가 비어 보인다(자리 표시 글자를 넣지 않았다). ② 스마트 관리자(§4)의 모양은 US5 때. ③ 포스터 ↓의 이동 대상(목록 50 또는 탭; 2026-11-20 사용자 결정: 지금처럼 구성원 목록).

### R14 addendum 후속(2026-11-20): 앨범 목록 System·User 제목, 대상 규칙, 표준 관리자 화살표 이동 (tasks T176)

사용자가 T175의 화면을 보고 앨범 목록과 표준 관리자를 더 요청했다. tdd-agent가 복사본에서 구현했고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3233 passed, 시험 67개 추가; tdd-agent가 한 변경 실험 약 30개를 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 모양과 커서 이동은 아직 보지 못했다(Q9c).
- **System·User 제목(요청).** 설정 화면이 "Options"와 "Actions"로 나누듯, 앨범 목록에 제목 행 "System"(시스템)과 "User"(사용자)를 같은 목록 50 안에 넣는다. 목록은 [System 제목, 시스템 앨범 5개, User 제목, 사용자 앨범]이다. 두 제목은 항상 보인다(사용자 앨범이 없어도 "User"가 있다). 제목은 `header` 속성(`true`)을 가진 목록 항목이고 `album_type`, 수, 아이콘이 없다. 스킨은 제목을 글자(`font12`, `FF8C98A8`)와 그 밑의 2px 선(`FF3C4450`)으로 그리며, itemlayout과 focusedlayout에서 똑같이 그린다(초점 막대, 커서 띠, 선택 색, 아이콘, 수를 모두 `String.IsEmpty(ListItem.Property(header))` 조건으로 감춘다). 제목 문자열은 30240·30241(30223은 2026-11-19에 삭제한 번호라 쓰지 않았다).
- **커서가 제목에 서지 않게 하기**(→ 2026-11-21 T178에서 없앴다: 제목에도 커서가 서고 OK로 접고 펼친다). Kodi 목록에는 "초점을 받지 않는 행"이 없다. 그래서 Python이 옮긴다. `legacy/WindowXML.cpp`의 `WindowXML::OnAction`은 "do the base class window first, and the call to python after this"라 C++ 창이 먼저 커서를 옮기고 Python의 `onAction`은 그 뒤에 불린다(20.5, 21.3 소스 확인). 목록에 포커스가 있을 때 `onAction`이 끝나면 커서가 제목이면 `selectItem`으로 진행 방향의 가장 가까운 앨범 행으로 옮긴다(`ACTION_MOVE_UP`, `ACTION_PAGE_UP`은 위, 나머지 동작은 아래; 그쪽에 없으면 반대쪽). 창을 열 때와 목록을 다시 읽을 때도 같다(첫 앨범에서 시작). 제목에서는 Space·0·컨텍스트 메뉴 "선택", OK, Edit, Delete가 모두 아무 일도 하지 않는다(선택 토글은 커서를 옮기기 전에 판단한다: 제목에서 누른 Space가 옮겨 간 앨범을 선택하지 않는다). 뒤로 가기로 창이 닫힌 뒤에도 `onAction`은 이 마무리를 한 번 더 거친다. 이때 `getFocusId`는 예외를 내지 않는다(포커스가 없어도 -1이 아니라 0을 돌려준다: `CGUIControlGroup::GetFocusedControlID`, 20.5, 21.3 소스). 닫힌 창에서 `getSelectedPosition`이 되는지는 확인하지 못했다(Q9c: 뒤로 가기와 Close 뒤 kodi.log에 오류가 없는지 본다).
  `ACTION_MOVE_UP`(3), `ACTION_MOVE_DOWN`(4), `ACTION_PAGE_UP`(5), `ACTION_PAGE_DOWN`(6)을 두 태그의 `ActionIDs.h`와 `AddonModuleXbmcgui.i`에서 확인해 `tests/fakes/kodi_api.json`과 가짜에 넣었다. 운영 코드(`kodi/window.py`)는 위쪽 둘만 쓴다.
- **시스템 앨범 제목을 회색으로(요청).** 시스템 앨범은 수정·삭제할 수 없으므로 제목 글자만 약간 회색이다: 일반 행 `FF9AA0A8`(사용자 앨범 `FFDDDDDD`), 포커스 행 `FFCDD8E0`(`FFFFFFFF`). `ListItem.Property(album_type)`이 `system`인지로 제목 라벨을 둘 두었다(수 글자는 그대로). 일반 행의 두 라벨에는 `selectedcolor`(파랑)가 있어 선택하면 파랗게 바뀐다. 포커스 행의 라벨에는 `selectedcolor`가 없다: 있으면 파란 초점 막대 위에 파란 글자가 되기 때문이다. 그래서 포커스를 받은 채 선택된 시스템 앨범의 이름은 회색으로 남는다. 읽기 쉬움은 새로 정한 규칙으로 시험한다(제목과 아래 막대의 밝기(RGB 합) 차이가 사용자 앨범 제목의 절반 이상).
- **목록 아래 고정 안내(요청).** 목록 컨트롤 밖(그래서 스크롤하지 않는)에 안내 라벨을 두었다. 목록 높이를 780에서 720으로 줄이고, 목록 판(y 95..885) 안 y=826에 2px 구분선, 그 아래(40/832, 1180×48, `font12`, `FF9AA3AE`)에 문자열 30242: "Press Space or 0 to select or deselect albums."(한국어 "Space 또는 0 키를 눌러 앨범을 선택하거나 선택을 해제합니다."). "0"이 맞는지 두 태그의 기본 키맵으로 확인했다: 키보드 Space는 `Pause`, 키보드 0과 숫자패드 0은 `Number0`(`keyboard.xml` 전역), 리모컨 0도 `Number0`(`remote.xml` 전역). 셋 다 이미 선택 토글(`ACTION_PAUSE`, `REMOTE_0`)에 연결되어 있다(R14 본문).
- **Edit과 Delete의 대상(요청).** `Edit`은 **커서 앨범만** 대상으로 한다(마지막으로 포커스를 받은 항목, 곧 T174가 보이는 커서 띠). Space로 선택한 앨범은 조용히 무시한다. 예: Random pictures를 선택한 뒤 Trip으로 내려가 오른쪽 버튼으로 가서 Edit하면 Trip을 편집하고 알림이 없다. 커서가 시스템 앨범이면 이전과 같은 "시스템 앨범은 편집할 수 없습니다." 알림이 뜬다(아래 알아 둘 점 ①). `Delete`는 규칙이 같다: 명시적으로 선택한 앨범(선택 순서), 없으면 커서 앨범. 예: Random pictures를 선택하고 Trip으로 가서 Delete하면 시스템 앨범은 삭제할 수 없다는 알림이 뜨고 아무것도 지워지지 않는다. 운영 코드에서 바뀐 것은 `Edit`뿐이고 Delete는 시험으로 못 박았다.
- **표준 관리자(요청).** XML만 바꿨다: 큰 화살표(34) ↑ 이름 입력란(20), ↓ OK(41); 소스 목록(51) ← `Folders/Files` 탭(31); 구성원 목록(50) → `Delete`(40). 큰 화살표와 구성원 `Delete` 단추(키보드 Delete 키와 컨텍스트 메뉴 "Remove"도)의 대상 규칙은 이미 "선택한 항목(선택 순서), 없으면 그 목록의 커서 항목"이었고 `..`는 넣지 않는다. 기존 시험이 일부를 이미 못 박고 있어(`test_add_without_a_selection_adds_the_focused_item`, `test_delete_without_a_selection_removes_the_focused_member`, `test_parent_entry_is_never_selected_or_added`) 빠진 둘(선택이 커서와 다른 항목일 때 선택이 이긴다)만 더했다.
- **알아 둘 점(고치지 않음).** ① 커서가 시스템 앨범일 때의 `Edit`은 알림을 남겼다(사용자는 "선택된 시스템 앨범을 무시하므로 알림이 불필요"라고 했는데, 이 경우를 따로 말하지 않았다; 아무 반응이 없으면 혼란스러워 둔다. 사용자 확인 대기). ② 위쪽 끝은 돌아 나가지 않는다: "System" 제목이 0번 행이라 첫 앨범에서 ↑를 누르면 제목에 걸렸다가 첫 앨범으로 돌아온다. 마지막 앨범에서 ↓는 첫 앨범으로 돌아 나간다. ③ 마우스 휠 위쪽 같은 다른 이동 동작은 "아래"로 센다. ④ 소스 목록 ←는 활성 탭이 아니라 항상 `Folders/Files` 탭(31)이다(↑와 같다). 조건부 이동(`<onleft condition=...>`)은 Kodi가 지원하지만(`GetActions`의 `condition` 속성) 쓰지 않았다(→ 2026-11-21 T177에서 ←와 ↑ 모두 활성 탭으로 바꿨다).
- **Tier 2에서 볼 것(Q9c).** 제목과 구분선의 모양, 회색 제목의 읽기 쉬움, 한국어 안내가 `font12`로 한 줄에 들어가는지, 키를 누르고 있을 때 커서가 제목에 걸렸다가 넘어가는 깜빡임과 되튀김, 마우스로 제목 위를 지나갈 때, `String.IsEqual(ListItem.Property(album_type),system)`이 목록 레이아웃 안에서 항목마다 평가되는지, 아래쪽 끝에서 첫 앨범으로 돌아 나가는지, `getSelectedPosition`이 `selectItem` 직후 바뀐 값을 주는지(`_fill`은 읽지 않고 계산한다).
- **미해결.** ① 최상위와 `Albums` 탭의 경로 막대 자리 표시 글자(→ 2026-11-21 사용자가 "Picture Sources", "User Albums"로 정했다, T177). ② 스마트 관리자(§4)의 모양은 US5 때.

### R14 addendum 후속(2026-11-21): 소스 목록 ←·↑의 활성 탭 이동, 경로 막대 문구, 포커스 행 글자색, 안내 전구 (tasks T177)

사용자가 T176 보고를 보고 세 가지를 더 요청했다(그리고 ↑도 같이 하기로 답했다). tdd-agent가 복사본에서 구현했고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3258 passed, T176 뒤 3233에서 25개 늘었다). 실제 Kodi에서 모양과 이동은 아직 보지 못했다(Q9d).
- **소스 목록 ←와 ↑가 켜져 있는 탭으로(요청).** 근거(Kodi 20.5, 21.3 소스): `CGUIControlFactory::GetActions`는 같은 이름의 태그를 모두 읽어 `condition` 속성과 함께 쌓고, `CGUIAction::GetNavigation`은 문서 순서대로 첫 번째로 "정수이고 조건이 비었거나 참인" 항목의 값을 돌려준다. 그래서 조건이 있는 `<onleft condition="…">32</onleft>`를 먼저, 조건 없는 `<onleft>31</onleft>`를 뒤에 둔다(`onup`도 같다). 조건에 쓰는 `Window.Property(source_tab)`은 창 인자가 없으면 `GetWindowWithCondition(contextWindow, 0)`이 문맥 창(0은 없음), 맨 위 모달 대화상자, 활성 창의 순서로 찾아 우리 창(모달)에 닿는다(`GUIControlsGUIInfo.cpp`의 `WINDOW_PROPERTY`, `GUIInfoHelper.cpp`). `String.IsEqual`은 양쪽을 소문자로 바꿔 비교하고 창 속성은 대소문자를 가리지 않는 맵에 있다. 라디오 버튼의 선택 상태를 읽는 infobool은 Kodi에 없으므로 Python이 `_fill_source`(탭 전환, 폴더 이동, `onInit`이 모두 거친다)에서 `source_tab`(`folders`/`albums`; `ui/common.py`의 `STANDARD_TAB_*`)을 `setProperty`한다. 시험은 `CGUIAction::GetNavigation`처럼 푸는 도우미(조건 형식 `String.IsEqual(Window.Property(NAME),VALUE)` 하나만 알고 다른 형식에는 실패한다)로 속성이 `albums`면 32, `folders`나 없으면 31임을 못 박고, 스킨의 속성 이름과 값이 Python 상수와 같음과 두 방향 말고는 두 탭에서 이동이 같음을 확인한다.
- **포커스 행의 글자색(요청).** T176이 포커스 행의 시스템 앨범 이름을 `FFCDD8E0`으로 둔 것을 없앴다: 포커스 레이아웃의 제목 라벨을 하나로 줄여 시스템 앨범도 사용자 앨범과 같은 `FFFFFFFF`다(초점 막대 위와 커서 행 모두). 일반 행의 회색(`FF9AA0A8`)은 그대로다. T176 보고의 "포커스를 받은 채 선택된 시스템 앨범의 이름이 회색으로 남는다"는 문제도 함께 없어졌다.
- **경로 막대 문구(요청).** 경로가 없을 때 막대에 문구를 보인다: `Folders/Files` 최상위 "Picture Sources"(문자열 30243, 한국어 "사진 Source"), `Albums` 탭 "User Albums"(30244, "사용자 앨범"). 폴더 안에서는 경로를 그대로 보인다(`redact`를 거침; 문구는 경로가 아니어서 거치지 않는다: `_SourcePanel.path_text`). 막대의 색과 글꼴은 경로와 같고 아이콘은 없다. 사용자의 "고정 안내 문구"가 경로 막대 문구인지 목록 아래 안내인지 문장만으로는 가려지지 않아 물었고, 문구는 경로 막대에, 전구는 Space/0 안내에만 두라는 답을 받았다.
- **안내 앞 전구(요청).** Estuary(Kodi 21.3)의 텍스처 꾸러미(`Textures.xbt`)의 이름을 훑어 보았으나 전구 모양은 없다(`icons/infodialogs/info.png`, `bell.png`, `osd/fullscreen/buttons/information.png` 같은 "i"와 종뿐이다). 내장 아이콘은 사용자의 스킨에 따라 없을 수도 있어 쓰지 않고, 사용자의 지시대로 기존 아이콘과 같은 Ionicons(MIT) 8.0.13의 `bulb-outline`(`src/svg/bulb-outline.svg`)을 내려받아 선의 색을 `#000`에서 `#fff`로 바꾼 뒤 `rsvg-convert`로 512×512 흰색 PNG(`bulb.png`)로 바꿨다(그림은 그대로). 안내 라벨 앞(40/840, 32×32, 안내 글자와 같은 `FF9AA3AE`)에 놓고 라벨은 82/1138로 옮겼다. 라이선스는 `LICENSE.txt` 항목 2와 `media/LICENSE-icons.txt`에 적었다.
- **시험이 못 잡는 것과 알아 둘 점.** ① 폴더 경로에서 `redact`를 빼도 시험이 실패하지 않는다(이 막대에는 식별 키가 오고 식별 키에는 자격 증명이 없어 현실의 입력으로는 차이가 없다; T177 전부터 그랬다). ② 방향 키의 기하 시험(`test_standard_manager_moves_go_the_way_of_the_arrow_pressed`)은 속성이 없는 기본 상태만 본다: `Albums` 탭이 켜지면 소스 목록의 ←는 탭 32(오른쪽 탭)로 가는데 이는 사용자의 결정이다. 속성에 따라 달라지는 이동은 따로 못 박았다. ③ `onInit`이 속성을 정하는 때는 창이 보인 뒤이지만 사용자의 키 입력보다 앞이다(Q9d에서 확인). ④ `addon.xml`의 `<description>` 아이콘 크레딧에 `bulb.png`/"bulb-outline"이 아직 없다(T178에서 접기 화살표와 함께 넣는다).
- **Tier 2에서 볼 것(Q9d).** `Albums` 탭에서 ←, ↑가 `Albums` 탭으로 가는지(조건부 이동과 창 속성이 실제 Kodi에서 되는지), 경로 막대 문구, 포커스 행의 시스템 앨범 이름 색, 전구의 모양과 안내 줄의 한 줄 맞춤.

### R14 addendum 후속(2026-11-21): 앨범 목록 그룹 접기·펼치기 (tasks T178)

사용자가 제목 줄 오른쪽에 버튼을 두어 목록을 접고 펼치게 할 수 있는지 물었고(가능 여부만), 가능하다는 답과 함께 정할 것을 묻자 결정을 주었다. tdd-agent가 복사본에서 구현했고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3353 passed, T177 뒤 3258에서 95개 늘었다; tdd-agent가 한 변경 실험 30여 개를 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 모양과 동작은 아직 보지 못했다(Q9e).
- **버튼이 아니라 화살표와 제목 행의 OK.** Kodi 목록의 행에는 포커스를 받는 하위 컨트롤을 둘 수 없다(행 레이아웃의 컨트롤은 그리기만 한다). 그래서 "버튼"은 제목 행 오른쪽 끝에 그린 화살표 아이콘(▾ 펼침, ▸ 접힘)이고, 제목 행에서 OK(Enter/Return, 리모컨 OK, 마우스 클릭)를 누르면 접거나 펼친다. 마우스는 화살표 자리만이 아니라 행 어디를 눌러도 같다(Kodi가 클릭 좌표를 알려 주지 않는다). OK는 `onClick(50)`으로 오고(앨범 행과 같은 경로), 제목이면 `_activate`가 접고 펼친다.
- **사용자 결정(2026-11-21).** ① 접으면 숨는 앨범의 선택은 푼다. ② 제목에서 Space와 0은 쓰지 않고 OK만 토글한다. ③ 사용자 앨범이 없으면 "User" 제목의 화살표를 숨긴다. ④ 제목에 개수를 보인다("System (5)"). ⑤ 접힘 상태는 같은 실행 동안만 기억한다. ⑥ 실행을 시작할 때 System은 접히고 User는 펼쳐진다. ⑦ "시스템 앨범은 편집할 수 없습니다." 알림은 그대로 둔다.
- **구조.** 목록의 행은 `_Row(group, album)`(제목은 `album`이 `None`)이고 `_rows(listed, folded)`가 그룹마다 제목과, 접히지 않았으면 앨범을 늘어놓는다. 접힘 상태는 `run()`이 한 번 만드는 집합(`_FOLDED_AT_START = frozenset({"system"})`의 복사본)이고 `window.show(AlbumListWindow, XML_FILE, folded=folded)`로 창마다 넘긴다. 창이 그 집합을 제자리에서 바꾸므로 목록을 다시 읽어도(`_refresh`), 앨범을 열었다가 돌아와 `run()`이 창을 새로 만들어도 접힘이 남고, `run()`이 끝나면 사라진다(설정에 저장하지 않는다). `_toggle_group`은 앨범이 없는 그룹이면 아무것도 하지 않는다. 접고 펼칠 때는 라이브러리를 다시 읽지 않고 마지막에 읽은 앨범으로 목록을 다시 짠다(`_show`).
- **제목 항목.** 속성 `header`, `foldable`(그룹에 앨범이 있을 때만), `collapsed`(접혀 있을 때만, 앨범이 없는 그룹은 접힘이 아니다). 라벨은 문자열 30245 `{name} ({count})`에 제목 이름(30240·30241)과 그룹의 전체 앨범 수를 넣은 것이다(한국어도 같은 모양). 순서와 쉼표를 번역가가 바꿀 수 있도록 `{count} items`(30239)처럼 문자열에 두었다.
- **커서.** T176이 만든 "커서를 제목에서 옮겨 내기"(`_settle`, `_nearest_album`, `window.MOVE_UP/PAGE_UP`)를 없앴다. 커서는 제목에도 선다. 창을 열 때는 보이는 첫 앨범 행(처음 상태에서는 첫 사용자 앨범), 없으면 첫 제목에서 시작한다. 접고 펼친 뒤 커서는 그 제목에 남는다(새 위치를 계산해 `selectItem`한다; 목록을 다시 짠 직후에 읽지 않는다). 목록은 앨범이 하나라도 있으면(접혀 있어도) 포커스를 받고 없으면 `New`가 받는다. T176 보고에서 걱정한 "뒤로 가기로 닫힌 창에서 `getFocusId`와 `getSelectedPosition` 호출"은 `onAction`이 `super().onAction` 뒤에 아무것도 부르지 않게 되어 없어졌다(시험이 못 박는다).
- **선택.** `Selection`은 위치를 기억한다. 접고 펼치면 위치가 바뀌므로 `_show`가 선택된 앨범을 `public_id`로 기억해 두었다가 새 위치에서 `Selection.restore`로 다시 선택한다(선택 순서 유지). 접힌 그룹의 앨범은 새 목록에 없어 선택이 풀린다. 표준 관리자는 `restore`를 쓰지 않는다. Delete는 그대로 "선택한 앨범, 없으면 커서 앨범"이고 제목에서는 아무것도 대상이 아니다.
- **스킨.** 제목도 포커스 레이아웃에서 앨범 행과 같은 초점 막대(목록에 포커스가 있을 때)나 연한 행과 왼쪽 6px 띠(없을 때)를 보인다(막대의 `header` 조건을 없앴다; 선택 색조는 제목에 보이지 않는다). 제목 글자는 포커스 행에서 흰색(`FFFFFFFF`), 일반 행에서 지금처럼 `FF8C98A8`이다. 화살표는 두 레이아웃에 각각 이미지 둘(`chevron_down.png` 펼침, `chevron_forward.png` 접힘; 1138/18, 28×28, `keep`)이고 색은 일반 행 `FF8C98A8`, 포커스 행 `FFFFFFFF`(글자와 같다)이다. 표시 조건은 `header`, `foldable`, `collapsed`의 속성이다. 글자 칸 폭을 1166에서 1110으로 줄여 글자가 화살표와 겹치지 않는다. 이 스킨은 스크롤 막대를 그리지 않으므로 화살표의 오른쪽 여백(14px)이 가릴 것은 없다.
- **아이콘과 크레딧.** 전구와 같은 방법으로 Ionicons(MIT) 8.0.13의 `chevron-down`, `chevron-forward`를 내려받아 선 색을 `#000`에서 `#fff`로 바꾸고 `rsvg-convert`로 512×512 흰색 PNG로 만들었다. `LICENSE.txt` 항목 2, `media/LICENSE-icons.txt`에 적었고, T177에서 빠졌던 `bulb.png`와 함께 `addon.xml`의 두 `<description>` 아이콘 크레딧에도 넣었다.
- **시험.** 통합 시험은 실제 창 클래스를 가짜 위에서 쓴다: 제목 라벨과 속성, OK로 접고 펼침과 커서 위치, 제목에서 Space·0·컨텍스트 메뉴·Edit이 아무 일도 하지 않음, 접을 때 선택이 풀리고 남는 선택의 새 위치와 순서, 접은 뒤 Delete의 대상, `_refresh`와 `run()`이 창을 새로 만들 때 접힘이 남음, 새 `run()`은 처음 상태에서 시작, 닫힌 창에 추가 호출이 없음. 처음 상태 때문에 시스템 앨범이 있는 행을 가정한 기존 시험 50개는 System 제목에서 OK를 눌러 펼친 뒤 시작한다(`UNFOLD_SYSTEM`). 단위 시험은 스킨의 제목 종류(펼침, 접힘, 앨범 없음)별로 막대·글자 대비·화살표 이미지와 크기, 색, 표시 조건을 본다. 처음 쓸 때 바로 통과한 시험 다섯 개는 변경 실험으로 실패함을 확인했다.
- **알아 둘 점과 한계.** ① 제목 밑줄(위에서 66px)이 70px 초점 막대 위에 그려져 포커스 제목의 막대 아래쪽에 회색 줄이 비쳐 보인다(Q9e). ② 제목에서도 OK와 마우스 클릭이 `onClick(50)`에 닿는다고 보았다(앨범 행과 같은 경로). 이때는 Kodi 소스로 확인하지 않았다(T179에서 확인했다: 아래 addendum). ③ 접힌 그룹의 앨범이 바깥 변경으로 모두 없어졌다가 나중에 생기면 숨은 채로 돌아온다(이 화면으로는 만들 수 없다). ④ 처음 상태가 System 접힘이라 시스템 앨범에 가려면 OK를 한 번 더 눌러야 한다(사용자 결정). ⑤ 접힘은 목록을 닫으면(Close, 뒤로 가기) 처음 상태로 돌아간다.

### R14 addendum 후속(2026-11-21): 키보드·리모컨 OK를 두 번 눌러야 접히고 펼쳐지는 문제 (tasks T179)

사용자가 Q9e 중에 보고했다: 제목 줄을 마우스로 클릭하면 접힘·펼침이 곧바로 바뀌는데 키보드와 리모컨으로는 두 번 입력해야 바뀐다(제목 밑줄이 초점 막대 아래로 비쳐 보이는 것은 괜찮다고 했다). Tier 2 순서대로 로그, Kodi 소스, 실패하는 시험, 수정 순으로 했다. tdd-agent가 복사본에서 고쳤고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3379 passed; tdd-agent가 한 변경 실험 8종은 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 고쳐졌는지는 아직 보지 못했다(Q9e ⑧).
- **로그.** 사용자의 측정용 프로필 kodi.log에 `error <general>: Control 50 in window 13000 has been asked to focus, but it can't`가 목록을 다시 짤 때마다 찍혀 있다. Python 예외는 없다.
- **원인(Kodi 21.3-Omega 소스, 아래 순서대로 이어진다).**
  1. `legacy/Control.cpp`의 `ControlList::reset`, `addItem`(`sendLabelBind`), `selectItem`과 `legacy/Window.cpp`의 `setFocusId`는 바로 하지 않고 `CGUIWindowManager::SendThreadMessage`로 메시지를 올린다. `CApplication::Process`의 `DispatchThreadMessages`가 메인 루프마다 순서대로 처리한다. `reset()`은 GUI_MSG_LABEL_RESET(컨테이너를 비운다), `addItem`마다 그때까지의 항목 전부를 담은 GUI_MSG_LABEL_BIND, `addItems`는 BIND 하나다.
  2. `legacy/ListItem.cpp`의 `setArt`·`setProperty`·`select` 등(생성자는 아니다)은 `GuiLock(offscreen=false)`, 곧 `CApplication::LockFrameMoveGuard`를 잡는다. `CApplication::FrameMove`는 기다리는 외부 호출이 있으면 "Open the door for external calls e.g python exactly here"(2~80 ms)라며 문을 열어 준다. 그래서 이런 호출 사이에 메인 루프 한 바퀴(메시지 처리와 `CGUIWindow::DoProcess`)가 돈다.
  3. 옛 `_show()`는 `reset()`을 먼저 부르고 행마다 `window.list_item`(`setArt`, `setProperty`)과 `addItem`을 했다. 포커스를 가진 목록이 그동안 몇 프레임 비어 있다. `CGUIBaseContainer::CanFocus()`는 항목이 없으면 false이고, `CGUIWindow::DoProcess`는 포커스 컨트롤이 포커스를 가질 수 없으면 `SET_CONTROL_FOCUS(m_defaultControl)`을 한다. `CGUIWindow::OnMessage(GUI_MSG_SETFOCUS)`는 현재 컨트롤에 LOSTFOCUS를 보낸 뒤 목표에 포커스를 주는데, 이 창의 `<defaultcontrol>`은 같은 목록 50이라 `CGUIControl::OnMessage`가 위 오류를 찍고 실패한다. 결과로 창에 포커스를 가진 컨트롤이 없고, 항목이 다시 채워져도 아무도 포커스를 주지 않는다.
  4. 다음 키 입력: `CGUIWindow::OnAction`은 포커스 컨트롤이 없으면 기본 컨트롤에 포커스를 주고(소스 주석 "no control has focus? set focus to the default control then") 그 동작은 어느 컨트롤에도 전하지 않는다. `WindowXML::OnAction`은 그래도 Python `onAction`을 부른다. 그래서 첫 키 입력은 포커스를 되돌리는 데 쓰이고 `onClick`은 오지 않는다. 마우스 클릭은 포커스를 가진 컨트롤을 거치지 않고 포인터 아래 컨트롤로 가므로 영향이 없다고 본다(`CGUIWindow::OnMouseAction`은 이번에 읽지 않았다; 증상과 맞춘 설명이다).
- **사용자가 본 모습(추정).** 창을 열 때는 `onInit`의 `setFocusId`도 스레드 메시지라 채우기 뒤에 처리되어 포커스가 있다. 그래서 첫 토글은 되고, 토글하며 목록을 다시 짜는 사이 포커스가 사라져 다음 입력이 버려진다. 그래서 "토글하려면 두 번 입력"으로 보였을 것이다. 정확한 모양은 Q9e ⑧에서 본다.
- **T178 ②의 가정을 확인했다.** `CGUIBaseContainer::OnAction`의 기본 분기가 `OnClick`을 부르고 `WindowXML::OnMessage`가 `ACTION_SELECT_ITEM`과 `ACTION_MOUSE_LEFT_CLICK` 둘 다 `onClick`으로 넘긴다. 키보드 OK는 `onClick(50)` 다음에 `onAction(ACTION_SELECT_ITEM)`이 온다.
- **시험이 못 본 이유.** 가짜 Kodi는 동기식이고 포커스를 잃지 않으며, `fakekodi.click()`은 마우스 클릭처럼 컨트롤에 포커스를 주고 `onClick`만 부른다.
- **수정.** `_show()`가 새 항목을 모두 먼저 만든 뒤 `control.reset()`과 `control.addItems(new_items)`를 이어서 부른다(둘 사이에 GUI 잠금을 잡는 호출이 없다). 목록이 빈 채로 메인 루프가 도는 일이 없다. 포커스를 되돌리는 `setFocusId`는 더하지 않았다. `ControlList::addItems`가 20.5-Nexus와 21.3-Omega 둘 다 있음을 소스로 확인했고(`addItem(item, false)`를 항목마다 부른 뒤 `sendLabelBind` 한 번) `tests/fakes/kodi_api.json`에 등록했다.
- **가짜 Kodi에 더한 것(`tests/fakes`).** ① `ControlList.addItems`. ② 프레임 모델(항상 켜짐): `ListItem`의 메서드(가짜가 가진 13개는 두 태그 모두 `GuiLock`)는 `offscreen=False`일 때 메인 루프 한 바퀴를 돌린다. 열려 있는 창마다 포커스 컨트롤이 포커스를 가질 수 없으면(`ControlList`는 항목이 없으면) 기본 컨트롤로 포커스를 옮기고, 기본 컨트롤도 못 받으면 포커스를 비운다. ③ `fakekodi.State.window_default_controls`: XML 파일 이름에서 `<defaultcontrol>` ID. 선언하지 않은 창은 Kodi의 0(아무것도 하지 않음)이라 포커스가 그대로 남는다. 지금은 앨범 목록 시험의 fixture만 실제 XML에서 읽어 선언하므로 다른 창의 시험은 이 모델의 영향을 받지 않는다. ④ `fakekodi.press_ok()`: 키보드·리모컨 OK. 포커스 컨트롤이 있으면 `onClick(그 ID)` 다음 `onAction(ACTION_SELECT_ITEM)`, 없으면 기본 컨트롤에 포커스만 주고 `onClick` 없이 `onAction`만 부른다. `click()`은 그대로다(마우스).
- **시험.** 통합 시험 3개(`tests/integration/test_ui_album_list.py`): 키보드 OK로 System이 펼쳐지고 커서가 제목에 남고 목록이 포커스를 지킨다, 연달아 두 번 누르면 펼쳤다 접는다, 사용자 앨범이 있을 때 User 제목에 커서 키로 가서 OK하면 접힌다. 커서 이동은 `selectItem`만으로 만들고 포커스를 주지 않는다(`_focus`와 `_choose`는 마우스처럼 포커스를 주어 이 문제를 가린다). 단위 시험(`tests/unit/test_fakes_xbmcgui.py`)은 새 가짜 동작을 못 박는다: `addItems`, 메서드 13개마다 빈 목록에서 포커스를 잃음, 기본 컨트롤이 버튼이거나 없을 때, 항목이 있는 목록·`offscreen` 항목·닫힌 창은 건드리지 않음, `press_ok` 세 경우. 기존 시험은 `test_reset_clears_every_part_of_the_state`에 `window_default_controls` 한 줄만 더했고 약하게 만든 단언은 없다.
- **알아 둘 점.** ① 가짜의 `getFocusId`는 포커스가 없으면 예외를 낸다. 실제 Kodi는 포커스를 잃은 뒤에도 마지막으로 포커스를 받은 컨트롤의 ID를 돌려준다(`CGUIControlGroup::GetFocusedControlID`는 `m_focusedControl`부터 돌려주고 창은 LOSTFOCUS에서 그것을 비우지 않는다. 21.3 소스). 그래서 실제에서는 Python 예외가 나지 않고 키 입력이 조용히 버려진다. 고치기 전 통합 시험은 이 가짜의 예외로 실패했다(단언 실패가 아니라). 시험의 단언도 두 번째 OK 뒤 접히지 않은 상태를 같은 증상으로 본다. ② `ControlList.getSelectedPosition`도 GUI 잠금을 잡지만(`legacy/Control.cpp`) 프레임 모델에는 넣지 않았다. ③ `reset()`과 `addItems()` 사이에 메인 스레드가 `DispatchThreadMessages` 한 바퀴를 끝내는 틈은 이론상 남는다(두 호출 사이에 GUI 잠금이 없어 아주 짧다). 보이는 증거가 없어 `setFocusId`로 막지 않았다. ④ **표준 관리자는 같은 순서다.** `standard_manager.py`의 `_fill_source`(`reset()` 뒤 `self._source.load()`로 파일·JSON-RPC 일을 하는 동안에도 목록이 비어 있다. 폴더에 OK로 들어가거나 위로 올라올 때)와 `_fill_members`(구성원 목록에서 Remove 뒤)가 같다. 실험으로 가짜에 소스 목록 51의 `<defaultcontrol>`을 선언해 보니(되돌렸다) 표준 관리자 시험 5개가 실패했다(`test_path_bar_names_the_list_where_there_is_no_path`, `test_opening_a_folder_and_going_up_replaces_the_path`, `test_back_on_the_source_panel_goes_up_then_cancels_at_the_top`, `test_back_from_a_nested_source_opened_at_the_top_returns_to_the_top`, `test_opening_a_folder_and_going_up_keep_the_folders_tab_property`). 요청 밖이라 이번에는 고치지 않았다(사용자 결정 대기). 고칠 때는 그 fixture에도 `<defaultcontrol>`을 선언한다. → 사용자가 고치라고 해서 T180(2026-11-22)에서 고쳤다.
- **Tier 2에서 볼 것(Q9e ⑧).** 제목에서 키보드 Enter와 리모컨 OK를 연달아 눌러도 한 번마다 접고 펼치는지, 토글 직후 ↑↓가 첫 입력부터 듣는지, kodi.log의 위 오류가 토글할 때마다 늘지 않는지.

### R14 addendum 후속(2026-11-22): 표준 관리자 목록을 다시 채울 때 포커스를 잃는 문제 (tasks T180)

사용자가 두 가지를 보고하고 고치라고 했다. ① 소스 목록에서 폴더에 OK로 들어가거나 올라온 직후 첫 키 입력이 버려진다(T179 addendum ④에서 같은 순서가 있다고 알린 것). ② 구성원 목록에서 Delete 키로 지운 뒤 포커스가 소스 목록으로 옮겨 갈 때가 있고 구성원 목록의 다음 항목에 남을 때가 있다(같은 항목에서도 번갈아 나온다). 원칙은 지운 뒤 구성원 목록의 다음 항목에 포커스가 남는 것이고, 지워서 구성원 목록이 비는 경우에만 소스 목록으로 옮긴다. Tier 2 순서대로 로그, Kodi 소스, 실패하는 시험, 수정 순으로 했다. tdd-agent가 복사본에서 고쳤고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3391 passed; tdd-agent의 변경 실험 6종은 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 고쳐졌는지는 아직 보지 못했다(Q9f).
- **로그.** 측정용 프로필 kodi.log에 `Control 51 in window 13001 has been asked to focus, but it can't`(13001은 표준 관리자)가 있다. 창을 열 때마다 하나씩(`Loading skin file` 3 ms 뒤) 있고, 열 때가 아닌 시점에도 03:47:49와 03:54:13에 있다. Kodi 로그는 연달아 같은 메시지를 `Skipped N duplicate messages..`로 줄여 쓰므로(error 수준 2, 1, 1줄이 보인다) 횟수는 하한이다. 구성원 목록(50)의 포커스가 소스 목록으로 넘어가는 경우는 51이 비어 있지 않아 포커스를 받으므로 오류 줄이 남지 않는다고 본다(소스 추론이며 로그로 확인되지는 않는다).
- **원인(T179 addendum의 1~4단계와 같다; 새 소스는 읽지 않았고 이 창에 대응시켰다).** 옛 `_fill_source`는 `reset()` 뒤에 `self._source.load()`(파일·JSON-RPC 일)와 행마다 `window.list_item`+`addItem`을 했고, 옛 `_fill_members`는 `reset()` 뒤에 행마다 `window.list_item`+`addItem`을 했다. 그동안 포커스를 가진 목록이 비어 메인 루프가 돈다. `CGUIWindow::DoProcess`는 포커스 컨트롤이 포커스를 가질 수 없으면(`CGUIBaseContainer::CanFocus()`는 항목이 없으면 false) `SET_CONTROL_FOCUS(m_defaultControl)`을 한다. 이 창의 `<defaultcontrol>`은 소스 목록 51이다.
  - ① 소스 목록(51)이 포커스를 가졌을 때: 기본 컨트롤도 같은 비어 있는 51이라 포커스를 받지 못해(위 오류) 창에 포커스 컨트롤이 없어지고, 다음 키 입력은 `CGUIWindow::OnAction`이 기본 컨트롤에 포커스를 주는 데만 쓰고 버린다. 폴더 목록을 읽는 `load()`가 비어 있는 동안 도는 것이 가장 길다(느린 Source일수록).
  - ② 구성원 목록(50)이 포커스를 가졌을 때: 기본 컨트롤 51은 항목이 있으므로 포커스가 51로 옮겨 간다. 프레임이 비어 있는 목록을 보았을 때만 일어나므로 간헐적이다(`reset()`이 처리된 뒤 한 번이라도 `DoProcess`가 돌면 일어난다). 지운 직후의 `selectItem`은 목록에만 영향을 주어 51에 남은 포커스를 되돌리지 못한다.
- **수정(`ui/standard_manager.py`).**
  1. `_fill_members`와 `_fill_source`가 항목을 모두 먼저 만든 뒤 `control.reset()`과 `control.addItems(new_items)`를 이어서 부른다(T179와 같다). `_fill_source`는 `self._source.load()`도 `reset()` 앞으로 옮겼다. `Selection.clear`는 그대로 맨 앞이다. 경로 막대, 탭 라디오 버튼, `source_tab` 속성은 그대로다.
  2. 작은 도우미 `_focus_source()`: 소스 목록에, 비어 있으면 첫 탭(31)에 포커스를 준다(`onInit`에 있던 두 줄을 옮겼다).
  3. `_remove()`: 지우기 전에 포커스가 구성원 목록(50)에 있었는지 기억한다. 다시 채운 뒤 그랬고 구성원이 하나도 없으면 `_focus_source()`로 포커스를 옮긴다. 목록이 남으면 포커스를 따로 주지 않는다(`selectItem(min(position, 개수-1))`은 그대로다). Delete 단추(40)로 지울 때는 단추에 포커스가 있으므로 옮기지 않는다.
- **가짜 Kodi.** 바꾼 것이 없다. 시험 fixture `_manager_window`가 실제 XML의 `<defaultcontrol>`(51)을 `window_default_controls`에 선언해 T179의 프레임 모델이 이 시험 파일에도 켜진다. 이것만으로 기존 시험 5개가 고치기 전 코드에서 실패했다(`test_path_bar_names_the_list_where_there_is_no_path`, `test_opening_a_folder_and_going_up_replaces_the_path`, `test_back_on_the_source_panel_goes_up_then_cancels_at_the_top`, `test_back_from_a_nested_source_opened_at_the_top_returns_to_the_top`, `test_opening_a_folder_and_going_up_keep_the_folders_tab_property`; 가짜의 `getFocusId` 예외, T179 알아 둘 점 ①). 모두 약하게 만들지 않고 고친 뒤 통과한다.
- **시험(`tests/integration/test_ui_standard_manager.py`, 새 함수 5개·12건).** 커서 이동은 `_move`(`selectItem`만, 포커스를 주지 않는다)로, 포커스는 `_focus`(가짜의 예외를 `None`으로 바꿔 단언 실패가 되게 한다)로 본다. 키보드 OK는 `fakekodi.press_ok()`.
  - 소스 목록: 키보드 OK로 폴더에 들어가면 목록이 포커스를 지킨다. 들어간 직후의 다음 OK가 곧바로 듣는다(옛 코드: 두 번째 OK가 버려져 경로가 그대로). `..`에서 OK와 뒤로 가기로 올라와도 포커스를 지킨다(둘 다 옛 코드: 포커스 없음).
  - 구성원 목록: Delete 키와 컨텍스트 메뉴 Remove로 가운데와 마지막 구성원을 지우면 포커스가 50에 남고 위치는 각각 1, 1(옛 코드: 51). 구성원을 모두 지우면 소스 목록(51)이 포커스를 가진다. 소스 목록도 비어 있으면(구성원의 Source가 `sources.xml`에 없다) 첫 탭(31). Delete 단추로 모두 지워도 포커스는 단추(40)에 남는다(이 시험은 고치기 전에도 통과한다. `from_panel` 조건을 지키려는 것으로, 변경 실험 (d)를 잡는다).
  - 만들지 않은 시험: 탭을 바꿔도 포커스가 탭에 남는 것(포커스가 목록에 있었던 적이 없어 옛 코드도 통과해 아무것도 지키지 않는다), 추가 뒤 다시 채우기(기존 시험이 이미 지킨다).
- **변경 실험(tdd-agent 보고, 직접 다시 돌리지는 않았다).** (a) `_fill_source`를 옛 순서로: 9개 실패. (b) `_fill_members`를 옛 순서로: 4개. (c) 비었을 때 포커스 이동 없음: 3개. (d) 구성원 목록에 포커스가 없었어도 이동: 1개(Delete 단추). (e) 소스 목록이 비어도 51로: 1개. (f) `load()`를 `reset()` 뒤로: 9개 — 가짜에는 `load()` 자체가 프레임을 돌리는 모델이 없어(DB 호출은 GUI 잠금을 잡지 않는다) 그 뒤에 항목을 만들 때 목록이 비어 있어서 잡힌다. 느린 `load()` 동안 목록이 비어 있는 것만 따로 가려내지는 못한다.
- **알아 둘 점.** ① 목록을 다시 채우는 사이(`reset()`과 `addItems()` 둘째 호출 앞)에 메인 스레드가 한 바퀴를 끝내는 틈은 이론상 남는다(T179 ③과 같다. 증거가 없어 `setFocusId`로 막지 않았다). ② Delete 단추로 지워 목록이 비는 경우에는 포커스를 소스 목록으로 옮기지 않는다(사용자 요청이 구성원 목록의 Delete 키였고, 단추는 눌렀던 자리에 남는 것이 자연스러워서 그렇게 해석했다. 단추에서도 옮기려면 `_remove`의 `from_panel` 조건을 빼면 된다). ③ 여러 개를 선택해 지울 때의 포커스 위치는 그대로다: 지우기 전 커서 위치를 지운 뒤의 개수에 맞춰 남긴다(예: a, b, c, d 중 a와 c를 선택하고 커서가 b일 때, 지운 뒤 [b, d]에서 위치 1인 d). 바꾸지 않았다. ④ `test_delete_key_on_an_empty_album_panel_does_nothing`은 비어 있는 구성원 목록에 손으로 포커스를 준다. 이제 그 상태에서 Delete는 포커스를 소스 목록으로 옮기지만 시험의 단언은 그대로 통과한다. 실제 Kodi에서는 빈 목록이 포커스를 가질 수 없어 일어나지 않는 상태다.
- **Tier 2에서 볼 것(Q9f).** 소스 목록에서 폴더에 키보드 Enter와 리모컨 OK로 들어가고 `..`·뒤로 가기로 올라올 때 첫 키 입력부터 듣는지, 구성원을 Delete 키로 지울 때 포커스가 구성원 목록에 남는지(여러 번 반복해 본다: 간헐적이었다), 모두 지우면 소스 목록으로 가는지, kodi.log의 `Control 51 in window 13001`이 창을 열 때 한 줄 말고 늘지 않는지.

### R14 addendum 후속(2026-11-23): Q9~Q11 확인 뒤 추가 수정: 컨텍스트 메뉴 문구, 포스터 선택 창의 미리보기, 앨범 목록 스크롤 막대 (tasks T181, T182, T183)

사용자가 Q9 남은 확인, Q10, Q11을 마치고 결과와 추가 수정 세 가지를 알렸다(결과는 tasks T098 2026-11-23 줄). tdd-agent가 복사본에서 하나씩 고쳤고, 각각 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3391, 3397, 3480 passed; tdd-agent의 변경 실험은 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 어떻게 보이는지는 아직 보지 못했다(Q9g, Q9h).
- **T181 컨텍스트 메뉴 문구.** 문자열 30213의 영어 msgid를 `Select/deselect`에서 `Select/Deselect`로 바꿨다(en_gb·ko_kr 둘; 한국어 "선택/해제"는 그대로). `test_strings.py::test_korean_entries_keep_the_english_msgid`가 두 PO 파일의 msgid가 어긋나면 잡는다. 안내 문구(30242)의 "select or deselect"는 메뉴 항목의 인용이 아니라 보통 문장이라 그대로 둔다.
- **T183 스크롤 막대.** 앨범 목록 skin XML에는 스크롤 막대 컨트롤이 아예 없었다. 그래서 Q9에서 막대가 보이지 않은 것이다. Kodi 21.3 소스: `GUIScrollBarControl::IsVisible`는 항목 수가 한 쪽 이하이고 `showonepage`가 false이면 숨긴다. 공장 기본값(`GUIControlFactory`)은 true이고 Estuary의 `Defaults.xml`은 false다. 그래서 `<showonepage>false</showonepage>`를 명시했다. 목록의 `<pagecontrol>`로 이어야 컨테이너가 항목 수와 위치를 막대에 보낸다. 막대 id 60은 WindowXML의 보기 컨트롤 범위(50~59) 밖이라 Python이 모른다. 존재하지만 비어 있는 텍스처 요소(`<textureslidernib></textureslidernib>`)는 skin 기본값을 덮어쓴다(`GetTexture`)는 것도 소스로 확인해, 마디 텍스처를 비워서 두었다(안 쓰면 사용자 skin의 기본값이 적용된다). 트랙 FF2E353F, 막대 FF555E6B, 포커스 FF12B2E7, 자체 `white.png`만 쓴다. 막대는 목록 배경 오른쪽 끝(x=1230)에 붙여 12px 폭으로 둔다. 키보드 포커스는 막대로 가지 않고(어떤 컨트롤의 이동도 막대를 가리키지 않는다) 마우스로 끌 수 있다. 시험은 XML 구조만 확인한다: 막대가 하나이고 목록의 `pagecontrol`이며 `showonepage`가 false이고 목록 높이를 따라 목록과 버튼 열 사이에 있는 것, 이동 경로, 텍스처.
- **T182 포스터 선택 창.** 요청은 "오른쪽 Cancel 버튼 아래에 커서가 있는 파일의 썸네일"이었다.
  - **왜 자체 창인가.** Estuary의 `DialogSelect`(`Includes_DialogSelect.xml`의 `DefaultDialogSelectLayout`)는 왼쪽 목록(id 3 단순 목록, id 6 상세 목록)과 오른쪽 버튼 열(id 9001: OK, 사용자 지정, Cancel)만 있고 미리보기를 둘 자리가 없다. 상세 보기(`useDetails`)의 id 6은 각 행 안에 110x110 썸네일을 넣을 뿐이다. 스크립트는 skin의 대화상자에 컨트롤을 더할 수 없다. 그래서 `xbmcgui.Dialog().select` 대신 애드온의 자체 `WindowXMLDialog`를 쓴다. 다른 관리 창과 같은 모양이다.
  - **배치(1080i).** 창 1200x720을 가운데에 둔다. 제목 줄(높이 63)에 "Poster". 목록 id 50은 40,80에 840x600이고 행 높이 60(열 행), 파일 이름만 보인다. 스크롤 막대 id 60은 888,80에 12x600이다. 오른쪽 열(x 930~1160)에 Cancel 단추 id 42(230x60)가 맨 위에 있고, 미리보기는 열의 아래쪽에 230x230 틀(450~680) 안의 이미지 id 21(210x210, 비율 유지)이다. 처음(T182)에는 Cancel 바로 아래(160)에 두었는데 사용자 요청(2026-11-23)으로 틀의 아래 가장자리를 목록의 아래 가장자리(y=680)에 맞췄다(Cancel의 위가 목록의 위와 같은 높이인 것의 거울 배치; T185). 목록의 커서 행 규칙은 앨범 목록과 같다(목록에 포커스가 있으면 파란 막대, 다른 곳에 있으면 연한 행과 왼쪽 파란 띠).
  - **미리보기는 skin만으로 따라간다.** 이미지의 텍스처가 `$INFO[Container(50).ListItem.Art(thumb)]`이고, 항목마다 `thumb` art에 사진 경로를 넣는다. 커서가 움직일 때 Python이 돌지 않는다. 읽을 수 없는 그림은 `DefaultPicture.png`로 대신한다(`background="true"`, `fallback`). 자동 항목의 이미지는 자동 포스터 아이콘이다. 경로는 자격 증명이 없는 경로(`items.picture_path`)이고, 후보는 `albums.poster_candidates`가 현재 Source의 것만 돌려주므로(`representative.VISIBLE`) 별도로 거르지 않는다.
  - **항목은 오프스크린으로 만든다.** `ListItem`의 `setArt`·`setProperty`는 `offscreen=False`일 때 GUI 잠금을 잡고 Kodi가 그 호출마다 프레임을 돌릴 수 있다(T179). 후보가 수천 개일 수 있어서 `xbmcgui.ListItem(label, label2, offscreen=True)`(Kodi 20.5와 21.3 둘 다 있는 매개변수)로 만들고 `addItems` 한 번, 그다음 `selectItem(current)`, 마지막에 `setFocusId`(T179·T180과 같은 이유로 창을 열 때 Kodi가 빈 목록에 포커스를 주려다 실패한다)를 부른다.
  - **시험.** 가짜 Kodi는 GUI 잠금 호출 횟수(`State.gui_lock_calls`)만 더했다. 통합 시험은 행의 이름과 `thumb`, 커서와 포커스(첫 키 입력이 `current`를 고름), 키보드·마우스·Cancel·Back, 3000개를 잠금 없이 채우는 것을 본다. XML 시험은 컨트롤 id와 종류, 미리보기가 Cancel 단추 아래이고 열 안에 있으며 목록·막대와 겹치지 않는 것, 스크롤 막대, 이동 경로, 텍스처를 본다. 표준 관리자의 포스터 시험은 새 창을 통해 같은 것을 확인한다.
  - **살아남은 변경 실험.** `setFocusId`를 `addItems` 앞에서 부르는 것은 시험이 잡지 못한다. 가짜의 `setFocusId`는 빈 목록에도 곧바로 포커스를 주지만 실제 Kodi는 메시지를 순서대로 처리해 빈 목록의 포커스를 거절한다. 가짜가 빈 목록의 포커스를 거절하게 바꾸면 포스터와 무관한 기존 시험 12개가 깨지므로 따로 하기로 했다.
  - **알아 둘 점.** ① 표준 관리자 위에 열리면 가림막이 두 겹이라 뒤가 더 어둡게 보일 수 있다. ② 미리보기로 본 큰 사진은 Kodi의 텍스처 캐시(`Textures13.db`와 `Thumbnails`)에 들어가므로 속도와 캐시 크기를 지켜본다. ③ SMB 경로의 미리보기는 자격 증명 없는 경로라 비밀번호 저장소에 서버가 없으면 뜨지 않고 기본 그림으로 떨어질 수 있다(`_show_poster`의 포스터와 같은 규칙; 미리보기로는 실기에서 보지 않았다). ④ 스마트 관리자(US5)도 같은 창을 쓸 수 있다(`ui/poster_picker.py`는 이름과 이미지 목록만 받는다). ⑤ `ui.select`는 다른 곳(앨범 목록의 유형 선택, 컨텍스트 라이브러리)이 쓰므로 남겼다.
- **T184 표준 관리자의 스크롤 막대.** 사용자가 이어서 요청했다(색은 현재 괜찮다고 했다). 두 목록의 행(680px)은 건드리지 않았다. 목록 오른쪽 끝과 패널 배경 오른쪽 끝 사이가 10px뿐이어서 막대도 10px 폭으로 배경 가장자리에 맞췄다(소스 목록 막대 id 61: 720,210, 10x580. 앨범 목록 막대 id 60: 1560,160, 10x560). 앨범 목록의 막대(12px)보다 2px 얇다. 색, `showonepage` false, 빈 마디 텍스처, 키보드가 막대로 가지 않는 것은 T183과 같다. 막대를 마우스로 누른 뒤의 이동은 왼쪽이 자기 목록, 오른쪽이 목록의 오른쪽과 같다(소스 막대 51/34, 앨범 막대 50/40; 소스 목록의 왼쪽·위쪽은 활성 탭으로 가는 조건 이동이라 막대의 왼쪽은 목록으로 단순화했다). 시험은 XML 구조(`pagecontrol`, 위치·높이, 배경 안, 다른 컨트롤과 겹치지 않음, 이동, 텍스처)를 본다. tdd-agent가 작업 중 저장소의 시험 파일 하나를 잠시 덮어썼다가 되돌린 사고가 있었다(tasks T184; 내용은 기준과 같음을 확인했다).
- **T185 포스터 미리보기의 위치.** 사용자 요청(2026-11-23)으로 미리보기를 Cancel 바로 아래에서 오른쪽 열의 아래쪽으로 옮겼다(위 T182 배치 참고).
- **T180 Tier 2 결과(2026-11-23, Q9f).** 사용자 확인: 이상 없다. kodi.log에는 `Control 51 in window 13001 has been asked to focus, but it can't`가 여러 번 있었다. 직접 확인한 결과 이 줄은 창을 연 횟수와 같고(표준 관리자 7번 열림, 7줄) 모두 `Loading skin file` 1~5 ms 뒤, 곧 창을 열 때만 찍혔다. 창을 연 뒤 작업에서는 나오지 않았고 error 수준의 `Skipped N duplicate messages..`도 없다(고치기 전 11-22 로그에는 열 때가 아닌 시점의 줄과 error 수준의 `Skipped` 줄이 있었다). 열 때의 줄은 Kodi가 창을 열면서 기본 컨트롤(51, 50)에 포커스를 주려는데 `onInit`이 채우기 전이라 목록이 비어 있어서 생기는 알려진 줄이고, `onInit`의 `setFocusId`가 채운 뒤 포커스를 준다. 줄이 거슬리면 기본 컨트롤을 열 때 항상 포커스를 받을 수 있는 컨트롤로 바꾸고 `onInit`에서 목록에 포커스를 주는 방법이 있다(열 때 한두 프레임 그 컨트롤에 포커스가 갔다 오고, 포커스를 잃었을 때 돌아갈 곳도 바뀐다. 하지 않았다).

### R14 addendum 후속(2026-11-23): "빈 앨범 자동 삭제"가 관리자 저장에 적용되지 않는 문제 (tasks T186)

사용자가 Tier 2 남은 확인(Q9a~Q9e, Q12, 앨범 목록, 앨범 열기, 빈 앨범 안내 두 가지, 진행 창, 탭과 뒤로 가기)을 모두 이상 없다고 알리면서 버그 하나를 보고했다. "빈 앨범 자동 삭제"가 켜져 있는데 표준 관리자에서 구성원을 모두 지우고 저장해도 앨범이 남는다. 결과는 tasks T098 줄에 적었다.
- **원인(코드와 사양을 읽어서 확인; 로그로 볼 문제가 아니다).** 설정(`settings.delete_empty_albums()`)을 읽는 곳은 `library/albums.py`의 삭제 뒤 훅 `_delete_empty_albums` 하나였고, 그 훅은 사진 레코드 삭제(제거·정리·자동 업데이트) 뒤에만 돈다. PRD §7.4.1과 FR-021이 정확히 그렇게 적었다("사진 레코드 삭제 뒤 결과 사진 수가 0인 사용자 앨범"). 관리자 저장 경로(`save_standard`)는 구성원만 바꾸고 설정을 보지 않았다. 사양에 없던 경우라 버그라기보다 빈틈이고, 사용자가 동작을 정했다.
- **사용자 결정.** ① 설정이 켜져 있으면 저장한 앨범의 결과 수(DB 기준)가 0일 때 삭제한다. 구성원 없이 만든 새 앨범도 포함한다(켜져 있으면 빈 앨범을 만들 수 없다). ② 저장하기 전에 삭제될 앨범을 확인 창으로 알린다(저장 뒤 알림이 아님).
- **삭제 범위(내가 정함).** 기존 훅을 그대로 쓴다. 곧 저장한 앨범, 그 앨범이 비게 만든 상위 앨범, 이미 비어 있던 앨범이다("빈 앨범"의 정의를 하나로 둔다). 다만 저장한 앨범이 비어 있지 않으면 훅을 돌리지 않으므로 관련 없는 빈 앨범을 지우지 않는다. 확인 창이 삭제될 앨범을 모두 나열한다.
- **구현(tdd-agent, 복사본에서; 게이트 4종 통과, 3525개).** `SaveResult`에 `deleted`(삭제한 앨범 튜플, 기본 빈 튜플)를 더했다. `save_standard`의 트랜잭션 안 본문을 `_save_in_transaction`으로 떼어 내고 끝에서 `_delete_if_emptied`가 설정과 저장한 앨범의 `expand_standard` 결과를 본 뒤 훅을 부른다. 확인 창을 위한 `plan_save_standard`는 `deletion.plan_deletion`과 같은 방식(저장을 그대로 하고 롤백)으로 삭제될 앨범만 돌려주고, 같은 검사 순서와 오류를 낸다(이름, 순환, 시스템 앨범 구성원, 없는 앨범). 표준 관리자의 `_save_job`(쓰기 작업 `album_edit` 안)은 먼저 계획을 만들고 삭제될 앨범이 있으면 문자열 30246으로 묻는다. "아니오"이면 `None`을 돌려주어 창이 열린 채 아무것도 바꾸지 않는다(`_save`의 기존 분기가 `None`이면 말없이 둔다). "예"이면 저장하며 삭제하고, 삭제한 앨범이 있으면 "저장했다" 알림 없이 라이브러리 버전만 올리고 `saved`로 닫는다(앨범 목록이 새로 고침된다. T200 뒤에는 삭제한 앨범 수 알림 하나가 뜬다). 오류(중복 이름, 순환, 없는 앨범)는 계획 단계에서 나오므로 확인 창 없이 이전과 같은 알림이 뜬다. 문자열 30246은 en_gb·ko_kr에 더했다.
- **시험과 변경 실험.** 서비스 시험은 `test_standard_albums.py`(새 앨범, 구성원을 모두 뺀 앨범, 상위 앨범 연쇄, 이미 비어 있던 앨범 포함, 비어 있지 않은 저장은 다른 빈 앨범을 지우지 않음, 현재 Source 밖의 사진만 있는 앨범, 설정이 꺼진 경우, 중복 이름은 삭제 전에 거부, 계획이 DB를 바꾸지 않음과 저장 결과와 같음, 계획의 오류 다섯 가지), 관리자 시험은 `test_ui_standard_manager.py`(예, 아니오, 연쇄 문구, 새 앨범, 구성원이 남은 경우, 설정이 꺼진 경우, 중복 이름)에 있다. tdd-agent는 변경 실험 17종 가운데 16종을 시험이 잡았다고 보고했다(직접 다시 돌리지는 않았다). 살아남은 하나는 `_delete_if_emptied`의 설정 확인을 지우는 것인데, `_delete_empty_albums`가 설정을 다시 확인하므로 결과가 같다(동등). 그 확인은 설정이 꺼진 기본 상태에서 저장마다 `sources.xml`을 읽고 앨범을 펼치는 일을 피하려고 남겼다. 앨범 목록은 관리자가 `saved`를 돌려주면 새로 고치는 기존 코드뿐이라 시험을 더하지 않았다.
- **알아 둘 점.** ① 저장할 때마다(설정이 꺼져 있어도) 저장을 한 번 더 해 보고 롤백하는 계획 단계가 돈다. 구성원은 폴더·앨범·사진 단위라 작다고 보았지만 재지는 않았다. ② 확인 창이 떠 있는 동안 쓰기 작업이 쓰기 차례를 잡고 있다(다른 쓰기 작업은 기다린다; 정리의 확인과 같은 방식이다). ③ 삭제될 앨범에 이미 비어 있던 앨범이 들어갈 수 있다(PRD §7.4.1의 정의). ④ 스마트 앨범은 US5 관리자가 생길 때 같은 방식으로 적용한다(tasks T119).
- **실기 확인(2026-11-24, 사용자).** quickstart Q9j: 이상 없이 작동한다.

### R14 addendum 후속(2026-11-24): Q9j 확인 뒤 추가 수정: 확인 창 문안, 구성원 없는 앨범의 저장 거부 (tasks T187, T188)

사용자가 Q9j를 이상 없다고 알리고 수정 두 가지를 요청했다(결과는 tasks T098·T186 줄). tdd-agent가 복사본에서 두 가지를 이어서 고쳤고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3537 passed; 변경 실험 16종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 어떻게 보이는지는 아직 보지 못했다(Q9k).
- **T187 확인 창 문안.** 문자열 30246을 세 줄로 바꿨다: `"빈 앨범 자동 삭제"가 켜져 있어서 사진이 없는 다음 {count}개 앨범이 삭제됩니다.[CR]{albums}[CR]진행할까요?`. 줄바꿈은 Kodi의 `[CR]` 표기를 PO 문자열 안에 넣었다(30118, 30216, 30217, 30405가 이미 그렇게 한다. 문자열 시험이 그대로 받아들여서 시험을 느슨하게 하지 않았다). 영어는 `With "Delete empty albums automatically" on, these albums with no pictures will be deleted ({count}):[CR]{albums}[CR]Proceed?`다. "the following N albums"로 하면 1개일 때 "1 albums"가 되어서 개수를 괄호에 넣었다. `_save_job`이 `count=len(삭제될 앨범)`을 넘긴다. 가짜 `xbmcaddon`은 영어만 읽으므로 한국어 문안은 `test_strings.py`의 형식 시험(개수, 이름, 줄 순서)으로 본다.
- **T188 구성원 없는 저장 거부.** `StandardManagerWindow._save`가 이름 검증 뒤, 쓰기 작업 앞에서 `self._edit.members`가 비어 있으면 `ui.ok(30247)`("앨범이 비어 있습니다.", 영어 "The album is empty.")를 띄우고 돌아온다. 쓰기 작업을 큐에 넣지 않고 라이브러리 버전도 올리지 않으며 창은 열린 채 편집이 이어진다. "빈 앨범 자동 삭제" 설정이 켜져 있든 꺼져 있든 같다. 새 앨범과 편집 모두 같다. `ui.notify`(토스트)가 아니라 `ui.ok`(OK 단추만 있는 모달)인 것은 사용자 요청이다. `library/albums.py`의 `save_standard`는 그대로 빈 앨범을 허용한다. 사진 삭제로 비게 된 앨범이 있고 서비스 시험과 계약 시험이 빈 앨범을 쓰기 때문이다. 그래서 관리자로는 빈 앨범을 만들 수 없고 라이브러리 쪽 경로로는 있을 수 있다.
- **T186 확인 창과의 관계.** 구성원 없는 저장이 확인 창 앞에서 막히므로, 확인 창은 구성원은 있는데 결과 수가 0인 앨범에만 뜬다. 시험은 `_with_stray`(Trip = a.jpg와 현재 Source가 아닌 `/m/Q`의 q.jpg)와 비어 있는 서비스 앨범을 구성원으로 가진 새 앨범으로 이 경우를 만든다.
- **고치거나 지운 기존 시험.** 지운 것은 `test_removing_every_member_saves_an_empty_album` 하나다(그 동작이 이제 금지라서; 새 거부 시험이 대신한다). 구성원을 하나 주어 원래 보려던 것을 계속 보게 한 시험이 일곱 개다(이름 입력, 이름 바꾸기, 가장 긴 이름, 이름 오류 네 가지, 편집 중 삭제, 쓰기 작업 대기, 대기 창 취소). 대기 창 취소 시험은 고치기 전에도 통과했지만 대기 단계에 닿지 않고 있었다. 이제 "대기" 창이 떴는지도 확인한다. T186 관리자 시험 여섯 개는 위 데이터로 옮기고 새 문안에 맞췄다. 앨범 목록 시험은 `edit_album`을 가짜로 바꿔 쓰므로 영향이 없다.
- **알아 둘 점.** ① 스마트 앨범 관리자(US5)에는 아직 같은 규칙이 없다. 만들 때 정한다(tasks T188). ② 구성원이 있지만 사진이 하나도 보이지 않는 앨범(예: 사진이 모두 현재 Source 밖)은 이 거부에 걸리지 않는다(저장은 되고 설정이 켜져 있으면 T186의 확인 창이 뜬다).
- **실기 확인(2026-11-24, 사용자).** quickstart Q9k: ①~④ 이상 없다. ⑤(구성원은 있는데 결과 수가 0인 앨범의 저장)는 그런 앨범이 없어 시험하지 못했고 사용자가 통과로 처리했다(그 경우는 자동 시험이 본다). ⑥(이름을 지우고 OK)은 가상 키보드가 이름이 비면 기본 이름 "새 앨범"을 넣어서 거부 경로에 닿지 않으므로 고칠 것이 없다.

### R14 addendum 후속(2026-11-24): Q9k 확인 뒤 추가 수정: 앨범 삭제에도 "빈 앨범 자동 삭제" 적용, 기본값 켜짐 (tasks T189, T190)

사용자가 Q9k를 마치고(결과는 tasks T098·T188 줄) 요청을 두 가지 했다. tdd-agent가 복사본에서 이어서 고쳤고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3553 passed; 변경 실험 14종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 어떻게 보이는지는 아직 보지 못했다(Q9l).
- **T189 배경.** T188 뒤로 표준 관리자로는 빈 앨범을 만들 수 없어서, 이 설정이 일하는 곳은 사진 레코드 삭제와 앨범 삭제뿐이다. 앨범 삭제 경로(`library/albums.py delete_albums`)는 설정을 보지 않았다. PRD §7.4.1이 사진 레코드 삭제만 적었기 때문이다. 사양의 빈틈이다.
- **T189 구현.** `delete_albums`는 고른 사용자 앨범을 지운 뒤(시스템 앨범과 모르는 ID는 지금처럼 무시) 같은 트랜잭션 안에서 기존 `_delete_empty_albums(conn, {})`를 불러 설정이 켜져 있으면 결과 수가 0이 된 앨범을 지운다. "빈 앨범"의 정의는 하나다(사진 삭제, 관리자 저장, 앨범 삭제가 같은 함수를 쓴다). 지울 앨범이 하나도 없으면(시스템 앨범과 모르는 ID뿐) 연쇄도 돌리지 않는다. 사진 삭제의 훅이 레코드를 하나도 못 지웠을 때 돌지 않는 것과 같다. 반환값은 그대로 `list[Album]`이지만 이제 "구성원·조건이 줄고 아직 있는" 앨범만 돌려준다. 확인 창을 위해 `plan_album_deletion`이 `AlbumDeletionPlan(shrinking, also_deleted)`를 돌려준다. 삭제를 해 보고 롤백하는 방식이다(`plan_save_standard`와 같은 `_DryRun`을 같이 쓴다). 사진 삭제 때와 마찬가지로 이미 비어 있던 앨범도 `also_deleted`에 들어간다(PRD §7.4.1의 정의).
- **T189 확인 창.** 새 문자열은 없다. "함께 삭제될 앨범" 줄(30121)이 고른 앨범(선택 순서)에 이어 연쇄로 지워질 앨범(대소문자 무시 이름 순)을 나열하고, "구성원이 줄어드는 앨범" 줄(30120)에는 남는 앨범만 나열한다(지워질 앨범이 두 줄에 나오지 않는다). 설정이 꺼져 있으면 이전과 똑같다. `_delete`가 돌려주는 개수는 고른 앨범 수 그대로인데, 앨범 목록은 0인지만 보고(0이 아니면 라이브러리 버전을 올리고 목록을 새로 읽는다) 그 숫자를 보여 주는 메시지가 없다. 연쇄로 지운 앨범은 세지 않는다.
- **T190 기본값.** `resources/settings.xml`의 `delete_empty_albums` 기본값을 `true`로 바꿨다. 가짜 Kodi가 `settings.xml`의 기본값으로 설정을 채우므로 기본값만 바꾸면 시험 153개가 깨졌다(시험이 서비스로 빈 앨범을 마음대로 만든다; `test_standard_albums` 75, `test_ui_album_list` 56, `test_ui_standard_manager` 17, `test_remove` 2, `test_clean`·`test_context_library`·`test_external_lookup_v1` 각 1). 그래서 `tests/conftest.py`의 자동 픽스처 `_fresh_kodi`가 가짜 Kodi를 초기화한 직후 이 설정을 끈다(시험이 필요하면 직접 켠다). 처음 지시한 `kodi` 픽스처는 자동이 아니라서 시험 55개가 계속 깨졌고, 자동 픽스처로 옮겼다. 실제 기본값은 `test_settings_xml.py`의 PRD 표 시험과 `test_kodi_adapters.py`의 시험(초기화 직후의 가짜에서 애드온이 `True`를 읽는다)이 지킨다.
- **알아 둘 점.** ① 이미 설정을 저장한 프로필은 저장된 값을 쓰므로 기본값이 바뀌어도 그대로다(측정 프로필은 설정 > Album에서 직접 바꾼다). ② 기본값이 켜짐이므로 사진 제거·정리·자동 업데이트의 확인 창(FR-019)도 처음부터 "함께 삭제될 앨범"을 보여 준다. ③ 연쇄 삭제는 하나의 트랜잭션이라 연쇄 도중 오류(예: `sources.xml`이 깨짐)가 나면 앨범 삭제도 되돌려진다(시험으로 확인). ④ 스마트 앨범은 US5에서 같은 방식으로 더한다(tasks T119). ⑤ 확인 창이 고른 앨범과 연쇄로 지울 앨범을 한 줄에 이어 보이므로 구분이 안 된다. 구분이 필요하면 줄을 나눈다.
- **실기 확인(2026-11-24, 사용자).** quickstart Q9l: 이상 없다. 이 확인 뒤 Codex 검토(2026-11-24)에서 연쇄 삭제 때 "구성원이 줄어드는 앨범" 줄에서 빠지는 앨범이 나왔다(아래 "Codex 검토 뒤 수정" addendum, T197).

### R14 addendum 후속(2026-11-24): Q3 확인 뒤 수정: 삭제 확인 창의 문구·단추 순서, 제외 경로 창 (tasks T191, T192)

사용자가 Q3를 통과로 알리고(결과는 tasks T065 줄) 수정을 네 가지 요청했다. tdd-agent가 복사본에서 이어서 고쳤고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3637 passed; 변경 실험 T191 16종, T192 38종을 모두 시험이 잡았다고 보고했다. 직접 다시 돌리지는 않았다). 실제 Kodi에서 어떻게 보이는지는 아직 보지 못했다(Q3a).
- **T191 단추 순서의 원인(Kodi 소스와 설치된 Estuary 확인).** Estuary의 `DialogConfirm.xml`은 단추를 가로 grouplist에 컨트롤 11(예), 10(아니오), 12(사용자 지정) 순서로 넣는다. 스크립트는 이 순서를 바꿀 수 없고 칸에 붙이는 이름만 정한다. 그래서 "삭제"는 예 칸, "삭제하고 스캔 제외"는 아니오 칸, "취소"는 사용자 지정 칸에 붙여 화면에서 [삭제][삭제하고 스캔 제외][취소]로 보이게 했다. 반환값은 `Dialog.yesnocustom` 문서대로 -1(뒤로 가기·Esc), 0(아니오 칸), 1(예 칸), 2(사용자 지정 칸)이고, `library/remove.py`가 0을 "삭제하고 제외", 1을 "삭제", 2와 -1을 "취소"로 읽는다(상수 이름 `_ANSWER_*`).
- **처음 포커스.** 안전한 "취소"가 사용자 지정 칸이므로 처음 포커스를 거기에 둬야 한다. `Dialog::yesnocustom`(21.3)은 `defaultbutton`을 검사 없이 `CGUIDialogYesNo::ShowAndGetInput`에 넘기고, `OnInitWindow`가 `SET_CONTROL_FOCUS(m_defaultButtonId, 0)`으로 쓴다(20.5도 같은 구조). `defaultbutton`은 컨트롤 ID이고 `CONTROL_NO_BUTTON`=10, `CONTROL_YES_BUTTON`=11, `CONTROL_CUSTOM_BUTTON`=12(`xbmc/dialogs/GUIDialogBoxBase.h`, `CONTROL_CHOICES_START`=10에서 0, 1, 2칸). Python은 `DLG_YESNO_NO_BTN`과 `DLG_YESNO_YES_BTN`만 내보내므로 사용자 지정 단추는 숫자 12로 넘긴다. `ui.yes_no_custom`에 `focus`(기본 `ui.NO`)를 더해 호출한 쪽이 `ui.NO`·`ui.YES`·`ui.CUSTOM`으로 고르게 했고 remove.py만 `CUSTOM`을 쓴다.
- **한국어 문구를 "삭제"로 통일(사용자 결정).** ko_kr msgstr만 바꿨다(영어와 msgid는 그대로): #30109 "PictureLib에서 삭제", #30117 "PictureLib에서 삭제할 사진이 없습니다: {name}", #30118 "PictureLib에서 삭제할까요? 원본 파일은 삭제되지 않습니다.[CR]{summary}", #30122 "삭제", #30123 "삭제하고 스캔 제외", #30124 "PictureLib에서 {count}레코드를 삭제했습니다.". 가짜 `xbmcaddon`은 영어만 읽으므로 `test_strings.py`가 한국어 글자를 정확히 확인한다. 앨범 구성원의 "빼기", 요약의 "삭제 대상", PRD 산문의 "제거"는 그대로다.
- **T192 자체 창.** Kodi 기본 `multiselect`는 Enter로만 토글하고 스크립트가 키나 안내를 더할 수 없어서(T182와 같은 이유) `ui/exclusions.py`의 `ExclusionsWindow`(`script-picturelib-exclusions.xml`)로 바꿨다. 항목은 오프스크린으로 만들어 `addItems` 한 번, `setFocusId`는 마지막(T179, T180, T182). Enter와 마우스 클릭은 `onClick`으로 와서 토글하고 Space·0은 목록에 포커스가 있을 때 `onAction`(`common.is_toggle`)이 토글한다(단추에 포커스가 있을 때는 토글하지 않는다). 선택은 `common.Selection`이 기억하고 OK가 선택한 위치를 돌려주며 `_release`가 이전과 같이 `exclusion_edit` 작업 하나로 해제한다. OK(선택 없음), Cancel, 뒤로 가기는 아무것도 해제하지 않는다. 빈 목록은 안내(#30126)만 띄운다.
- **T192 배치.** 창 1400x780(260,150), 제목 줄에 #30125, 목록 1040x600(행 60, 한 줄, 긴 경로는 일반 행에서 잘리고 커서 행에서 흐른다), 목록의 `pagecontrol` 스크롤 막대(`showonepage` false), 오른쪽 열에 OK(#30001)와 그 아래 Cancel(#30002), 목록 아래 판 안에 구분선과 흰 전구(`bulb.png`, 안내 글자색으로 칠함)와 안내(font12). 선택한 행의 색은 앨범 목록과 같다. 컨트롤 ID는 `ui/common.py`의 `EXCLUSIONS_OK`=41, `EXCLUSIONS_CANCEL`=42, `EXCLUSIONS_LIST`=50, `EXCLUSIONS_SCROLLBAR`=60이다.
- **안내 문구.** 새 문자열 #30137(301xx 라이브러리 범위의 다음 번호): 영어 "Press Enter, Space or 0 to select or deselect paths.", 한국어 "Enter, Space 또는 0 키를 눌러 경로를 선택하거나 선택을 해제합니다." 사용자가 적은 문구의 "앨범"을 "경로"로 바꿨다. 앨범 목록의 안내 #30242("Space 또는 0 키를 눌러 앨범을…")는 그대로다(그 목록에서 Enter는 앨범을 연다).
- **지운 것.** `ui.multi_select`는 제외 경로 목록만 썼으므로 지웠고 그 시험도 지웠다. 가짜 `Dialog.multiselect`는 Kodi API를 그대로 본뜬 것이라 남겼다.
- **고치거나 다시 겨냥한 기존 시험.** `test_remove.py`와 `test_context_library.py`는 스크립트한 답의 뜻이 바뀌어(아니오 칸 = 삭제하고 제외, 사용자 지정 칸 = 취소) 상수와 각 시험을 고쳤다. `test_exclusions_ui.py`는 새 창에 맞게 다시 썼다. `test_resources_xml.py`의 `WINDOW_XML`과 `test_licenses.py`의 `_SHIPPED_TEXTS`에 새 창을 더했다.
- **알아 둘 점.** ① Estuary가 아닌 스킨은 단추를 다른 순서로 늘어놓을 수 있다(칸 이름이 아니라 라벨이 단추에 붙으므로 뜻은 맞지만 순서가 달라진다). ② 마우스 클릭도 행을 토글한다(Enter와 같은 `onClick`). ③ 새 창에는 앨범 목록의 컨텍스트 메뉴 "Select/Deselect"를 두지 않았다(요청에 없었다).
- **실기 확인(2026-11-24, 사용자).** quickstart Q3a: 이상 없다.

### R14 addendum 후속(2026-11-24): Codex 검토 뒤 수정: 연쇄 삭제 목록, 저장 순서, Pictures 창 위의 앨범 목록, 삭제 저장의 알림 (tasks T197~T200)

사용자가 지금까지의 작업에 대한 Codex 검토를 가져와 받아들일 부분을 가려 달라고 했다. 항목마다 코드를 읽고, 가능한 것은 복사본에서 시험으로 재현했다(`scratchpad/review/`). #1과 #2는 시험으로 재현됐고 #4는 코드로 확인됐고 #3은 코드에서는 가능했으나 실제 Kodi에서 확인이 필요해 사용자가 재현했다. 사용자가 #3의 재현이 확인되면 #1~#4와 문서 수정을 함께 하기로 정했고(2026-11-24), tdd-agent 셋이 각자 복사본에서 고친 뒤 diff를 검토해 반영했다. 이어 #4의 알림 문구를 사용자가 바꿔 한 번 더 같은 방식으로 반영했다. 게이트 4종을 통과했다(3770 passed).
- **#3 재현과 원인(T199; Tier 2 절차: 로그 → Kodi 소스 → 실패하는 시험 → 수정).** 사진 창을 연 채 `open_plugin.py plugin://script.picturelib/`로 설정 화면을 열고 앨범 관리 화면에서 앨범을 OK로 연 뒤 Back을 누르면 앨범 목록이 아니라 사진 창의 Source 목록으로 간다(사용자 확인). `kodi.log`:
  - 18:38:57 앨범 창이 닫히고 `CGUIMediaWindow::GetDirectory (plugin://script.picturelib/v1/albums?id=<uuid>)`가 같은 창에서 돈다. Pictures 창의 `Window Init`가 새로 찍히지 않는다.
  - 18:39:00.859 `HandleKey: backspace ... window 10002, action is Back` → `CGUIMediaWindow::GetDirectory ()`, `ParentPath = []`. 창을 닫는 `PreviousWindow`가 아니라 상위 폴더(Source 목록)로 간 것이다.
  - 18:39:34.929 두 번째 Back에서야 `CGUIWindowManager::PreviousWindow` → `Window Deinit (MyPics.xml)` → `Window Init (Home.xml)`, 같은 순간 스크립트(`CPythonInvoker(3)`)가 끝났다.
  - Kodi 21.3-Omega 소스: `GUIBuiltins.cpp:88-97`은 활성 창이 같아도 `IsSameStartFolder`(`PathHasParent(현재 경로, 시작 폴더)`, `GUIMediaWindow.cpp:2126`)가 거짓이면 `ActivateWindow`를 그대로 실행한다. `GUIMediaWindow.cpp:514-566`(`GUI_MSG_WINDOW_INIT`)은 새 경로를 `m_vecItems`에 넣지만 시작 폴더는 `GetParam1() != GetParam2()`, 곧 창이 바뀔 때만 앨범 경로로 정하고(`:563`) 같은 창이면 주석대로 "we are simply adding to the window history"라 루트 그대로 둔다. 그래서 Back은 상위 폴더로 간다.
  - 스크립트 쪽: `_browse`가 Pictures·slideshow·fullscreenvideo 창이 비활성이 될 때까지 기다렸는데 Pictures가 계속 활성이라 끝나지 않았다. Home으로 간 뒤에는 `current_window_id() == below`(Pictures)가 거짓이라 목록을 열지 않고 끝났다.
- **#3 수정과 대안.** 목록 아래 창이 Pictures일 때만 앨범이 열려 있는 동안을 `Container.FolderPath`(Kodi 안에서 `CURL(CurrentDirectory().GetPath()).GetWithoutUserDetails()`, `GUIControlsGUIInfo.cpp:64-77`)가 열었던 URL과 같은 동안(끝의 `/` 무시)으로 본다. 다른 창 위에서는 창 활성만 보는 이전 논리 그대로이고 정보 라벨을 읽지 않는다(Q9에서 확인된 경로를 건드리지 않으려고 둘로 나눴다). 모든 경우를 `Container.FolderPath`로 통일하는 안은 열기 직후 라벨이 갱신되는 시점에 대한 실기 근거가 없어 쓰지 않았다. 열기 시간 제한(8초)이 지나도 URL이 안 보이면 이전처럼 목록을 다시 열고, 그때 기대한 URL과 실제 폴더 경로를 디버그 로그 한 줄로 남긴다(실제 Kodi가 다른 모양의 문자열을 주는 경우를 로그로 알아내려는 것이다).
- **#1 원인과 수정(T197).** 앨범 삭제는 삭제 전에 첫 단계 상위 앨범만 모았고 사진 삭제는 사진 구성원이 빠진 앨범만 모아서, 연쇄로 지워진 앨범을 구성원으로 갖던 남는 앨범이 빠졌다(두 경로 모두 복사본의 시험으로 재현). 연쇄를 추적하는 대신 삭제 전후 앨범별 구성원·조건 수를 비교한다(연쇄 깊이와 무관). `PostDeleteHook`과 연쇄 함수의 서명은 그대로다.
- **#2 원인과 수정(T198).** `replace_members`가 "남는" 구성원의 옛 자리를 유지해서 빼고 다시 넣은 구성원이 화면 순서와 달리 옛 자리에 남았다. 구성원 순서는 슬라이드쇼와 중첩 앨범 펼침 순서를 정하므로(PRD §7.7, §7.12) 눈에 보이는 결함이다. 편집 순서대로 걷되 이미 순서에 맞는 구성원은 그대로 두고 어긋난 구성원만 끝으로 옮긴다. 번호를 다시 매기지 않는 규칙과 기존 시험(`[1, 3, 4]`)이 그대로 유지된다. 전부 지우고 1..n으로 다시 넣는 더 짧은 안은 이 규칙과 어긋나고 큰 앨범의 모든 행을 써서 쓰지 않았다.
- **#4 결정과 수정(T200).** 삭제를 알린 확인 창은 뺀 구성원 건수를 말하지 않는다. 처음에는 삭제가 있어도 뺀 건수가 1 이상이면 기존 저장 알림("저장했습니다 ... 뺀 항목 N")을 띄우는 안을 구현했으나, 앨범이 방금 지워졌는데 "저장했습니다"로 시작해 어색하다는 점을 보고 사용자가 안을 바꿨다: 앨범이 삭제된 저장은 새 알림 `연쇄 삭제된 빈 앨범: {count}개`(문자열 30248, 삭제한 앨범 수) 하나만 띄운다. 이 안에서는 삭제가 있는 저장의 뺀 구성원 건수는 알리지 않고(드문 경우), 확인 창이 이미 알린 정보를 세어 주는 알림이 하나 생긴다. 사용자가 이를 알고 정했다(2026-11-24). T186의 "삭제하고 닫을 때 알림 없음" 결정이 이로써 바뀐다.
- **같이 고친 문서.** PRD §7.11.1의 Edit 규칙(커서 앨범만, T176), `ACTION_REMOTE_0` → `REMOTE_0`(contracts, tasks), research의 "실기 확인은 아직 없다" 네 곳(Q9j, Q9k, Q9l, Q3a)과 tasks의 "남았다" 여섯 곳, T098 완료 문구(확인된 것, 사용자 판단으로 통과 처리한 것, 절차상 해당 없는 것, 실기 결과가 아직 없는 것으로 나눔).
- **알아 둘 점.** ① 실제 `Container.FolderPath`가 넘긴 URL과 다르면 목록이 8초 뒤에 앨범 위에 다시 열리고 로그 한 줄이 이를 알려 주도록 해 두었으나, Q9m에서 그런 일이 없었다(위 실기 확인). 다른 Kodi 버전이나 스킨에서의 값은 보장하지 않는다(개발 PC Kodi 21.3만 확인). ② `Container.FolderPath`의 갱신 시점은 소스로(`GUI_MSG_WINDOW_INIT`이 `m_vecItems->SetPath`를 곧바로 한다) 보았고, Q9m에서 열기 8초 제한이 걸리지 않아 실제로도 늦지 않음을 확인했다. ③ 사진 삭제 경로에서 연쇄로 조건을 잃는 스마트 앨범도 이제 나열된다.
- **실기 확인(2026-11-24, 사용자, Q9n; #1과 #2).** ① A ⊂ B ⊂ D에서 A를 지울 때 확인 창의 "구성원이 줄어드는 앨범" 줄에 D가 나오고 "예"이면 A, B만 지워진다. ② 빼고 다시 넣은 구성원이 저장 때 화면에 보인 순서대로 저장된다. 모두 기대와 같았다.
- **실기 확인(2026-11-24, 사용자, 개발 PC Kodi 21.3·Estuary).** quickstart Q9m: ①~⑥ 모두 기대대로 작동했고 8초 뒤 목록이 갑자기 뜨는 일이 없었다. `kodi.log`로 확인했다: 사진 창(10002)의 Back 6번이 모두 `CGUIMediaWindow::GetDirectory ()`, `ParentPath = []`(상위 폴더로 이동, 이 버그의 원인과 같은 줄)를 찍은 뒤 0.03~0.23초 안에 앨범 목록 창이 다시 열렸다. 앞서 사진 한 장을 슬라이드쇼 창(12007)에서 본 두 경우도 슬라이드쇼의 Back 한 번, 사진 창의 Back 한 번 뒤에 열렸다. 열기 시간 제한의 디버그 줄 `album list: Pictures did not show`는 0줄이다. 목록이 다시 열린 시각이 Back 직후이고 열기 8초 제한이 한 번도 걸리지 않았으므로 `Container.FolderPath`가 넘긴 URL과 (끝의 `/`를 빼면) 같았다는 뜻이다. 애드온의 오류·경고 줄은 없었고 `error` 수준 줄은 `open_plugin.py`로 플러그인 루트를 열 때 나는 설계된 한 줄(`GetDirectory(plugin://script.picturelib/) failed`)뿐이다.

### R20 addendum (2026-11-18): 앨범 목록 Tier 2 첫 확인에서 나온 수정과 근거 (tasks T170)

앨범 목록을 장치에서 처음 확인했다(Q9 일부, 결과는 tasks T098). 수정 네 가지의 근거를 Kodi 21.3-Omega 소스와 Estuary로 확인했다.
- **앨범 제목이 모두 "Pictures / PictureLib"인 이유.** `CPluginDirectory::GetDirectory`(`xbmc/filesystem/PluginDirectory.cpp`)가 목록의 라벨을 `addon->Name()`으로 정하고, Estuary 상단 막대(`Includes.xml`의 breadcrumbs)는 창 이름("Pictures") 뒤에 `$INFO[Container.FolderName, / ]`를 그린다. 그래서 플러그인 경로가 달라도 같다.
  `xbmcplugin.setPluginCategory(handle, category)`(`ModuleXbmcplugin.cpp`)는 목록 속성 `plugincategory`를 정하고, `GetDirectory`는 `items.Assign(*m_listItems, true)`로 이 속성을 복사한다. Estuary는 `Container.PluginCategory`가 비어 있지 않으면 `$INFO[Container.PluginCategory, / ]`를 이어 그린다. 그래서 `Pictures / PictureLib / <앨범 이름>`이 된다.
  "PictureLib" 부분은 애드온 이름이라 플러그인이 바꿀 수 없다. 다른 스킨이 `Container.PluginCategory`를 그리는지는 확인하지 않았다(Estuary만 확인).
- **행과 버튼 높이.** Estuary의 목록 행은 `list_item_height` 75(`Includes.xml`의 상수, `View_50_List.xml`), 설정 버튼은 `DefaultSettingButton`의 높이 70(`Includes_Buttons.xml`)이다. 사용자가 "설정 화면 정도 또는 All pictures 화면의 파일 이름 행 정도"를 원했으므로 행 75(강조 막대 70), 버튼 70으로 했다. 이전 값은 행 120, 버튼 80이었다.
- **개수 단위.** "items"/"개"로 정했다. 시스템 앨범에 비디오 클립이 들어 있어서(All media, All videos) "pictures"는 맞지 않는다. 사용자가 든 예시(Pictures/개 사진, Items/개) 중 뒤쪽이다. 단수 처리는 하지 않는다(기존 `{count} files`와 같은 규칙).
- **미리보기가 회색이고 정보가 없던 이유는 테스트 사진 때문이다.** 성능 측정용 합성 사진(R19)은 파일마다 몇백 바이트(8x8 JPEG, 1x1 PNG)라 Kodi가 그림을 그릴 수 없다. 앨범 정보와 상관없는 문제여서 두 파일만 실제 그림과 EXIF가 있는 합성 사진으로 바꿨다(tasks T170 ④). 성능 측정 결과에는 영향이 없다(두 파일 외에는 그대로이고
  측정은 1단계 게이트에서 끝났다. 이 프로필로 다시 측정한다면 이 두 파일의 크기가 다르다는 점을 감안한다).
- **아이콘 이름.** 사용자가 `album.png`를 `album_dark.png`로 바꿨다(흰색 `album_white.png`와 짝). 위 R14 addendum의 `album.png`는 지금 `album_dark.png`다.
  **사용자 결정(2026-11-19): 검은 `album_dark.png`는 지금 쓰는 곳이 없지만 지우지 않고 유지한다.** `resources/skins/Default/media/`의 파일 4개(`album_dark.png`, `album_white.png`, `white.png`, `LICENSE-icons.txt`)를 테스트(`test_resources_xml.py`)와 `NOTICE.txt`가 지킨다.
  **사용자 확인(2026-11-19): 표준 앨범 관리자 창의 높이는 지금 크기가 적당하다.** 바꾸지 않는다.

**후속(2026-11-18): 미리보기가 회색이고 "정보 없음"인 이유 (Tier 2, 21.3-Omega 소스와 프로필 DB로 확인).**
- **회색 썸네일의 원인은 Kodi 썸네일 캐시의 24시간 규칙이다.** 합성 사진을 실제 그림으로 바꿨지만 `Textures13.db`에는 옛 파일(1x1 PNG 67바이트, 8x8 JPEG 141바이트)의 썸네일(캐시 이미지 크기 1x1, 8x8, 202바이트 파일)과 해시(`d<수정시각>s<크기>`)가 남아 있었다.
  `CTextureDatabase::GetCachedTexture`는 마지막 해시 검사(`lasthashcheck`) 뒤 24시간이 지나야 해시를 돌려주고(`lastCheck + 1일 < 지금`), 해시가 비어 있으면 `CTextureCache::BackgroundCacheImage`가 "이미 캐시되어 더 확인할 필요 없음"으로 곧바로 돌아간다. 두 파일의 마지막 검사가 교체 전 24시간 안이라서(PNG 2026-11-17 07:07, JPG 2026-11-18 05:11 UTC) 다시 만들지 않았다.
  로그에 `Recaching image` 줄이 없고 DB 행이 바뀌지 않은 것이 이를 뒷받침한다. PictureLib 코드의 문제가 아니다(`CPictureThumbLoader::LoadItemCached`는 우리 항목의 `thumb`(파일 경로)을 그대로 캐시에 넘긴다). 조치: 테스트 프로필의 두 행에서 `lasthashcheck`를 `2026-11-16 00:00:00`으로 바꿨다(Kodi의 `InvalidateCachedTexture`와 같은 방식, 백업은 스크래치 폴더).
  앨범 목록을 닫았다 다시 열면 `Recaching image` 줄이 찍히고 행의 해시가 새 파일의 것이 되어야 한다. 앞으로 테스트 사진을 바꿀 때도 같다: 파일을 바꾸고 24시간을 기다리거나 이 행을 무효화해야 한다(Kodi 재시작으로는 안 된다).
- **"No information available"은 Estuary 목록 보기의 정상 동작이다.** `Container.Content()` 불리언은 내용 유형이 **비어 있을 때** 참이다(`GUIControlsGUIInfo.cpp`: `EqualsNoCase(info.GetData3(), content)`, 인자가 없으면 빈 문자열). Estuary의 목록 보기 패널(`View_50_List.xml`의 `ListThumbInfoPanel`)은 `!Container.Content() | !String.isempty(ListItem.Plot)`일 때 정보 텍스트(`ListBoxInfoVar`) 영역을 켜고,
  그 값이 비면 "No information available"(`$LOCALIZE[19055]`)을 그린다. 우리 목록은 `setContent("images")`로 내용 유형이 있고 사진에는 줄거리와 장르가 없어서 항상 이 문구가 나온다(로컬 Pictures 목록도 `CGUIWindowPictures::GetDirectory`가 `images`를 정하므로 같다). 사진의 해상도·촬영 시각·EXIF는 이 패널이 아니라 **Info wall 보기**(`MyPics.xml`의 `View_54_InfoWall`, `ListItem.Picture*`)에서 보인다.
- **Info wall에서 보일 정보의 한계(설계).** 우리 항목은 `InfoTagPicture`에 해상도와 촬영 시각만 넣는다(`kodi/plugin.py::_set_picture_info`). Kodi의 `CPictureInfoLoader`는 항목에 이미 사진 정보 태그가 있으면(`HasPictureInfoTag()`) 파일에서 EXIF를 읽지 않으므로, 카메라·노출·GPS 같은 항목은 비어 있다. 이 두 값만 넣는 것은 R12의 결정(스킨 위젯에 해상도와 촬영 시각을 `InfoTagPicture`로 준다)이고, Kodi가 파일을 읽지 않는 것은 그 부수 효과다(목록을 열 때 모든 파일을 읽지 않는다는 이점이 있지만 이것이 결정의 이유로 기록된 적은 없다). 21.3 소스로 확인: Python의 `InfoTagPicture`에는 `setResolution`과 `setDateTimeTaken`뿐이고(`InfoTagPicture.h`), `CPictureInfoTag::SetInfo`도 이 두 키만 받으며(`PictureInfoTag.cpp`), 옛 `ListItem.setInfo("pictures", {"exif:..."})`도 `exif:resolution`과 `exif:exiftime` 외의 키는 경고만 남기고 버린다(`ListItem.cpp`). 전체 화면 슬라이드쇼의 현재 사진은 다르다: `CPicturesGUIInfo::SetCurrentSlide`가 태그가 있어도 `Loaded()`가 아니면 파일에서 EXIF를 읽는다.
  값은 PictureLib DB에서 오므로 교체한 두 파일은 다시 스캔하기 전에는 옛 값(1x1, 8x8, 촬영 시각 없음)을 보여 준다.

**후속(2026-11-18): 포스터를 바꾸면 24시간 규칙 때문에 옛 포스터가 보이는가, 그리고 Kodi의 목록 디스크 캐시 (소스와 프로필로 확인, 실기기 시험은 아직).**
- **썸네일 24시간 규칙은 포스터 변경에 걸리지 않는다.** 텍스처 캐시는 이미지 **URL(파일 경로)별**로 행을 둔다(`CTextureDatabase::GetCachedTexture`의 `WHERE url='...'`). 포스터를 다른 사진으로 바꾸면 앨범 항목의 `thumb` 경로가 바뀌므로 새 URL이 따로 조회된다(캐시에 없으면 바로 만들고, 있으면 그 사진의 썸네일이라 맞다).
  24시간 규칙이 문제가 되는 것은 **같은 파일의 내용이 바뀐 경우**(사진을 편집기로 고쳐 저장 등)뿐이다. 표준 앨범 관리자의 미리보기(`ControlImage.setImage(path)`)도 경로가 바뀌면 다시 읽는다. 지난번 조치(두 행의 `lasthashcheck`를 옛 날짜로 되돌림)는 효과가 있었다: 06:44 UTC에 두 파일의 썸네일이 새 파일의 해시(`s104890`, `s33307`)로 다시 만들어졌다.
- **포스터 URL이 들어 있는 **목록**을 Kodi가 디스크에 캐시한다.** `CGUIMediaWindow::GetDirectory`는 먼저 `cachedItems.Load(GetID())`로 디스크 캐시(`special://temp/archive_cache/<창 ID>-<경로 CRC>.fi`)를 읽고, 있으면 플러그인을 **부르지 않는다**. 캐시는 목록을 만드는 데 1초가 넘고 플러그인이 `cacheToDisc`(기본 True)를 허용하면 저장된다(`duration > 1000 && CacheToDiscIfSlow()`).
  이 프로필에서 확인: "All pictures"(9,500개)는 1.1초쯤 걸려 `10002-271eb0ea.fi`(9 MB)로 저장되었고(`Saving fileitems`), 이전 세션 로그의 `Loading items: 9500, directory: ...all-pictures`는 캐시에서 읽은 것이었다(플러그인 실행 기록 없음). `CFileItemList::Load`에는 만료 시간이 없고, 캐시는 새로 고침(`Container.Refresh` 등 `GUI_MSG_UPDATE`, `Refresh(true)`)이나 기록 초기화 때 지워진다.
  이 프로필에서는 Kodi를 다시 시작한 뒤 첫 열기에서 플러그인이 다시 실행되고 캐시가 새로 저장되었다(재시작 때 지워졌다고 보이나 그 코드는 확인하지 못했다).
- **PictureLib은 이 캐시를 다루지 않는다.** `endOfDirectory`에 `cacheToDisc`를 주지 않고(기본 True), 쓰기 뒤 새로 고침도 하지 않는다(`PictureLib.LibraryVersion`은 스킨 위젯용이다). 지금 `archive_cache`에는 "All pictures" 하나만 있어 앨범 목록(`/v1/albums`)은 캐시되지 않았다(1초 안에 끝난다). 앨범이 많거나 느린 Source여서 1초를 넘으면 캐시되고, 그 뒤 포스터 변경이 Pictures 창의 앨범 목록에 반영되지 않을 수 있다.
  같은 이유로 스캔·삭제·앨범 편집 뒤에도 이미 캐시된 큰 목록("All pictures" 등)은 옛 결과를 보일 수 있다. PRD §7.6은 시스템 앨범을 "조회할 때마다 현재 라이브러리로 결과를 계산한다"고 하므로 이 캐시는 그 요구와 어긋날 수 있다.
  선택지: ① 모든 목록 응답에 `cacheToDisc=False`(항상 최신, 대신 사진을 전체 화면으로 보고 돌아올 때나 같은 목록을 다시 열 때마다 큰 목록을 다시 만든다, 9,500개에 1초 남짓), ② 쓰기 뒤 `special://temp/archive_cache/*.fi`를 지움(`xbmcvfs`, 거친 방법), ③ 지금처럼 두고 사용자가 새로 고침. 결정은 사용자의 몫이며 먼저 실기기 시험(아래 quickstart)으로 실제로 낡은 목록이 보이는지 확인한다.

**목록 캐시 실기기 확인(2026-11-18, T171 1차): 앨범 관리자로 연 경우 낡지 않았다.** 시험: Kodi 재시작 → "All pictures" 열기(`1 / 9500`) → 폴더에 사진 1개 추가(`set-001/STALE_TEST_0001.jpg`) → Pictures 창에서 컨텍스트 메뉴로 재귀 스캔("추가 1 파일") → 앨범 관리자 "All pictures" 9,501 items → 다시 열기 `1 / 9501`(새 파일 보임).
로그(UTC): 08:01:19 첫 열기, 플러그인 실행 후 `Saving fileitems`(캐시 저장). 08:03:43 같은 앨범을 바로 다시 열었을 때 `Loading items: 9500`(**캐시에서 읽음**, 플러그인 실행 없음). 08:04:08 스캔(`context_library.py`). 08:04:39 다시 열기: 플러그인이 실행되고 새로 저장(9,072,678바이트, 이전보다 큼). 즉 스캔 뒤에는 캐시를 쓰지 않았다.
- **이유(21.3 `CGUIMediaWindow::OnMessage`, `GUI_MSG_WINDOW_INIT`):** `ActivateWindow(Pictures,<url>,return)`은 요청한 경로가 창의 시작 경로(`m_startDirectory`)와 **다르면** `resetHistory`가 되어 `m_vecItems->RemoveDiscCache(GetID())`로 그 경로의 캐시를 지운다. 같으면 캐시를 그대로 쓴다. `m_startDirectory`는 창을 다른 창에서 `return`으로 열 때마다 그 경로로 바뀐다.
  08:03:43에는 직전에 열었던 경로가 같아서 캐시를 썼고, 08:04:39에는 그 사이에 사용자가 Pictures 창을 다른 경로(Home에서 연 루트)로 열었기 때문에 캐시가 지워졌다.
- **남는 좁은 경우:** 같은 앨범을 열고 Back으로 앨범 관리자로 돌아온 뒤 Pictures 창을 거치지 않고 라이브러리를 바꾸는 작업(설정의 "라이브러리 정리"·가져오기, 서비스의 자동 업데이트)을 하고 같은 앨범을 다시 열면 낡은 저장본을 읽을 수 있다(소스 분석, 아직 시험하지 않음). 목록이 1초 안에 끝나는 앨범 목록(포스터)과 폴더 목록은 저장되지 않는다.
  시험 계획: 시험 사진 정리를 겸한다. "All pictures"를 열고(9,501) Back으로 앨범 관리자 → 사진 파일 삭제 → 설정의 "라이브러리 정리" → 앨범 관리자에서 "All pictures"를 다시 열어 9,500인지 9,501인지 본다. (이 계획은 "라이브러리 정리"가 미구현이라 아래 2차에서 바뀌었다.)

**목록 캐시 실기기 확인(2026-11-18, T171 2차): 같은 앨범을 바로 다시 열면 낡은 저장본이 보였고, 컨텍스트 메뉴 제거 뒤에도 열린 목록이 다시 읽히지 않았다(Tier 2 버그). 컨텍스트 메뉴의 변경 뒤 `Container.Refresh`로 고쳤다.**
- **계획 변경.** 설정의 "라이브러리 정리"는 US6(T124–T127)이라 아직 없다(`entry.py`의 `ACTIONS`에 `settings`·`albums`·`manage_exclusions`만 있어 "Coming soon."이 나온다). 재귀 스캔은 사라진 파일의 레코드를 지우지 않는다(헌법 VI, `library/scan.py`). 그래서 정리 없이 시험했다: 시험 파일을 지운 뒤(DB 10,001개) Kodi를 재시작하지 않고 앨범 관리자에서 "All pictures"를 다시 열었다.
- **낡은 저장본 확인.** 로그(UTC) 13:46:17에 `Loading items: 9501`이 있고 그 앞에 플러그인 실행 기록이 없다. 직전에 저장된 9,501개짜리 `10002-271eb0ea.fi`(KST 17:04:40)를 읽은 것이다. 상단 막대는 `1 / 9501`이고 지운 `STALE_TEST_0001.jpg`가 맨 앞에 보였다. 저장본은 플러그인을 거치지 않으므로 최종 유효성 검사(FR-032)도 적용되지 않아, 디스크에서 사라진 파일을 걸러내지 못한다. 1차에서 소스 분석으로 짚은 좁은 경우(같은 앨범을 바로 다시 열기)가 실제로 일어났다.
- **컨텍스트 메뉴 제거 뒤 목록이 그대로.** 그 항목에서 "PictureLib..." → "Remove from PictureLib"를 하자 "1 record removed" 알림이 뜨고 DB는 10,000개(`STALE_TEST` 레코드 없음)가 되었다. 그러나 열린 목록에는 파일이 그대로 보였고 저장본 파일의 시각도 그대로였다. 원인: `ui/context_library.py::run()`이 작업 뒤 열린 목록을 다시 읽게 하는 요청(`Container.Refresh`)을 하지 않았다(`PictureLib.LibraryVersion`은 스킨 위젯용일 뿐이다). 저장본과 별개로, 사용자가 방금 지운 사진이 목록에 남는 결함이다.
- **결정(사용자, 2026-11-18): 선택지 중 "A만".** 컨텍스트 메뉴로 추가·제거·재귀 스캔을 해서 라이브러리가 바뀌었으면 `Container.Refresh`를 한 번 요청한다. Kodi는 이때 목록을 다시 읽고 그 경로의 디스크 저장본도 지운다(`Refresh(true)`). 속도 손해가 없다. 모든 목록에 `cacheToDisc=False`를 주는 방법(B)은 큰 목록을 열 때마다 약 1.1초(SMB는 유효성 검사로 더)가 들어서 택하지 않았다.
- **구현(TDD).** `ui/context_library.py::run()`이 선택한 동작을 실행하기 전과 후에 `session.library_version()`(새 접근자, `PictureLib.LibraryVersion` 읽기)을 비교해, 달라졌을 때만 `plugin.run_builtin("Container.Refresh")`를 한다. 쓰기 경로는 레코드가 바뀌었을 때만 이 값을 바꾸므로(`remove_paths`는 삭제가 있을 때, `add_picture`는 추가·갱신일 때, 스캔은 일괄 처리가 저장됐을 때) 취소, Source 밖의 경로, 제거 거부, 변화 없는 추가·스캔에서는 요청하지 않는다. `tests/integration/test_context_library.py`에 10개, `test_kodi_adapters.py`에 2개를 더했고, 새로 고침이 레코드 저장 뒤에 일어나는지(호출 시점의 DB를 기록하는 감시자)까지 확인한다. 새로 고침을 빼기, 항상 하기, 작업 전에 하기, 두 번 하기, 잘못된 속성 비교하기를 각각 넣어 테스트가 실패함을 확인했다. 게이트 네 가지 통과(2759 passed).
- **알려진 한계(받아들임).** 컨텍스트 메뉴 밖의 변경(설정의 스캔, 자동 업데이트, 가져오기, 라이브러리 정리(T127 이후), 앨범 편집) 뒤에 1초 넘게 걸려 저장된 큰 목록을 Pictures 창을 거치지 않고 같은 앨범으로 바로 다시 열면 낡은 저장본이 보일 수 있다. 앨범 관리자가 다른 경로를 먼저 열었다면 저장본은 지워진다(1차). 이 경우가 문제가 되면 B(`cacheToDisc=False`)를 다시 검토한다. T127을 구현하면 "정리 뒤 같은 앨범 다시 열기"를 시험 항목에 넣는다.
- **실기기 재확인(2026-11-19, 사용자 시험): 기대대로 동작했다.** 시험 파일(`set-001/STALE_TEST_0001.jpg`, EXIF 없는 8×8)을 컨텍스트 메뉴로 스캔 → "All pictures" `1 / 9501`, 맨 앞이 시험 파일 → 그 항목을 컨텍스트 메뉴로 제거 → 목록이 곧바로 다시 읽혀 `1 / 9500` → Back으로 앨범 관리자에 가서 다시 열어도 `1 / 9500`.
  로그(UTC): 01:14:41 스캔 뒤 첫 열기에서 플러그인이 실행되고 저장(`Saving fileitems`). 01:15:30~47 제거 스크립트(`context_library.py`)가 끝난 직후(01:15:47.8) `CGUIMediaWindow::GetDirectory`가 호출되어(`Container.Refresh`) 목록을 다시 읽었고, 01:15:48에 저장본이 새 목록으로 바뀌었다(9,072,678 → 9,071,868바이트). 01:15:57 다시 열기에서 `Loading items: 9500`은 이 새 저장본을 읽은 것이다. 시험 파일은 지웠고 `MyPictures.db`는 10,000개로 돌아왔다.
  시험 중 알게 된 점: "All pictures"는 대표 날짜(`COALESCE(taken_at, added_at)`) **내림차순**(같으면 `path_sort`)이다(`storage/system_albums.py`). 처음 시험 파일은 EXIF가 든 사진을 복사해 촬영 시각이 2019년이어서 9,501개 중 6,207번째에 있었고, EXIF 없는 파일로 바꾸자 등록 시각이 대표 날짜가 되어 맨 앞에 나왔다. 앞으로 시험 파일은 EXIF 없이 만든다(맨 앞에 보이게).

### R14 addendum (2026-11-29): 스마트 앨범 관리자와 Check 창 (tasks T116, T121, T122)

> 2026-12-01 화면 개편(아래 "R14 addendum (2026-12-01)")으로 이 절의 괄호 0→4→0, 범주 단위 괄호 컨트롤(+1·+2), 미디어의 괄호·결합, 행 없이 시작하는 새 앨범은 바뀌었다. 구조와 ID 체계는 아래 개편 절이 현재 기준이다.

구현은 tdd-agent 셋(편집 모델, 창·스킨·문자열, 보완), 검토와 한국어 문자열 다듬기는 Claude다. 실제 Kodi에서 본 것은 아직 없다: Tier 2(T123)가 남아 있고, 아래 "Tier 2에서만 확인되는 것"이 그 목록이다.

**구조**
- `ui/smart_edit.py`: Kodi를 모르는 편집 모델. 괄호 0→4→0, AND/OR(조건 있는 첫 범주는 무시 표시), 행 `+`·`-`와 상한, 미디어 라디오, `empty`/`not_empty`의 값 없음, 무작위 정렬이면 방향 없음, 위치 꺼짐이면 장소 범주 비활성(2026-12-01 폐지, 아래 "Tier 2 둘째 결과"), `Check`→`Save` 단계와 포스터 외 변경 시 `Check`로 복귀, `Check` 실패를 포커스할 컨트롤로 옮기는 `check_target`.
- `ui/smart_controls.py`: 컨트롤 ID 체계의 유일한 출처(창, 스킨 생성기, 테스트가 함께 쓴다). `ui/smart_manager.py`: 창과 `edit_album`. `ui/check_window.py`: 결과 창(처음 1,000장만 나열, 제목은 전체 수).
- `resources/skins/Default/1080i/script-picturelib-smart.xml`은 **생성 파일**이다. `tools/gen_smart_skin.py`가 만들고(손으로 고치지 않는다), 테스트가 생성 결과와 커밋된 파일이 바이트 단위로 같은지 지킨다. 행 상한을 바꾸려면 `smart_edit.MAX_ROWS`를 바꾸고 다시 생성한다(IDs가 겹치므로 9행까지).
- ID 체계: 20 이름, 21 포스터 그림, 22 포스터 단추, 41 Check/Save, 42 Cancel, 60 스크롤 막대, 70 내용(세로 grouplist). 범주 기준값 media 100, date 200, place 300, folder 400, album 500 에서 +1 여는 괄호, +2 닫는 괄호, +3 AND/OR, +4 `+`. 미디어 라디오 105·106·107, 장소 안내 309. 조건 행 r(0~5)은 기준값 + 10·(r+1) + 부분(0 행 묶음, 1 필드, 2 연산자, 3 값, 4 `-`). 600 정렬 필드, 601 방향, 610 개수 제한. Check 창은 20 제목, 23 안내, 41 OK, 42 Cancel, 50 목록, 60 막대.
- 화면은 높이가 같은 줄(50)을 쌓은 세로 grouplist다. `+`는 AND/OR·괄호와 함께 비활성이 되지 않도록 따로 한 줄이고, 행이 모자라면 그 행의 묶음을 `setVisible(False)`로 숨긴다. 이동은 모든 컨트롤에 명시했고, 숨은·비활성 컨트롤은 Kodi가 그 컨트롤의 다음 이동으로 넘어가는 규칙(`CGUIWindow::OnMove`, 20.5와 21.3 소스로 확인)에 기댄다.

**사용자가 정한 것(2026-11-28)**: 모든 범주 6행 상한(UI의 한도일 뿐 도메인에는 없다). 6행을 넘는 정의(가져오기 등)는 조용히 잘리지 않도록 편집 화면을 열지 않고 알린다(`TooManyRows`). 앨범 `not_in` 행이 많으면 그 앨범들을 구성원으로 한 표준 앨범 하나를 `not_in` 한 행으로 쓰면 된다.

**내가 정한 것(사용자가 말하지 않아 기본값으로 정했다. 틀리면 바꾼다)**
- 표준 관리자의 2026-11-19 모양을 그대로 쓴다: 어두운 테두리 입력란 같은 이름, 썸네일이 곧 단추인 포스터, `변경` 단추 없음.
- `Check`는 저장과 같은 검사를 읽기 전용으로 모두 한다: 이름(규칙과 다른 앨범과의 중복), 괄호, 순환, 값 형식, 그다음 평가와 유효성 검사(`library.albums.check_smart_album`). 계약 §4의 "검증(이름, 괄호 짝, 순환, 값 형식)"대로다. `Save`는 그 사이 다른 곳이 이름을 가져갔을 수 있어 다시 검사한다. FR-054(그 사이 삭제된 앨범 조건 빼기)는 `Check`가 아니라 `Save`가 한다.
- 날짜·장소·폴더·앨범 조건이 하나도 없는 정의(미디어 유형만 있어도)는 `Check`와 포스터 단추가 표준 관리자처럼 거절한다(OK 대화상자, 포커스는 날짜 범주의 `+`; T227, 사용자 2026-11-29). 순서는 이름 → 조건 있음 → 괄호 → 순환 → 값 형식이고, 그 사이 삭제된 앨범에 대한 조건을 `Save`가 빼는 FR-054 다음에 조건 있음을 본다(그 조건 하나뿐이었다면 거절된다). `Check`는 `Save`가 저장할 모양으로 정의를 본다.
- 포스터 단추는 **정의**의 검사(괄호, 값 형식)만 본다. 이름은 정의가 아니므로 이름 중복이나 빈 이름이 포스터 선택을 막지 않는다(`Check`만 막는다). 처음에는 포스터도 `Check`의 모든 검사를 했는데, 이름을 정하기 전에 포스터부터 고르는 사용자를 막아서 되돌렸다.
- 개수 제한: Kodi의 숫자 입력 창은 취소와 "비운 채 확인"을 구별하지 못한다(둘 다 빈 문자열). 비우면 제한 없음으로 하면 취소가 기존 제한을 지운다. 그래서 제한이 없을 때는 숫자 입력이 바로 열리고 빈 입력은 아무것도 바꾸지 않으며, 제한이 있을 때는 먼저 "개수 제한 변경"과 "제한 없음"을 고르게 한다. PRD §7.11.3과 계약 §4의 문구를 그렇게 고쳤다.
- AND/OR 무시 표시: 조건 있는 첫 범주의 AND/OR는 눌리고 저장값도 바뀐다(계약의 JSON이 그 값을 보존한다). 처음에는 `[COLOR]`로 흐리게 칠했으나 Tier 2에서 사용자가 다른 글자색과 같게 하라고 해 2026-12-01에 없앴다(아래 "Tier 2 첫 결과"). 미디어 범주에는 AND/OR가 없다(위에 범주가 없다).
- Space(`ACTION_PAUSE`)는 괄호 단추만 누른다. 0은 누르지 않는다.
- 이름 규칙(빈 이름, 표시 폭 40 초과)도 `Check`가 본다. `Save`의 `save_smart`가 다시 검사하지만, 저장 단계는 `Check`를 거쳐야만 오고 이름을 바꾸면 `Check`로 돌아가므로 이름 규칙 위반은 `Save`에 오지 않는다(창의 저장 작업은 `AlbumNameError`를 잡지 않는다. 지금은 닿지 않는 길이다).
- 순환 알림은 어디서 걸렸는지에 따라 문구가 다르다(T228, 사용자 2026-11-29). `Save`는 저장하지 않았으므로 "Not saved: B > A > B"(문자열 30233)이고, 저장 전의 검사인 `Check`는 "These albums refer to each other: B > A > B"(30358, 한국어 "앨범이 서로를 참조합니다: …")다. 포스터 단추는 정의 검사만 하므로 순환 문구를 낼 일이 없다.
- 정렬 이름은 스펙의 "촬영 시각·등록 시각", 조건 필드 이름은 "촬영일·등록일"이다(문자열 30332·30333이 정렬용). 한국어는 PRD 용어를 따랐다: 비디오 클립, 최근 N일 이내, 비어 있음, 비어 있지 않음, 시작함. `Check` 단추의 한국어는 "확인"이다(T224, 사용자 2026-11-29; 처음에는 "검사"였는데 "유효성 검사"(§7.9)와 겹쳐서 바꿨다). "확인"은 다른 창의 OK 단추 말과 같으므로, Tier 2에서 "확인"(Check)과 "저장"(Save)이 한 단추의 두 상태로 자연스럽게 읽히는지 본다.

**Tier 2에서만 확인되는 것**: 숫자 입력 창이 Kodi 21.3에서 취소와 비운 확인에 정말 같은 빈 문자열을 주는지와 기존 제한이 살아남는지. grouplist가 단추 안쪽 컨트롤로 스크롤되고, 숨은 행이 접히고, 막대가 넘칠 때만 보이는지. ↑↓가 숨은·비활성 컨트롤을 건너뛰는지와 `+`로 새 행에 포커스가 가는지. `[COLOR]` 흐림(포커스된 AND/OR 포함)과 `disabledcolor`. Kodi가 켜 준 뒤의 라디오 상태. 날짜 입력 창의 왕복(`DD/MM/YYYY`, 공백 채움). 창을 열 때의 시간(컨트롤 호출 약 60번, 호출마다 GUI 잠금)과 누를 때의 속도. 제한 없는 큰 라이브러리나 SMB에서 `Check`와 포스터(유효성 검사가 모든 폴더를 나열한다). 300 px 단추 안에서의 한국어 라벨과 긴 CJK 값. "개수 제한" 선택 목록이 관리자 위에서 보이는 모습과 뒤로 가기. 거부된 `Check` 뒤의 포커스(이름 또는 앨범 행). `Check` 알림 문구(순환 문구 포함).

### R14 addendum (2026-12-01): 스마트 관리자 화면 개편, 시안 `smart album_2.pdf` (tasks T229, T230)

사용자가 새 시안(수정 전/후 화면과 설명)을 주었고 불분명한 점 여섯 가지를 묻고 답을 받았다. 구현은 tdd-agent 둘(도메인·편집 모델, 창·스킨·문자열)과 그 뒤 보완 한 번, 검토는 Claude다. 실제 Kodi에서 본 것은 아직 없다(T231).

**사용자가 정한 것(2026-12-01)**
- 괄호는 **범주마다** 둔다(시안의 행 단위 괄호가 아니다). 화면은 범주의 첫 행 왼쪽에 `(`, 마지막 행 오른쪽에 `)`를 둔다. 행이 하나면 시안과 같다.
- 괄호 최대: 미디어가 식에서 빠졌으므로 기존 정의를 검증한 뒤 3으로 충분하면 3, 4가 필요하면 4로 한다. 검증: 날짜·장소·폴더·앨범 네 항을 괄호로 묶는 방법은 서로 다른 트리가 5가지뿐이고(`tools`가 아니라 임시 스크립트로 괄호 0–4의 모든 조합을 `build_expr`로 세었다) 괄호 1개까지는 4가지, 2개까지면 5가지 전부다. 사용자 DB의 스마트 앨범 정의(1개)는 괄호가 0개다. 그래서 **3**, 순환 0→1→2→3→0. (같은 항이 같은 범주 안 조건들의 AND라서 항은 범주 하나다. 왼쪽 결합 규칙 때문에 `((A·B)·C)·D`처럼 앞에서 겹치는 괄호는 의미가 없다.)
- 미디어는 필수 속성이고 나머지 조건의 결과에 독립적으로 AND된다. JSON v1과 DB는 그대로 두고 미디어의 join은 `and`, 괄호는 0으로 **고정**(`validate()`가 `bad_join`, `bad_paren_count`로 거절)이며 화면에 보이지도 고칠 수도 없다. `build_expr`는 `media AND (나머지 식)`을 만든다(저장소의 `_compile_expression`은 그대로 쓴다).
- 시안 17줄(앨범 아래 AND)은 없앤다. 날짜 위에도 AND가 없다(첫 범주의 join은 늘 무시된다).
- 새 앨범은 범주마다 빈 행 하나로 시작한다. `Check`/`Save`/`Cancel`/포스터는 그대로다.
- 정렬: `-`·`+` 단추는 오른쪽 정렬, 글자는 단추 가운데. AND/OR 단추와 글자는 가운데. 여는 괄호 글자는 단추 안 오른쪽, 닫는 괄호 글자는 왼쪽.

**구현**
- `domain/smart.py`: 괄호 0–3, 미디어 고정 검증, `tokens`·균형 검사·`tidy_parens`가 미디어를 무시. 저장소·서비스 코드는 바뀐 곳이 없다. DB `CHECK`는 0–4로 두었다(마이그레이션을 피하려는 것이며 도메인 검증이 더 좁다).
- `ui/smart_edit.py`: 미디어에 join·괄호 없음, 범주마다 최소 한 행. "빈 행" = 값이 필요한 연산자인데 값이 `None`인 행(`empty`/`not_empty` 행은 값이 없어도 조건이다). 빈 행은 `to_query()`에서 빠지므로 검증까지 가지 않는다. 그래서 옛 UI의 "값을 비운 행 → 값 형식 오류"는 사라졌고(빈 값은 조건이 아니다), 형식 오류는 값이 있는데 틀린 경우(0일 등)만 남는다. `-`는 행을 지우고, 하나뿐인 행에서는 처음 필드·연산자·빈 값으로 되돌린다. 실제 조건이 없는 범주의 괄호는 0으로 되돌아간다. `SmartEdit.check_target`이 검증 오류의 조건 번호(빈 행을 뺀 번호)를 보이는 행 번호로 바꾼다. Check→Save 단계는 정의가 바뀔 때만 Check로 돌아간다(`+`로 빈 행만 늘려도 `Save` 유지).
- `ui/smart_controls.py`: 범주 수준 OPEN/CLOSE와 미디어 괄호(101·102)가 없어지고 행 단위 `ROW_OPEN`(5)·`ROW_CLOSE`(6)가 생겼다. 범주 수준은 AND/OR(+3, 장소·폴더·앨범만)와 `+`(+4)뿐이다. `main_control(category, row)`는 필드 컨트롤(앨범 행은 연산자)을 준다.
- `tools/gen_smart_skin.py` → `script-picturelib-smart.xml`: 줄 순서는 미디어(제목 + 라디오), 범주마다 [AND/OR(날짜 제외)], 제목 줄("Date:" 등, 콜론은 스킨 라벨이 붙인다), [장소 안내], 행 `[(] [필드][연산자][값] [)] [-]`, `+` 줄이고, 앨범 뒤에 구분선, 정렬("Sort:"), 개수 제한("Limit:")이다. 앨범 행은 필드 단추 대신 고정 문구(문자열 30362 "The Picture/Clip", 한국어 "사진/비디오 클립")다.
- `ui/smart_manager.py`: 첫 행의 여는 괄호와 마지막 행의 닫는 괄호만 보이고 눌린다(숨은 것의 마우스 클릭은 무시). 실패한 `Check`는 해당 범주의 첫 행 `(`나 마지막 행 `)`로 포커스한다.

**내가 정한 것(사용자가 말하지 않아 기본값으로 정했다. 틀리면 바꾼다)**
- 켜진 괄호의 색은 호박색(`FFC107`)이다. 사용자가 예로 든 청록은 이 스킨의 포커스 색(`12B2E7`)과 같아 포커스된 괄호 글자가 배경에 묻힌다. 0개는 기존 흐림 색(`5A616B`)이다. 비활성 괄호(조건 없는 범주; 위치 꺼진 장소는 2026-12-01에 폐지)에는 태그를 붙이지 않는다. `[COLOR]` 태그가 `disabledcolor`를 덮어서 비활성이 켜진 것처럼 보이기 때문이다.
- "정렬"과 "개수 제한" 제목에도 콜론을 붙였다(시안에 콜론이 있다). 장소 안내 문구는 필드 열에 맞춰 왼쪽 180으로 옮겼다. 구분선은 20 px 높이 묶음 안의 2 px 선이다.
- Space는 괄호만 누른다는 기존 결정은 그대로다.
- 옛 정의를 읽을 때 미디어 괄호를 고치는 규칙은 두지 않았다: 테스트 프로필 DB 여섯 개에서 그런 정의가 없고(스마트 앨범은 하나이며 괄호 0), 이 기능은 아직 배포 전이다. 그런 정의가 있으면 손상으로 열리지 않는다.
- 값이 `""`(빈 문자열)인 행은 빈 행이 아니라 틀린 값이다. 창이 `""`를 만들지 못하므로(빈 입력은 변화 없음) 닿지 않는 길이다.

**알려진 것**: 저장 서비스가 삭제된 앨범에 대한 조건을 `Save`에서 먼저 빼므로 `SmartQueryInvalid`의 조건 번호는 그만큼 줄어든 목록 기준일 수 있다(개편 전부터 있던 것이고, 창은 자기 `to_query()` 기준으로 변환한다).

**Tier 2에서만 확인되는 것**(quickstart Q15g): 라벨 `$ADDON[script.picturelib 30301]:`이 "Date:"로 나오는지. 괄호 글자 정렬(`textoffsetx` 15, 100 px 단추에서 `(((`). 0개 회색(`5A616B`)이 청록 포커스 위에서 읽히는지, 호박색이 포커스·비포커스 모두 읽히는지, 태그 없는 비활성 괄호가 `disabledcolor`로 읽히는지. 숨은 컨트롤(보이는 행 묶음 안의 숨은 괄호 단추) 이동: 숨은 닫는 괄호를 지나 `-`로 가는지, 숨은 여는 괄호에서 멈추는지, 앨범 행의 연산자가 위아래 이동의 대상이 되는지. 구분선 묶음(20 px)과 `itemgap` 10의 간격, 새 행으로의 스크롤, `-`·`+`(x 1400~1500)와 막대(x 1550)가 겹치지 않는지, 한국어 "사진/비디오 클립"이 280 px 칸에 들어가는지.

**Tier 2 첫 결과 (2026-12-01, 사용자, 개발 PC Kodi 21.3, 프로필 `~/picturelib-perf/tier2-ui`: 사용자 Tier 2 프로필의 복사본)**
- Q15g의 ①~⑥ 중 제목 줄 콜론, `-`/`+`와 AND/OR 정렬, 괄호 색(회색·호박색)과 포커스 위 가독성, 숨은 괄호를 건너뛰는 ←→ 이동, 앨범 행 문구의 폭은 그대로 통과했다(숨은 컨트롤로의 이동을 Kodi가 그 컨트롤의 다음 이동으로 잇는다는 가정이 맞았다).
- 사용자가 고치라고 한 것(같은 날 반영): ① 앨범 행의 고정 문구를 필드 칸 가운데 정렬 ② 구분선 위아래 여백을 1.5배로(줄 높이 20 → 30 px, 2 px 선을 가운데에: 위아래 9 → 14 px) ③ AND/OR 글자색을 다른 글자색과 같게(조건 있는 첫 범주의 AND/OR를 흐리게 칠하던 `[COLOR]`를 없앴고, 쓰는 곳이 없어진 `SmartEdit.join_ignored`도 없앴다. 조건 없는 범주의 AND/OR는 비활성이라 `disabledcolor`로 회색인 것은 그대로다) ④ 위치 사용이 켜져 있을 때 장소 제목과 첫 조건 행 사이의 빈 줄 제거.
- ④의 원인: 위치 끔 안내문의 줄(50 px 묶음)을 두고 창이 **안내문 라벨만** 숨겼다. grouplist는 숨은 컨트롤만 접으므로 빈 묶음이 빈 줄로 남았다. 줄 묶음에 ID(309)를 주고 창이 그 묶음을 숨기게 했다(조건 행과 같은 방식). 교훈: 스킨의 한 줄을 숨길 때는 줄(묶음)을 숨긴다. 테스트는 XML만 읽어서는 보이지 않던 것이라 "안내문 줄은 grouplist의 직접 자식이고 라벨만 품는다"를 확인한다.
- 사용자가 적은 "하나뿐인 행에서 `-`는 값을 비운다"(예: `Country is Korea` → `Country is`)는 이미 그렇게 동작했다(`remove_row`가 하나뿐인 행을 처음 필드·연산자와 빈 값으로 바꾼다). 필드나 연산자를 바꿔 둔 행은 `Country is`로 돌아간다. 장소 예를 창 단위 테스트로 고정했다.

**Tier 2 둘째 결과 (2026-12-01, 사용자)**
- 사용자 결정: `-`가 하나뿐인 행을 비울 때 필드·연산자는 처음 값(`Country is`)으로 돌아간다(지금 방식 유지). 조건 없는 범주의 AND/OR는 비활성이라 어두운 색(`disabledcolor`) 그대로다.
- 확인됨: Place 제목 아래 빈 줄이 없어짐, 앨범 행 문구 가운데 정렬, AND/OR 글자색(비활성은 어둡고 활성은 다른 단추와 같다).
- **장소 범주는 위치 설정과 상관없이 늘 활성이다.** 안내문(문자열 30350)과 비활성 동작을 없앴다. 이유: 설정이 꺼져 있어도 이전에 켜고 스캔한 위치 정보가 DB에 있을 수 있다. 평가 쪽(`storage/smart.py`의 `place_enabled`, `library/albums.py`의 `_places_shown()`)은 그대로다: 설정이 꺼져 있으면 장소 조건은 아직 값 없음으로 계산된다(PRD §7.14). 이를 DB에 남은 위치 정보로 계산하게 바꿀지는 사용자에게 물었다(미정).
- 간격: 구분선 위아래 여백을 각각 15px(줄 높이 32 px, 2 px 선이 가운데), 정렬 줄과 개수 제한 줄 사이를 15px(정렬 줄 묶음을 50 + 15 px로)로 정했다(앞의 14px을 대체한다).
- **`-` 뒤에 값 글자가 남던 버그(실물 Kodi에서만 보임).** `Country is Korea`가 하나뿐인 행에서 `-`를 누르면 모델은 값을 비웠는데 값 단추에 "Korea"가 그대로 남았다. 원인(Kodi 21.3-Omega `xbmc/interfaces/legacy/Control.cpp`): `ControlButton::setLabel`(256행)과 `ControlRadioButton::setLabel`(648행)은 `if (!label.empty()) strText = label;`로 빈 문자열을 무시하고 이전 글자를 다시 칠한다. `ControlLabel::setLabel`과 `ControlEdit::setLabel`은 `strText = label`로 빈 문자열도 반영한다. 테스트의 가짜 컨트롤이 빈 문자열도 반영해서 드러나지 않았다. 고침: 가짜를 Kodi와 같게(단추·라디오 버튼은 빈 라벨을 무시) 고쳐 테스트를 먼저 실패시키고, 창의 `label()`이 빈 글자 대신 공백 하나를 보낸다. 같은 원인으로 무작위 정렬일 때 방향 단추(빈 글자여야 한다)도 이전 글자가 남을 수 있었다. 교훈: 가짜가 Kodi의 이상한 동작까지 흉내 내야 테스트가 그 버그를 본다.

- **조건별 `join`과 저장 구조(T234, 사용자 2026-12-01, 시안 `smart album_3.pdf`).** 한 범주 안에서 AND와 OR를 섞을 수 있게 했다. 조건의 `join`은 **앞 조건들의 결과와** 결합하는 연산자이고(범주의 `join`과 같은 규칙, 첫 조건의 것은 무시하되 보존), 우선순위는 같아 왼쪽부터 계산한다. 뒤 조건이 연산자를 갖는 이유: 행을 더하면 새 행의 기본 AND만 생기고, 행을 지우면 남는 행들이 자기 연산자를 그대로 가지며(`A AND B OR C`에서 B를 지우면 `A OR C`), 앞 조건이 연산자를 가졌다면 마지막 행에 보이지 않는 값이 생겼을 것이다. 앨범을 지워 조건이 연쇄 삭제될 때도 같은 규칙이다(첫 조건이 사라지면 다음 조건이 첫 조건이 되어 그 `join`은 무시된다). JSON은 v1 그대로 `conditions[].join` 선택 항목이고 없으면 `and`, 쓰는 쪽은 `and`가 아닐 때만 써서 이전 정의의 파일이 바뀌지 않는다. `build_expr`는 후속 조건이 모두 AND이면 이전과 같은 트리(`Term` 하나)를 만들어 SQL과 기존 테스트가 그대로이고, OR가 있으면 한 조건짜리 `Term`을 왼쪽부터 `Combine`으로 접는다. DB는 스키마 버전 2: `smart_condition.joiner TEXT NOT NULL DEFAULT 'and' CHECK (joiner IN ('and','or'))`를 `ALTER TABLE ADD COLUMN`으로 더하는 `STEPS[1]`(`create_v1`은 그대로, 새 DB는 두 단계를 모두 지난다). 처음으로 실제 마이그레이션 단계가 생겨, "미래 버전" 시험(`STEPS`를 바꿔 끼우는 것)은 버전 3을 가정하도록 고쳤다.
- **장소 조건은 저장된 값으로 평가한다(T233, 사용자 2026-12-01).** 이전에는 위치 사용이나 변환이 꺼져 있으면 `country`·`city` 열 대신 `NULL`을 비교했다. 지금은 설정과 상관없이 열을 비교한다. 설정을 끄면 목록·필터·외부 경로에서는 곧바로 숨지만(읽기 모델) 스마트 앨범의 결과는 다음 처리가 값을 지울 때까지 그대로다. 다음 처리 뒤에는 열이 비어 "값 없음"이 데이터에서 저절로 나온다.

- **행 사이 AND/OR 단추(T235, 시안 `smart album_3.pdf`).** 마지막이 아닌 행의 닫는 괄호 칸(왼쪽 1180, 너비 100)에 둔다. 컨트롤은 같은 칸에 두 개다(`ROW_JOIN`=7과 `ROW_CLOSE`=6): 창이 마지막이 아닌 행에서는 `ROW_JOIN`만, 마지막 행에서는 `ROW_CLOSE`만 보이게 한다. 좌우 이동 사슬은 값 → `ROW_JOIN` → `ROW_CLOSE` → `-`이고, Kodi가 숨은 컨트롤로의 이동을 그 컨트롤의 다음 이동으로 잇는다는 점을 이용해(괄호 때 Tier 2에서 확인된 동작) 숨은 쪽을 건너뛴다. 단추는 **다음 행**의 `join`을 보이고 바꾼다. 값이 빈 행 앞의 단추는 그 빈 행의 `join`을 바꾸는 것이라 정의가 바뀌지 않으므로 `Save` 단계가 유지되고, 빈 행이 첫 행 앞에 있으면(`[빈 행, C]`) 단추가 C의 `join`을 바꿔 `Check`로 돌아간다(C가 첫 조건이 되어 평가에는 영향이 없지만 정의 값이 바뀐 것은 맞다). 연산자를 바꾸는 `set_op`이 행을 새로 만들며 `join`을 잃던 것은 T234 보고에서 발견되어 `_replace`로 고쳤다.

**Tier 2 셋째 결과 (2026-12-01, 사용자): 대표 날짜 필드와 날짜 입력 창 (T236–T238)**
- 사용자 요청: 날짜 행의 필드 목록에 "대표 날짜"(촬영 시각, 없으면 등록 시각)를 더한다. 처음에는 세 번째 항목, 영어 이름 `Representative date`로 만들었으나(T236) 사용자가 같은 날 바꿨다: UI 이름은 **"Date"**(한국어 "날짜")이고 날짜 범주의 **기본 필드**다(T239). 기본 필드는 목록의 첫 항목이므로(`smart_edit`의 빈 행은 첫 필드·첫 연산자, `-`로 비운 행도 같다) 목록 순서가 `rep_date`, `taken`, `added`가 된다. 저장된 앨범은 필드를 명시하므로 영향이 없다. 날짜 입력 창의 제목에 Kodi의 짧은 날짜 형식을 붙이고(`Date taken (YYYY-MM-DD)`), 둘째 줄의 날짜도 같은 형식으로 보인다.
- **대표 날짜 필드**: 계약 필드 `rep_date`(DB의 생성 열 `picture.rep_date = COALESCE(taken_at, added_at)`). 비교는 `taken`·`added`와 같은 일 단위 규칙이다. 값이 늘 있으므로 `empty`는 거짓, `not_empty`는 참이다. 계약 버전은 v1 그대로(필드만 늘었다).
- **Kodi의 날짜 입력 창은 지역 설정을 따를 수 없다.** `Dialog().input(..., type=INPUT_DATE)`가 여는 `CGUIDialogNumeric`(Kodi 21.3-Omega `xbmc/dialogs/GUIDialogNumeric.cpp`)은 `FrameMove`가 둘째 줄을 `StringUtils::Format("{:2}/{:2}/{:4}", day, month, year)`로 그리고, `GetOutputString`이 `{:02}/{:02}/{:04}`를 돌려주며, 칸 이동 `m_block`도 일(0)→월(1)→연(2)으로 고정이다. 지역 설정을 읽는 코드가 없다. 제목(`SetHeading`)만 바꿀 수 있는데, 지역 형식이 `YYYY-MM-DD`일 때 제목에 그 형식을 쓰면 창이 실제로 받는 일/월/년 순서와 어긋난다. 그래서 사용자가 애드온이 직접 만드는 창(선택지 C)을 골랐다.
- **지역 짧은 날짜 형식을 읽는 방법이 Kodi 버전마다 다르다.** 21.3-Omega(`xbmc/interfaces/legacy/ModuleXbmc.cpp`): `getRegion('dateshortraw')`가 형식 자체(`DD/MM/YYYY`, `YYYY-MM-DD`, `D. M. YYYY`, `D-mmm-YY` 같은 Kodi 형식. 선택지는 `xbmc/LangInfo.cpp`의 `shortDateFormats`와 지역 기본값)를 돌려주고, `dateshort`는 **오늘 날짜를 그 형식으로 찍은 문자열**이다. 20.5-Nexus: `dateshortraw`가 없고(알 수 없는 id는 빈 문자열), `dateshort`가 형식을 strftime 꼴(`%d`, `%-d`/`%#d`, `%m`, `%-m`/`%#m`, `%Y`)로 돌려준다. 그래서 `dateshortraw`를 먼저, 비면 `dateshort`가 `%`를 포함할 때 그것을 읽고, 둘 다 안 되면(또는 일·월·연이 하나씩 없으면) `YYYY-MM-DD`를 쓴다. 이 프로필(`tier2-ui`)은 국가 Australia, 짧은 날짜 형식 `regional`이다(2026-12-01 `guisettings.xml`).
- **키 입력.** 기본 키맵(21.3 `system/keymaps/keyboard.xml` `<global><keyboard>`)은 윗줄과 숫자 키패드의 숫자를 `Number0`–`Number9`(`REMOTE_0`–`REMOTE_9`)로, Backspace를 `Back`으로, Enter를 `Select`로 보낸다. 키맵으로 만든 동작은 `CAction(actionID, name, key)`(`xbmc/input/actions/Action.cpp`)로 `m_buttonCode`에 키 코드를 담으므로 Python의 `Action.getButtonCode()`로 키를 알아본다: Backspace는 `KEY_VKEY 0xF000 | XBMCVK_BACK 0x08 = 0xF008`(선례: `DELETE_KEY = 0xF087`). 리모컨의 Back 단추는 이 코드가 아니어서 취소로 남는다. Enter가 `Select`라 포커스된 단추를 누르므로 처음 포커스를 OK 단추에 둔다(키보드 사용자는 숫자 키로 입력하고 Enter로 확인한다).
- **설계 결정(Claude의 기본값, 사용자 확인 대기).** (1) 칸 너비는 일·월 2자리, 연 4자리로 고정하고 형식의 `D`·`M`은 `DD`·`MM`, `YY`는 `YYYY`, 월 이름(`mmm`)은 `MM`으로 바꿔 보인다(숫자 패드로 월 이름이나 두 자리 연도를 받을 수 없다). 칸 순서와 구분 문자는 지역 형식 그대로다. (2) 입력 규칙은 Kodi 숫자 입력 창과 같은 틀이다: 칸의 첫 숫자는 칸을 비우고, 더 입력할 수 없는 숫자(일 4 이상, 월 2 이상)나 가득 찬 칸은 자동으로 다음 칸으로 가며, 날짜는 그 달의 일수로 바로잡는다(`VerifyDate`). (3) 행의 값 단추는 처음에 `YYYY-MM-DD`로 두었으나 사용자가 같은 날 입력 창과 같은 형식으로 보이게 하라고 했다(T240; 저장 값은 형식과 상관없이 늘 `YYYY-MM-DD`). (4) 값이 없으면 오늘(기기 현지 날짜)로 시작한다(Kodi의 창과 같다).
- **Tier 2에서만 확인되는 것**: 숫자 키와 Backspace(`0xF008`)가 스크립트 창에 그렇게 오는지, 3×4 단추의 포커스 이동, 강조색 `[COLOR]`가 한 줄 라벨 안에서 칸만 칠하는지, 지역 형식 `D. M. YYYY` 같은 공백 포함 형식의 모양.
- 사용자는 Q15c ①("최근 N일 이내" 옵션을 못 찾음)을 이 작업을 마친 뒤 이어서 확인하기로 했다. 코드에는 이 연산자가 이미 있다(`Within the last (days)`, 세 번째).

**Tier 2 셋째 결과, 이어서 (2026-12-02, 사용자): 행 단추의 지역 형식, 일수·개수 제한 입력 (T240, T241)**
- 사용자는 Q15i ①~⑦이 모두 이상 없다고 했다(날짜 필드 목록, 날짜 입력 창의 형식·조작·키·모양, 행의 값 단추의 지역 형식). 저장되는 값이 `YYYY-MM-DD`인지는 사용자가 Claude에게 확인을 맡겼다: 표시 문자열을 저장하도록 일부러 깨뜨린 변이를 테스트 4개가 잡고, `DD/MM/YYYY` 설정에서 `05032024`를 넣어 저장하면 DB의 `smart_condition.value`가 JSON `"2024-03-05"`임을 `test_a_picked_date_is_stored_as_iso_while_the_button_shows_the_regional_text`가 확인한다.
- 사용자 요청: (1) `최근 N일 이내`의 일수 입력이 옛 Kodi 숫자 입력 창을 쓰는 것을 날짜 입력 창과 같은 창으로 바꾼다(날짜 형식은 필요 없고 제목은 `Days` 같은 것). (2) 개수 제한도 같은 창을 쓴다(같은 날 이어서). (3) 영어 연산자 이름 `Within the last (days)`를 `In the last N days`로 바꾼다(`Within the last N days`가 길면 이것).
- **설계 결정(Claude의 기본값).** (a) 같은 창과 스킨을 쓰고 항목(`Entry` 프로토콜)만 날짜(`DateEntry`)와 숫자(`NumberEntry`)로 바꾼다. 숫자는 칸이 하나라 `<`·`>` 단추를 숨기는데, Kodi 21.3 `CGUIWindow::OnMove`(`xbmc/guilib/GUIWindow.cpp` 951–986행)는 포커스를 받을 수 없는(숨은) 이동 대상을 만나면 그 컨트롤 자신의 이동 목적지를 따라 계속 가고, 이동 기록에 이미 있는 컨트롤이면 이동하지 않는다. 그래서 스킨의 명시적 이동이 그대로 쓸 수 있다고 보았다(7에서 아래로는 숨은 `<`를 지나 지우기로, 0에서 좌우는 제자리). 실물 Kodi에서 확인한다(Q15i ⑧). (b) 범위는 창이 바로잡지 않는다: 0과 99999도 들어가고 `Check`가 거절한다(계약의 일수 1–36500, 제한 1–10000; Q15c ①③ 유지). 날짜 입력 창은 항상 유효한 날짜로 바로잡는 것과 다르지만 "범위는 `Check`의 몫"이라는 기존 규칙(개수 제한의 `set_limit`)을 지켰다. (c) 처음 누른 숫자는 현재 수를 대신하고 이어서 붙으며, 5자리(36500, 10000이 최대)에서 다음 숫자는 새 수로 시작한다. 아무것도 안 누르고 값이 없을 때 OK는 값을 주지 않는다(옛 숫자 입력의 "비운 입력은 아무것도 바꾸지 않는다"와 같다). (d) 개수 제한의 "개수 제한 변경 / 제한 없음" 목록은 그대로 둔다: 새 창은 취소와 빈 확인을 구별하지만 숫자를 대신할 수만 있고 비울 수 없어서(지우기는 처음 수로 돌아간다) 제한을 없애는 길은 여전히 목록이다. (e) 창과 파일 이름은 `date_window`·`DateWindow`·`script-picturelib-date.xml` 그대로 두었다(이름 바꾸기는 요청이 아니다). 제목은 일수 `Days`("일수"), 제한은 기존 문자열 `Limit`("개수 제한")이다.
- **지운 것**: `kodi/ui.number_input`과 `_NUMBER`, 그 테스트, 가짜의 `Dialog.numeric`과 `kodi_api.json` 항목(쓰는 곳이 없어졌다). 가짜에서 쓰지 않는 실제 Kodi API를 남기는 선례(`multiselect`)가 있으나 나중에 필요하면 되살린다.

**Tier 2 셋째 결과, Claude의 자동 확인 (2026-12-02): Q15c, Q15d, Q15f**
- 방법: 사용자 요청("네가 할 수 있는 것은 네가 먼저 하고")으로 Claude가 `tier2-ui`의 복사본 프로필 `tier2-claude`(JSON-RPC 9090, 이벤트 서버 9800)에서 실제 Kodi 21.3을 조작하고 JSON-RPC 정보 라벨로 읽었다(포커스된 컨트롤, 대화상자 종류와 본문, 버튼 라벨). 알림(토스트) 문구는 읽을 수 없어 알림이 떴는지(`Window.IsActive(notification)`)와 포커스 위치만 확인했다. 화면 캡처는 쓰지 않았다(사진 노출 금지). 두 Kodi가 한 프로필을 쓰면 이벤트 서버 UDP 9777을 나누어 가져 신호가 사용자 Kodi로 갈 수 있어 프로필을 나누었다.
- **Q15c**: ② 괄호 하나만 눌러 `Check` → 알림 + 포커스가 여는 괄호 단추. ③ 개수 제한 0 → 알림 + 포커스가 개수 제한 단추. ④ 대소문자만 다른 중복 이름 → 알림 + 포커스가 이름 단추. ⑤ 표준 앨범 `T2 Slides`가 스마트 앨범 `Wide`를 구성원으로 가진 상태에서 `Wide`에 `포함됨 T2 Slides` → 알림 + 포커스가 앨범 행의 값 단추(순환). ⑥ 이름이 공백뿐 → 알림 + 포커스가 이름 단추. **이름을 모두 지우고 OK하면 `text_input`이 빈 문자열을 취소로 보므로 이름이 그대로 남는다(기존 설계). 그래서 quickstart ⑥을 "공백만으로 바꾸고"로 고쳤다.** ⑦ 조건 없음, 연산자만 바꾼 값 없는 행, 미디어 유형만 고름: 모두 "This smart album has no conditions, so it would be empty. Add a date, place, folder or album condition." OK 대화상자, 확인하면 포커스가 날짜 범주 `+`(204). ⑧ 고친 뒤 `Check`가 결과 창(OK/Cancel)을 연다.
- **Q15d**: `Check` 통과 뒤 `Save` 상태에서 포스터만 바꾸면 `Save` 유지; 같은 이름·같은 날짜 값·같은 정렬 필드·같은 개수 제한을 다시 고르면 `Save` 유지; 이름 한 글자, 괄호, AND/OR, 행 값, 정렬 필드, 개수 제한은 `Check`로 돌아오고 다시 `Check`→결과 OK로 `Save`가 된다. `+`로 빈 행만 늘리면 `Save` 유지, 그 행에 값을 넣으면 `Check`. 정의가 실패한 상태(여는 괄호만)의 포스터 단추는 알림만 뜨고 목록이 열리지 않으며 포커스가 포스터 단추에 남는다. 변경한 채 `Cancel`은 "Discard your changes?"(기본 No)를 묻고 Yes가 닫는다.
- **Q15f**: ② 자동 삭제를 끄고 `Trip`을 지울 때 확인 창이 "Albums to be deleted: Trip / Albums losing members: Not Trip, Only Trip, Wide"; ③ 삭제 뒤 `Wide`는 `A AND B`(남은 여는 괄호 없음)로 열리고 `Not Trip`·`Only Trip`은 목록 수 0, `Edit`로 열면 네 범주 모두 빈 행, `Check`는 위 ⑦의 대화상자와 `+` 포커스; ④ 자동 삭제를 켜고 같은 구조(`Wide`는 결과가 있는 `Last folder Is A` 조건)에서 `Trip`을 지우면 "Albums to be deleted: Trip, Not Trip, Only Trip / Albums losing members: Wide"이고 확인하면 `Wide`만 남는다. (처음 `Wide`가 결과 0이도록 만들었을 때는 `Wide`도 함께 삭제됐다: 자동 삭제가 결과 0인 앨범을 지우는 설계 그대로다.)
- **Q15f ⑤ (같은 날 이어서 Claude가 확인)**: 자동 삭제를 끈 채 결과가 0인 스마트 앨범 `Nothing`(날짜 이후 2099-01-01)을 저장했다(켠 채 저장하려 하면 "With \"Delete empty albums automatically\" on, these albums with no pictures will be deleted (1): Nothing / Proceed?"로 묻는다: 빈 앨범은 켠 채로는 만들어 둘 수 없다). Pictures 창에서 사진의 컨텍스트 메뉴 `PictureLib…` > `Remove from PictureLib`를 눌렀을 때, 꺼져 있으면 확인 창이 "To remove: 1 records"뿐이고 `Nothing`은 남는다. 켜면 확인 창이 "To remove: 1 records / Albums to be deleted: Nothing"이고 확인하면 `Nothing`이 지워진다. (설정은 Kodi 시작 때 읽으므로 설정 파일을 고치고 Kodi를 다시 시작했다. 사진 하나의 기록을 지웠다 다시 더하는 동안 등록 사진 수는 10112 ↔ 10111.) Q15f ①의 `Trip`은 표준 앨범 관리자가 아니라 복사본 DB에 직접 넣었다(표준 앨범 만들기는 다른 행이 다룬다).
- **사용자 확인 (2026-12-02)**: Q15c ② "괄호 짝이 맞지 않습니다.", ③ "개수 제한은 1부터 10,000까지의 숫자여야 합니다.", ④ 이름이 이미 있다는 알림(대소문자만 달라도 걸림), ⑤ 앨범 이름이 서로를 참조한다는 알림(S > X > S; 어색하지 않음), ⑥ "앨범 이름을 입력하세요.", Q15d 정의가 실패하면 이유가 알림으로 뜸, Q15g와 Q15h 이상 없음. 이 문구들은 모두 이상 없다.
- **Q16a ① (사용자 스캔 뒤 Claude가 DB로 확인, 2026-12-02)**: 위치 사용을 끄고 `t2-gps`(68장)만 스캔했을 때는 그 소스의 위경도(65장)와 국가·도시(61장)만 지워지고 `Seoul`은 839→837, `Not seoul`은 9273→9275로 거의 그대로였다(`t2-gps`에는 Seoul 사진이 2장뿐; 나머지 837장은 Source `perf`에 있다). `perf`(10001장)를 재귀 스캔한 뒤에는 10112장 모두 위경도·국가·도시 열이 비었고(`location_state` 0이 10069장, 나머지 43장은 처음부터 위치가 없던 작은 Source의 2) `Seoul`은 0, `Not seoul`은 10112다. 스캔은 스캔한 Source의 기록만 고친다.
- **컨텍스트 메뉴 라벨의 언어**: Kodi 언어를 바꾸면(ko_kr → en_gb) 컨텍스트 메뉴의 `재귀 슬라이드쇼(PictureLib)`만 이전 언어로 남고 Kodi 자체 항목(`Add to favourites` 등)은 바뀐다. Kodi 21.3 `CContextMenuAddon::ParseMenu`(`xbmc/addons/ContextMenuAddon.cpp` 47, 90행)가 라벨을 애드온을 읽을 때 `g_localizeStrings.GetAddonString`으로 풀어 문자열로 저장하고, `CContextMenuManager`는 시작과 애드온 이벤트(`ReloadAddonItems`)에서만 다시 읽기 때문이다. Kodi를 다시 시작하면 현재 언어로 맞춰진다. 애드온이 고칠 수 있는 일이 아니다(실제 사용자가 언어를 바꾸는 일은 드물다).
- **Q16a ② (사용자 스캔 뒤 Claude가 DB로 확인, 2026-12-02)**: 위치 사용을 다시 켜고 `perf`와 `t2-gps`를 스캔하자 위경도 5167장(합계가 끈 때의 복사본과 같다), 국가·도시 5163장이 파일에서 다시 채워졌고 `Seoul`은 839(`perf` 837 + `t2-gps` 2)로 돌아왔다. 도시 이름 분포는 복사본(예전 DB)과 다르다(서로 다른 도시 96 → 57; `Asagaya-minami`·`Nakano` → `Tokyo`, `Hoboken` → `New York City`, `Paris` 신설): 현재 `media/geocode.py`(T196 승격 규칙: 10 km 안에서 인구가 10배 이상인 도시로 바꾼다)로 다시 찾은 값이기 때문이다. 확인: 저장된 도시·국가를 현재 `Geocoder.lookup`에 좌표로 다시 물으면 5167장 중 5163장이 같고 0장이 다르며 4장은 반경 50 km 안에 도시가 없다(예전 DB는 1691장이 다르다: 승격 규칙 이전에 만든 값). 좌표나 사진 이름은 출력하지 않고 개수만 비교했다.
- **Q16a ③의 즉시 쪽 (사용자 화면 확인 + Claude 확인, 2026-12-02)**: `location_geocode`만 끄자 `Albums by places` 항목이 사라지고(PRD §7.14: 국가·도시를 숨긴다), 스마트 앨범 `Seoul`·`Not seoul`은 839와 9273 그대로였다(스캔 전이라 DB의 도시 값으로 계산). DB는 그대로(위경도 5167, 국가·도시 5163). 위경도는 애드온 화면에 나오지 않고 사진 항목의 속성 `picturelib.latitude`·`picturelib.longitude`(소수 여섯째 자리)로만 나간다(`lookup/items.py` `_location`; Estuary는 이를 보이지 않는다). 지금 설정(`LocationMode.COORDINATES`)에서 GPS가 있는 사진 300장의 항목 속성을 시험 대역과 읽기 전용 DB로 만들어 보니 위도·경도 300/300, 국가·도시 0이고, 위치 끔은 0, 변환 켬은 넷 모두 300이었다(개수만 비교).
- **Q16a ③의 즉시 쪽, 실제 Kodi (사용자가 커서를 올린 GPS 사진, Claude가 읽기 전용 JSON-RPC로 확인, 2026-12-02)**: `XBMC.GetInfoLabels`로 `ListItem.Property(picturelib.latitude)`·`longitude`는 소수 여섯째 자리 숫자였고 `country`·`city`는 비어 있었다. 값은 출력하지 않고 형태만 보았다.
- **Q16a ③의 스캔 뒤 쪽 (사용자가 `perf`와 `t2-gps`를 스캔한 뒤 Claude가 DB로 확인, 2026-12-02)**: 위경도 5167장은 그대로, 국가·도시는 0장으로 지워졌다. `Seoul`은 0, `Not seoul`은 10112. 위치 처리 상태는 `perf`·`t2-gps`의 10069장이 1(좌표만)이고 스캔하지 않은 작은 Source의 43장은 처음부터 위치가 없는 2 그대로다.
- **Q16a ④ (사용자가 `perf`와 `t2-gps`를 스캔한 뒤 Claude가 DB로 확인, 2026-12-02)**: 국가·도시 5163장이 채워졌고 위경도 5167장은 그대로, `Seoul` 839, `Not seoul` 9273으로 ② 뒤와 같다. 위치 처리 상태는 10112장 모두 2. 파일을 다시 열지 않았다는 증거: (1) 코드 경로: 상태 1(좌표만)이던 기록이 상태 2(좌표와 장소)가 되고 파일 수정 시각·경로가 같으면 `scan._needs_place_only` → `_place_write`가 저장된 좌표로 국가·도시를 구해 쓴다(파일을 읽지 않는다); 사용자 DB에서 상태 1이던 10069장이 모두 2가 되었다. (2) 라이브러리 DB의 `write_job` 표가 스캔 쓰기 단계의 시작·끝 시각을 남긴다(Kodi 로그는 일반 수준이라 스캔 줄이 없다): `perf` 스캔은 ① 위치 끄기 5초(14:12:52), ② 켜기(파일 읽음) 5초(14:19:57), ③ 변환 끄기 4초(14:34:09), ④ 변환 켜기 2초(14:36:34). `t2-gps`는 0~1초라 구별되지 않는다. 사용자가 느낀 "거의 같은 시간"은 스캔 시간의 대부분이 이 쓰기 단계가 아니라 폴더 목록과 유효성 단계(변환 설정과 무관)이기 때문이다.
- **Q16a 전체 통과 (2026-12-02)**: ①②③④ 모두 이상 없다. Tier 2(T231 = T123)는 Q15a–Q15i, Q16a를 마쳤다.

## R15. 오래 걸리는 작업의 UI

- **Decision**: 사용자가 실행한 스캔·정리·가져오기·내보내기는 그 스크립트에서 `DialogProgress`(취소 가능)로 진행한다.
  시작 시 자동 업데이트는 서비스에서 `DialogProgressBG`로 진행한다. 쓰기 대기는 R3의 "대기 중" 창으로 보인다.
- **진행률 표시**(PRD §9.2, 사용자 결정 2026-11-09):
  - 퍼센트는 항상 `update(percent, ...)`로 넘긴다. 값은 `floor(처리 수 × 100 / 전체 수)`이며, 전체가 0이면 100이다.
    100은 그 단계가 끝났을 때만 넘긴다.
  - 표시 방식은 스킨을 따른다. 문구에 숫자 퍼센트를 넣지 않는다(사용자 결정 2026-11-09).
    - 모달 창의 문구 첫 줄은 `<단계 이름>`, 둘째 줄은 `1,234 / 2,900`과 현재 폴더 이름이다. 현재 폴더는 동일성 키
      기준이라 자격 증명이 없다.
    - 백그라운드 창의 제목은 `PictureLib: <단계 이름>`, 문구는 `1,234 / 2,900`이다.
  - 전체 양을 모르는 단계는 `update(-1, ...)`로 막대를 숨기고, 확인한 건수만 문구에 쓴다.
  - 갱신은 퍼센트가 바뀌었거나 마지막 갱신 뒤 0.2초가 지났을 때만 한다.
- **작업별 단계와 퍼센트 기준**:

  | 작업 | 단계 | 퍼센트 기준 |
  |---|---|---|
  | 스캔 | 1. 폴더 확인: 대상 아래 폴더를 모두 나열하고 제외 규칙을 적용해 처리할 파일 목록을 만든다 | 없음. 확인한 폴더·파일 수 표시 |
  | | 2. 처리: 1단계 목록의 파일을 등록·갱신·건너뜀으로 처리한다 | 처리한 파일 수 / 1단계 파일 수 |
  | 정리 | 1. 유효성 검사(폴더 단위) | 확인한 폴더 수 / 등록 사진이 있는 폴더 수 |
  | | 2. 삭제(한 트랜잭션) | 삭제한 레코드 수 / 삭제 대상 수 |
  | 자동 업데이트 | 스캔 1·2단계, 이어서 정리 1·2단계 | 단계마다 위와 같다. 단계 이름에 순서를 붙인다(`1/2 스캔`, `2/2 정리`) |
  | 가져오기 | 1. 형식 검증 | 없음(빠름) |
  | | 2. 접근 확인(폴더 단위) | 확인한 폴더 수 / 파일 안 사진의 폴더 수 |
  | | 3. 병합(한 트랜잭션) | 처리한 레코드 수(사진 + 앨범) / 전체 |
  | 내보내기 | 기록 | 기록한 레코드 수(사진 + 앨범) / 전체 |

  - 스캔 1단계의 디렉토리 나열 결과를 2단계에서 그대로 쓴다. 그래서 폴더당 `Files.GetDirectory` 호출은 R5와 같이 한
    번이다. 10,000개 규모의 파일 목록을 메모리에 두는 비용은 작다.
- **Rationale**:
  - 모달 진행 창은 그리기와 취소를 계속 처리하므로 UI가 멈추지 않는다(PRD §9.2, §9.3).
  - Kodi는 퍼센트를 계산하지 않는다. 애드온이 넘긴 값을 그대로 막대에 쓴다. 20.5 소스 근거:
    - `xbmc/interfaces/legacy/Dialog.cpp`의 `DialogProgress::update`는 0–100이면 `SetPercentage`와
      `ShowProgressBar(true)`를 호출하고, 그 밖의 값이면 막대를 숨긴다.
    - `DialogProgressBG::update`는 0–100일 때만 `SetPercentage`를 호출한다.
  - 숫자 퍼센트 표시는 창마다 다르다.
    - 모달 창(`CGUIDialogProgress`, `DialogConfirm.xml`): Estuary(20.5), Arctic Fuse 2, Arctic Horizon 2 모두 progress
      control(id 20, `System.Progressbar`) 막대만 있고 숫자 라벨이 없다. 스킨의 이 선택을 존중해 막대만 보인다.
    - 백그라운드 창(`DialogExtendedProgressBar.xml`): 세 스킨 모두 progress control 32의 라벨
      (`CGUIProgressControl::GetDescription`, 정수 퍼센트)을 `$INFO[Control.GetLabel(32),: ,%]` 등으로 표시한다.
  - Kodi 비디오 스캐너도 같은 방식이다. 처리한 항목 수 / 목록 크기로 `SetPercentage`를 부른다
    (`VideoInfoScanner.cpp`).
- **취소**(2026-11-10 추가, specs-review 추가 권고 1): 모달 창의 취소는 단계마다 다음과 같이 처리한다. 백그라운드
  창(자동 업데이트)은 취소 버튼이 없다.

  | 작업 | 취소 시점 | 결과 |
  |---|---|---|
  | 스캔 | 폴더 확인 | DB 변경 없음 |
  | | 처리 | 커밋한 배치는 유지, 현재 배치는 롤백(PRD §7.3.1) |
  | 정리 | 유효성 검사 | DB 변경 없음 |
  | | 삭제 | 취소 버튼을 끈다. 한 트랜잭션이 끝날 때까지 진행 |
  | 가져오기 | 형식 검증·접근 확인 | DB 변경 없음 |
  | | 병합 | 트랜잭션 전체 롤백. 백업 파일은 남긴다 |
  | 내보내기 | 기록 | 임시 파일을 지우고 대상 파일을 만들지 않음 |

- **Tier 2 확인 필요**: Estuary에서 모달 창의 막대가 처리 건수와 함께 움직이는지. 백그라운드 창에서 스킨 퍼센트와
  문구가 겹치지 않는지(quickstart §4).

### R15 addendum (2026-11-19): 수동 라이브러리 정리 구현 (tasks T124, T127, T130의 정리 문자열)

설정의 "Clean library"(`action=clean`)를 구현했다(`library/clean.py`, `entry.py`의 `ACTIONS`에 연결). 자동 업데이트(T125, T128)와 동시성 시험(T126)은 아직이다. 구현은 tdd-agent가 복사본에서 하고 게이트 네 가지를 통과한 뒤 저장소에 반영했다(3029 passed, 시험 44개 추가).
- **흐름.** `clean_library()`가 `run_write_job("clean", ...)` 하나를 실행하고 그 안에서 ① 모달 진행 창 "유효성 검사"(확인한 폴더 / 폴더 수, 취소 가능, 아무것도 쓰지 않음) → 창을 닫고 ② 삭제할 것이 없으면 안내만(열 수 없는 Source가 있으면 그 안내를 먼저), 있으면 `ui.yes_no`(자동으로 닫히지 않고 기본이 "아니요") → ③ 승인하면 백그라운드 진행 창 "삭제"(`DialogProgressBG`, 제목 "PictureLib: 삭제", 본문은 삭제한 레코드 / 대상 숫자만, 취소 단추 없음) 안에서 한 트랜잭션으로 삭제하고 같은 트랜잭션에서 작업을 `succeeded`로 끝낸다(R3). 작업이 끝난 뒤 레코드가 지워졌을 때만 `PictureLib.LibraryVersion`을 한 번 바꾸고 "정리했습니다. N레코드를 삭제했습니다" 알림을 보인다.
  함수와 자료형: `plan_clean(conn, progress) -> CleanPlan | None`(취소하면 `None`), `apply_clean(job, plan, progress) -> int`, `CleanPlan(invalid, orphaned, empty_root, unreachable_sources, empty_root_sources, dry_run)`(`dry_run`은 `deletion.DeletionPlan`이라 영향받는 앨범과 함께 삭제될 앨범은 그 안에 있다, tasks 원문의 `affected_albums`·`albums_to_delete` 필드 대신). 요약은 `deletion.format_summary`에 정리 전용 줄(Kodi에서 지워진 Source 소속 레코드 수, 빈 루트 경고, 접근할 수 없어 검사하지 않은 Source)을 더한다. 문자열은 30400–30410(영어·한국어).
- **판정(PRD §7.4.1).** 현재 Source마다 등록 사진이 있는 폴더를 한 번씩 `Files.GetDirectory`로 나열한다. 루트를 열 수 없으면 그 Source는 판정하지 않고, 루트가 아무 항목도 나열하지 않으면 빈 루트다. 그 밖에는 저장된 파일 이름이 그 폴더 목록의 파일이 아니면 무효 레코드다(§7.9 최종 단계 검사와 같은 규칙, 이름 비교와 자격 증명 처리를 같게). 소속 Source가 현재 Source가 아닌 레코드(`pictures.orphaned`)는 파일과 상관없이 대상이고 그 Source의 레코드만이다(중첩 Source에서 바깥 Source 소속 레코드는 남음). 요약은 실제 삭제를 롤백하는 모의 실행(`deletion.plan_deletion`)이라 DB는 바뀌지 않는다.
- **결정이 필요했던 지점(사용자 결정 2026-11-19: 1과 2는 구현대로 수용, 3은 `DialogProgressBG`로 바꿈).**
  1. **빈 루트의 대화 흐름.** PRD는 "경고 후 사용자의 동의를 얻어 삭제"라고만 한다. 확인 창 하나에 경고 줄("경고: 다음 Source가 비어 있습니다. 마운트되지 않았을 수 있습니다. 이 Source의 N레코드도 삭제 대상에 포함됩니다: ...")을 넣고 "예"를 동의로 본다. 대가: 빈 루트 레코드를 남기고 나머지만 지울 수는 없다(마운트한 뒤 다시 하거나 전체를 거부). 대안은 경고만 담은 두 번째 질문을 따로 두는 것이다.
  2. **루트는 열리는데 하위 폴더를 나열할 수 없을 때.** §7.9 규칙대로 그 폴더에는 파일이 없는 것으로 보아 레코드를 무효로 친다. 지운 폴더가 정리되는 장점이 있으나 한 하위 폴더의 권한 오류도 그 레코드를 삭제 대상으로 만든다(요약에는 레코드 수가 보이고 파일은 건드리지 않으며 다시 스캔하면 돌아온다). 대안은 부모 목록에서 폴더 이름이 있는지 확인하는 것이다.
  3. **삭제 단계의 취소 단추.** 연구 R15 표는 "삭제 단계에서는 취소 버튼이 꺼짐"이라 했으나 Kodi의 파이썬 `DialogProgress`에는 단추를 끄거나 숨기는 방법이 없다(`xbmc/interfaces/legacy/Dialog.cpp`의 20.5-Nexus를 읽고 21.3-Omega를 grep: 메서드는 `create`, `update`, `close`, `iscanceled`뿐). 그래서 모달 창으로 보이면 단추가 보이지만 눌러도 삭제는 계속된다. **결정(사용자, 2026-11-19): 삭제 단계를 단추가 없는 `DialogProgressBG`로 보인다**(화면 모서리의 백그라운드 창, 제목 "PictureLib: 삭제", 본문은 숫자뿐이라 폴더 이름은 없다). 유효성 검사 단계는 그대로 취소할 수 있는 모달 창이다. 시험: `test_deletion_stage_has_no_cancel_button`(두 창의 종류), 삭제 진행 숫자 시험과 커밋 뒤 실패 시험은 백그라운드 창 기준으로 바꿨다(옛 "삭제 중 취소해도 멈추지 않는다" 시험은 취소할 수 없어 없앴다).
  4. **삭제 진행은 거칠다.** 시작할 때 0 / N, 커밋 뒤 N / N이다(한 트랜잭션이라 중간에 멈출 수 없다). 배치마다 올리려면 `deletion.delete`와 `pictures.delete_pictures`에 콜백이 필요하다.
  5. **폴더 수는** (Source, 폴더) 쌍마다 센다. 중첩 Source에서는 한 폴더가 소유 Source마다 한 번씩 세어지지만 나열은 한 번이다.
  6. **유효성 검사 중 취소**는 조용히 끝난다(알림 없음, 거부와 같음). 삭제할 것이 없으면 "정리할 레코드가 없습니다." 안내를 보인다.
  7. **스마트 앨범의 연쇄 삭제**는 아직 시험할 수 없다(T119 미구현). 정리는 기존 삭제 뒤 훅을 쓰므로 T119가 `library.albums._delete_empty_albums`를 넓히면 요약에 스마트 앨범도 나온다.
  8. **T128(자동 업데이트)을 위한 메모.** `plan_clean`과 `background_progress()`를 재사용할 수 있으나 `dry_run`에 빈 루트 레코드가 들어 있다. 자동 업데이트는 빈 루트를 건너뛰어야 하므로 `empty_root`를 대상에서 빼는 것만으로는 부족하고 `dry_run`을 다시 계획해야 한다(또는 인자를 둔다).
  9. **커밋 뒤의 실패**(예: 진행 창이 실패)는 데이터가 이미 커밋되고 작업이 `succeeded`로 남지만(R3), `run_write_job`이 `None`을 돌려주므로 버전 변경과 결과 알림이 빠진다. 드문 경우다.
- **그 밖의 변경.** `entry.Action`의 반환 형식을 `None`에서 `object`로 넓혔다(`clean_library()`가 `int | None`을 돌려주며, 호출하는 쪽은 결과를 쓰지 않는다).
- **시험(44개).** `tests/integration/test_clean.py` 39개(무효·고아·중첩 Source·열 수 없는 Source·빈 루트·요약 내용(레코드 단위, 줄어드는 표준 앨범, 설정이 켜졌을 때만 연쇄 삭제될 앨범)·요약만으로 DB가 안 바뀜·거부·한 트랜잭션·롤백·한 `clean` 작업 안에서 확인 중 다른 쓰기가 대기·원본 불변·취소와 진행 숫자), `test_entry.py`의 `clean` 행동 1개, `test_strings.py`의 한국어 레코드 단위 검사 확대. 변이 22개를 실제로 넣어 모두 시험이 잡았다(미결 변이 하나는 변이 자체가 잘못이어서 고쳐 다시 잡힘). `clean.py`의 줄·분기 커버리지 100%. 새 Kodi API 이름은 없다(`kodi_api.json` 그대로).
- **실제 Kodi에서만 알 수 있는 것(Q17–Q19).** `Files.GetDirectory`가 꺼진 SMB 공유에 빈 목록이 아니라 오류를 돌려주는지(빈 목록이면 "빈 루트" 경고가 나와 안전하지만 안내가 틀림), 비어 있는 로컬 폴더에 성공과 빈 목록을 돌려주는지, 지운 하위 폴더에 오류를 돌려주는지. 긴 요약이 Estuary의 예/아니요 창에서 읽히는지. (앞의 셋은 2026-11-27에 Kodi 21 소스로 읽어 확인했다: 아래 "R15 addendum (2026-11-27)". 기기에서의 확인은 T131이다.)

### R15 addendum (2026-11-27): 자동 업데이트 구현과 Kodi 소스 확인 (tasks T125, T126, T128, T129, T130)

사용자 결정(2026-11-27): 자동 업데이트를 먼저 구현하고 quickstart Q17–Q21은 그 뒤에 한 번에 확인한다. 구현은 tdd-agent 둘이 별도 복사본에서 나란히 했다(자동 업데이트 T125·T128·T130, 동시성 시험 T126·T129). 둘 다 게이트 4종을 통과한 뒤 저장소에 합쳤고 4262개가 통과한다(4210 + 45 + 7).

**Kodi 소스로 확인한 것(21 Omega, 2026-11-27).** 위 addendum이 "실제 Kodi에서만 알 수 있는 것"으로 남긴 세 가지를 소스로 읽었다(Nexus 20.x는 읽지 않았다).

- `Files.GetDirectory`(`xbmc/interfaces/json-rpc/FileOperations.cpp`): `CDirectory::GetDirectory`가 `false`이면 `InvalidParams` 오류를 돌려주고, 폴더가 비어 있어도 열리면 성공과 빈 `files`를 돌려준다.
- SMB(`xbmc/platform/posix/filesystem/SMBDirectory.cpp`의 `CSMBDirectory::GetDirectory`): `smbc_opendir`가 실패하면 모두 `false`다. 서버를 찾지 못함·시간 초과(`ETIMEDOUT`, `EHOSTUNREACH`, `ECONNREFUSED`, `ENETUNREACH`), 없는 공유·폴더(`ENOENT`, `ENODEV`, `ENOTDIR`), 접근 거부(`EACCES`, `EPERM`)가 같다. 비밀번호 입력은 `DIR_FLAG_ALLOW_PROMPT`일 때만이고 오류 창도 그때만이다. 열리는데 항목이 없으면 `true`와 빈 목록이다.
- 로컬(`xbmc/platform/posix/filesystem/PosixDirectory.cpp`): `opendir` 실패(지운 폴더, 권한)는 `false`, 비어 있으면 `true`와 빈 목록이다.
- `CDirectory::GetDirectory`(`xbmc/filesystem/Directory.cpp`): 실패하면 `GetDirectory - Error getting <url>`을 남기고 `false`다. 인증 재시도는 처리 스레드이고 `ProcessRequirements()`가 참일 때만이다.
- 결론: 꺼진 SMB 공유와 지운 하위 폴더는 오류(`jsonrpc.DirectoryUnavailable`), 마운트되지 않아 빈 폴더로 열리는 Source는 성공과 빈 목록(빈 루트)이고 비밀번호 창은 뜨지 않는다. `library/clean.py`의 가정과 같다. 소스로 알 수 없는 것은 서버가 꺼졌을 때 시간 초과가 얼마나 걸리는지와 Estuary에서 긴 요약이 읽히는지다(T131).

**자동 업데이트(T128).** `library/autoupdate.py`의 `run()`을 `entry.run_service`가 메뉴 속성을 게시한 뒤, 종료를 기다리기 전에 한 번 부른다(PRD에 지연이 없어 지연은 두지 않았다).

- 설정 "시작 시 라이브러리 자동 업데이트"(기본 꺼짐)가 꺼져 있으면 아무것도 하지 않는다(라이브러리를 열지도, 로그를 남기지도 않는다).
- 켜져 있으면 진행 창 하나(`DialogProgressBG`)가 두 부분과 확인 질문 동안 열려 있다. 제목은 `PictureLib: <부분> — <단계>`이고 문구에 퍼센트 숫자는 없다.

  | 부분 | 단계 | 막대 |
  |---|---|---|
  | `1/2 스캔` | 폴더 확인 | 없음(`-1`) |
  | | 처리 | 0–100(파일) |
  | `2/2 정리` | 유효성 검사 | 0–100(폴더) |
  | | 삭제 | 0–100(레코드) |

- 1/2: 모든 Source 루트를 접근 경로(자격 증명 포함, 화면과 로그에는 나오지 않는다)로 `scan.scan(..., notify=False)` 한 번에 스캔한다. Source가 없으면 건너뛰고 정리는 한다(지워진 Source 소속 레코드). 결과가 없으면(대기 중 취소, 실패, Kodi 종료) 정리 없이 멈춘다.
- 2/2: `auto_update` 쓰기 작업 하나 안에서 `plan_clean(delete_empty_roots=False)` → (설정 "자동 업데이트 시 삭제 전 확인", 기본 켜짐이면) 수동 정리와 같은 질문·요약(`clean.confirm`) → `apply_clean`. 질문은 60초 뒤 스스로 닫힌다(`autoclose`, R3 6번). "아니요"·시간 초과·창 실패는 아무것도 삭제하지 않고 상태도 저장하지 않아 다음 시작에 다시 묻는다.
- 빈 루트: 그 Source의 레코드는 계획과 모의 실행에서 빠진다(경고 줄도 동의 질문도 없다). 삭제할 것이 그것뿐이면 질문도 없다. 다른 Source의 무효·고아 레코드는 같은 실행에서 삭제한다. 열 수 없는 Source는 판정하지 않고 별도 알림도 없다(스캔이 실패 건수에 센다).
- 끝: 알림 하나(스캔의 추가·갱신 파일 수, 실패 건수, 삭제한 레코드 수)를 끝까지 간 모든 실행에서 보이고(변경이 없어도), 빈 루트 Source가 있으면 그 알림을 따로 시작마다 보인다. (2026-11-28에 바뀜: 0인 건수는 쓰지 않고 모두 0이면 `변경 없음`, 문구와 표시 시간은 아래 addendum 2026-11-28.)
- 로그(info, 접두 `auto update:`)는 Tier 2의 판정 근거다: `start, N sources` / `scan added … files, updated … files, excluded … files, failed … items` 또는 `no source to scan` / `clean found I invalid and O orphaned records, E empty-root and U unreachable sources` / `nothing to delete` 또는 `asked before deleting N records, answer yes|no` 또는 `deleting N records without asking` / `deleted N records` / `end` 또는 `stopped, …`. 빈 루트 수 E는 Source 수다(이 계획에는 빈 루트 레코드가 없다).
- 오류: `entry._update_library`가 라이브러리를 열 수 없으면 다른 진입점처럼 안내하고, 그 밖의 예외는 로그에 남기고 삼킨다. 서비스는 언제나 종료 대기에 이른다.
- 바뀐 기존 코드: `clean.plan_clean`의 `delete_empty_roots`(위 addendum 8의 메모), `clean.confirm`(수동·자동 정리가 같은 질문과 요약), `scan.scan`의 `notify`, `ui.Progress.part`(백그라운드 창 제목에만 쓰이고 모달 창은 그대로), `ui.Progress.shows_notes`. 문자열은 30411–30415다.

**결정이 필요했거나 알아 둘 점.**

1. **네트워크 안내를 쓰지 않고 쓴 것으로 치던 결함(고침).** PRD §9.2는 스캔의 네트워크 안내를 모달 창의 첫 줄에만 넣고 백그라운드 창(자동 업데이트)에는 넣지 않는다. 처음 구현은 보이지도 않는 안내의 세션당 한 번을 써 버려(`scan._note_network`가 먼저 가져감) 같은 세션의 수동 스캔에서도 안내가 안 보였다(에이전트가 발견). `Progress.shows_notes`(모달만 참)를 확인한 뒤에 가져가도록 고쳤다. 시험 `test_automatic_update_leaves_the_notice_for_the_first_manual_scan`.
2. **확인 창을 못 띄울 때.** `yesno`가 예외를 내면 `auto_update` 작업이 실패로 끝난다. 아무것도 삭제하지 않고(PRD §7.4.3) 작업 실행기의 "자동 업데이트 실패" 오류 창이 뜬다. 별도 처리는 두지 않았다.
3. **중첩 Source의 안쪽이 마운트되지 않은 빈 폴더일 때(2026-11-28 사용자 결정: 지금 동작을 유지한다, 아래 addendum 2026-11-28).** 안쪽 Source의 레코드는 보호되지만, 같은 파일의 바깥 Source 소속 레코드는 바깥 목록에 없으므로 무효로 삭제 대상이 된다. 수동 정리도 같은 기존 동작이다. PRD §7.4.1의 "그 Source의 삭제를 건너뛴다"가 바깥 Source의 같은 파일에까지 미치는지는 정해져 있지 않다. 삭제 전 확인이 켜져 있으면 요약에 레코드 수가 보인다.
4. **종료(2026-11-28에 고침: 아래 addendum의 "종료 결함 세 가지").** 이 항목을 쓸 때 스캔·정리 코드는 Kodi의 종료를 따로 보지 않았다. 종료 때 Kodi가 서비스를 멈추면(`SystemExit`) 작업 행은 `running`으로 남고 같은 세션의 다음 작업이 `failed`로, 다음 세션의 첫 작업이 `discarded`로 바꾼다(PRD §7.1, T126 시험).
5. **수동 스캔 중에는 앨범 관리자를 못 연다(추정).** 수동 스캔의 진행 창 `DialogProgress`는 모달 대화상자라 그동안 다른 창에 입력이 가지 않는 것으로 본다(Kodi의 `CGUIDialog` 기본이 모달). 그래서 quickstart Q20의 "스캔 진행 중 앨범 저장"은 모달이 아닌 백그라운드 창을 쓰는 자동 업데이트의 스캔 중에 해야 한다. Tier 2에서 확인한다.

**시험.** `tests/integration/test_autoupdate.py` 31개, `test_entry.py` 4개, `test_clean.py` 2개, `test_scan.py` 1개, `test_kodi_adapters.py` 5개, `test_network_notice.py` 1개, `test_strings.py` 1개로 모두 45개다. 변이는 브리프의 (a)–(j)를 동치 둘을 빼고 모두 시험이 잡았고 11종을 더 넣어 모두 잡았다. 동치 변이: 스캔 대상을 동일성 키 루트로 바꿈(스캔이 어차피 소유 루트의 접근 경로로 나열하며, 자격 증명 시험이 접근 경로가 끝까지 쓰이는 것을 보인다), 성공했을 때 계획 건수를 알림에 씀(한 작업 안에서는 삭제 건수와 같다).

**동시성 시험(T126, T129).** 기존 시험(`test_write_jobs.py` 31개, `test_writer.py` 38개, `test_ui_standard_manager.py`, `test_scan.py`)을 네 항목에 맞춰 보니 모두 작은 대역 작업이나 큐 수준에서만 증명되어 있었다(실제 스캔과 실제 앨범 저장을 함께 쓰는 시험이 없었다). 그래서 실제 `library.scan`, 앨범 관리자 창의 OK가 부르는 실제 저장, 실제 `default.py` 조회를 잇는 시험 7개를 `tests/integration/test_concurrency.py`에 더했다(tasks T126에 목록). 모두 처음부터 통과했고(이미 있는 동작의 특성화 시험) 각 시험에 변이를 넣어 실패하는 것을 확인했다. T129는 결함이 없어 바꾼 코드가 없다. 한계: `finally`를 건너뛰는 진짜 `kill`과 30초 하트비트 만료는 한 프로세스 안에서 흉내 낼 수 없어서 '하트비트 없음' 가지로 대신했다(30초 가지는 기존 대역 시험이 보인다). 진짜 `kill`은 Q21이 본다.

### R15 addendum (2026-11-28): Tier 2 결과(Q17–Q21, SMB), 종료 결함 수정, 알림 결정 (tasks T131)

사용자(2026-11-27·28, 개발 PC Kodi 21.3·Estuary·한국어)가 화면을 보고 확인했고 나는 `kodi.log`·DB·JSON-RPC로 같은 것을 확인했다. 합성 데이터만 썼다(사용자 사진은 쓰지 않았다). 프로필은 둘이다. `tier2-us6`은 합성 트리 a(2,999장)·b(12장)와 20만·10만 장 규모 트리를 Source로 둔 것이고, `tier2-smb`는 꺼진 SMB Source 둘(사용자 LAN의 쓰이지 않는 주소 `…250`의 `photos`, 응답 없는 문서용 주소 `192.0.2.1`의 `pics`)과 로컬 Source 둘(300장, 빈 폴더 12레코드)이다. SMB 레코드는 Kodi 대역(`tests/fakes`)으로 스캔해 DB에 넣었다(꺼진 서버라 실제 Kodi로는 스캔할 수 없다). 사용자의 서버·방화벽·프로필은 건드리지 않았다.

**결과.**

| 항목 | 결과 | 근거 |
|---|---|---|
| Q17 수동 정리 | 통과 | 진행 창(폴더 n / m), 요약, "아니요"는 변화 없음, "예"는 삭제와 "N레코드를 삭제했습니다" 알림 |
| Q18 SMB가 꺼진 채 시작 | 통과 | 레코드 909개 그대로(SMB 597, 로컬 300, 빈 폴더 12). 진행 창 `1/2 스캔`→`2/2 정리`가 멈춘 것처럼 보이지 않았다(사용자). 시작부터 끝까지 24초(스캔 16초, 정리 8초) |
| Q18a 자동 업데이트의 삭제 질문 | 통과 | 수동 정리와 같은 문구, 처음 포커스 "아니요", 답이 없으면 60.0초 뒤 스스로 닫히고 삭제 없음, 다음 시작에 다시 물음 |
| Q19 빈 폴더 Source | 통과 | 그 Source의 레코드는 지켜지고(질문에도 없음), 다른 Source의 무효 레코드만 질문 대상. 시작마다 알림과 로그 두 줄 |
| Q19a 수동 정리 | 통과 | SMB: 질문에 `접근할 수 없어 검사하지 않은 Source: …`가 나오고 그 레코드는 삭제 대상에 없음. 빈 폴더: `경고: 다음 Source가 비어 있습니다 …` 후 "아니요"는 909개 그대로, "예"는 빈 폴더 12레코드만 삭제(897개), SMB 597개와 로컬 300개는 그대로. 삭제할 것이 없으면 질문 없이 접근 불가 Source 알림과 "정리할 레코드가 없습니다." |
| Q20 스캔 중 앨범 저장(AC 11) | 통과 | 자동 업데이트의 스캔이 1,170번째 배치일 때 앨범 관리자의 OK → "대기 중" 창(취소 단추에 포커스, 본문 "다른 라이브러리 작업이 진행 중입니다. 그 작업이 끝나면 이 작업을 시작합니다."). 취소하면 `album_edit`가 `cancelled`이고 앨범은 그대로, 다시 OK하고 273초 기다리니 스캔이 끝난 뒤 저장 |
| Q21 강제 종료 후 재시작(FR-004) | 통과 | 스캔 중 그 프로필의 Kodi PID만 `kill -9`. 재시작 후 `integrity_check` ok, 외래 키 0건, 죽은 작업은 `discarded`, 다시 스캔하니 빠진 79,997개만 추가되어 10만 개가 되었고 중복 0 |
| R15 백그라운드 진행 창 | 통과 | 화면 모서리 창의 제목·퍼센트·건수가 겹치지 않고 퍼센트가 올라감(사용자) |

**꺼진 SMB 공유는 빈 목록이 아니라 오류로 온다(실제 Kodi 21.3).** 위 "Kodi 소스로 확인한 것"이 실제로 맞았다. Kodi는 `SMBDirectory->GetDirectory: Unable to open directory`와 `GetDirectory - Error getting …`를 남기고, JSON-RPC는 `Invalid params.`를 돌려주어 애드온은 `jsonrpc.DirectoryUnavailable`로 센다. 그래서 꺼진 SMB Source는 "빈 루트"가 아니라 "접근할 수 없는 Source"로 분류되고(`clean found 0 invalid and 0 orphaned records, 1 empty-root and 2 unreachable sources`) 스캔에는 실패 2건으로 센다. 기다린 시간은 응답이 없는 주소(패킷이 버려짐)에서 스캔 12.7초(정리에서 다시 열면 5초 안팎), 같은 LAN의 쓰이지 않는 주소(ARP 응답 없음, 꺼진 서버와 같다)에서 3.1초였다. 이 동안 화면과 JSON-RPC는 계속 응답했다. 두 곳이면 스캔 16초와 정리 8초로 시작이 24초 걸린다.

**종료 결함 세 가지(실제 Kodi에서 발견, 고침).** 자동 업데이트의 스캔 중에 Kodi를 끄니 Kodi가 2분 넘게 끝나지 않았다(`eu-stack`: 주 스레드는 서비스 스크립트의 끝을 `join`으로 기다리고, 서비스 스레드는 `Monitor.waitForAbort` 안). 로그는 `Signaling network services to stop` 뒤 스캔이 끝났고, Kodi의 abort가 Python에 닿은 뒤에도 약 32초 뒤에 `asked before deleting 1 records, answer yes`(1 ms, 아무도 답하지 않음)가 나와 레코드가 삭제됐다.

1. **종료 대기가 영원히 걸림.** `wait_for_abort`가 abort 신호가 지난 뒤에 만든 `xbmc.Monitor`는 그 신호를 보지 못한다. 인터프리터마다 Monitor 하나를 서비스 시작 때(`run_service`의 `_SettingsMonitor`) 만들어 모든 대기와 확인에 쓰도록 고쳤다(`kodi/monitor.py`).
2. **종료하며 닫힌 질문의 "예"가 동의로 처리됨.** Kodi가 창을 닫으면서 `yesno`가 사용자 입력 없이 참을 돌려줬다. `ui.yes_no`, `ui.yes_no_custom`이 종료 중에 온 답을 "아니요"/취소로 본다. 종료 중이면 자동 업데이트는 묻지도 않는다.
3. **스캔·정리가 신호 뒤에도 계속함.** `Progress.cancelled()`가 종료를 본다. 스캔은 다음 배치 경계에서(커밋한 배치는 유지), 정리는 다음 폴더에서 멈춘다. 종료 중에는 알림을 띄우지 않고 로그만 남긴다(`auto update: stopped, Kodi is shutting down`).

고친 뒤 실제 Kodi에서: 스캔 중 종료 요청 후 3.2초에 Kodi가 끝남, 삭제 질문이 열린 채 종료하면 6.7초에 끝나고 답은 "아니요"로 처리되어 레코드가 남음. 시험은 `test_autoupdate.py`, `test_concurrency.py`, `test_entry.py`, `test_clean.py`, `test_scan.py`, `test_kodi_adapters.py`, `test_network_notice.py`에 있고, 대역에는 "abort 신호는 그때 있던 Monitor에만 닿는" 선택 모드(`fakekodi.state.raise_abort()`)를 더했다.

**꺼진 SMB를 기다리는 동안 종료(실측, 2026-11-28).** 시작 3초 뒤(응답 없는 주소를 기다리는 한가운데) 종료를 요청하니 Kodi가 13.8초 만에 끝났다. 멈추지도 삭제하지도 않았고 `stopped, Kodi is shutting down`이 남았다. 진행 중인 `Files.GetDirectory`는 끊을 수 없고, Kodi의 abort는 SMB 목록이 돌아온 뒤에야 Python에 닿았다(첫 목록이 끝난 뒤 둘째 목록(3초)이 이어서 돌았고 그 뒤에 abort가 닿았다). 그래서 종료가 늦어지는 시간은 그때 남은 꺼진 서버의 대기 시간의 합이다(여기서는 13.8초). 애드온이 줄일 방법은 없다(한계로 둔다).

**알림 결정(사용자 2026-11-27·28).** 아래가 위 addendum(2026-11-27)의 "끝: 알림 하나…"와 "종료" 항목을 바꾼다.

1. **0인 항목은 생략한다. 모든 건수 알림에 적용.** `자동 업데이트 완료:` 뒤에 0이 아닌 건수만 쓴다(`추가 79997파일`, `실패 2건`, `삭제 N레코드`). 모두 0이면 `변경 없음`. 수동 스캔도 같고(`ui.notify_counts`), 스캔을 취소하면 접두 `스캔을 취소했습니다.`만 있고 `변경 없음`은 붙이지 않는다.
2. **빈 소스 알림은 짧게, 설명은 로그에.** 알림 `사진 소스(경로)가 비어 있습니다. 로그를 확인하세요.`(30415). 로그에는 빈 Source마다 경고 두 줄(30437, 30438): `사진 소스(경로)가 비어 있으나, 그 원인이 일시적으로 마운트가 안 되어 있거나 네트워크 오류일 수 있어 그 아래 있는 파일 정보를 삭제하지 않았습니다.` / `마운트나 네트워크 사정을 확인한 후, 해당 소스 아래의 사진 파일 정보를 삭제하기를 원하면 PictureLib 설정 화면에서 "라이브러리 정리" 항목을 실행하세요.` 둘째 줄의 단추 이름은 선택한 언어의 설정 문자열(30611)이다. 경로는 자격 증명 없이 쓴다.
3. **표시 시간.** 자동 업데이트의 결과 알림은 8초(Kodi 기본 5초가 짧다는 사용자 의견), 빈 소스 알림은 15초. 그 밖의 알림은 Kodi 기본 5초 그대로다(수동 스캔·정리 결과 포함).
4. **Estuary 알림의 성질(실측).** 알림은 450 px 한 줄 `fadelabel`이고 한글 21자 안팎이 넘으면 흘러간다. 창은 `time=` 값과 글이 다 흘러가는 시간 가운데 긴 쪽만큼 열려 있다(경로 42자가 든 새 빈 소스 알림은 설정 10초에서 14.8초, 15초에서 15.2초, 결과 알림은 설정 8초에서 8.3초). 알림 창이 열려 있는 동안 다음 알림이 이어 나온다. 이전의 긴 문구(약 100자)는 23초 안팎이었다. 경로가 짧으면 설정값(15초)이 하한이라 15초 안팎일 것이다(추정).

**알려진 환경 한계(사용자 수용 2026-11-28).** Estuary `DialogConfirm.xml`의 글 상자(id 9)는 높이가 165로 고정이고 이 PC의 한글 글꼴(Noto CJK를 `arial.ttf` 자리에 둠)은 줄 높이가 커서, 질문 문구가 5~6줄이 되면 마지막 줄 아래 3~5 px가 잘린다. 빈 Source 경고와 접근 불가 안내가 함께 나올 때 가장 길다. 줄이는 방법(경고 문장을 줄임)은 쓰지 않기로 했다. 글꼴이나 스킨이 다른 환경에서는 다를 수 있다.

**중첩 Source의 안쪽이 마운트되지 않은 빈 폴더일 때(사용자 결정 2026-11-28: 지금 동작을 유지한다. 코드와 PRD는 바꾸지 않는다).** 위 addendum 3번이 남긴 결정이다. 아래 예와 대안을 남겨 둔다.

- **상황(예).** 바깥 Source `/Photos`(내장 디스크)와 안쪽 Source `/Photos/Trip`(외장 USB 드라이브가 이 폴더에 마운트되고 Source로도 등록)이 있고, USB에 `a.jpg`, `b.jpg`가 있다. 스캔하면 파일마다 레코드가 둘이다(`/Photos` 소속 `Trip/a.jpg`, `/Photos/Trip` 소속 `a.jpg`). `a.jpg`를 앨범 "여행"에 넣으면 앨범은 대표 레코드(현재 Source 소속 중 내부 키가 가장 작은 것, 보통 먼저 스캔된 `/Photos` 소속)를 가리킨다.
- **USB를 꽂지 않고 Kodi를 시작하면(자동 업데이트 켬).** `/Photos/Trip`은 마운트되지 않아 빈 폴더이므로 빈 루트로 보호된다(레코드 유지, 시작 알림). `/Photos`는 루트가 정상이고 `Trip/` 폴더만 비어 있다. 바깥 Source의 목록에서는 폴더가 열리고 비어 있을 뿐이어서 마운트 실패와 구분할 수 없고, `Trip/a.jpg`·`Trip/b.jpg` 레코드는 파일이 없는 일반 무효 레코드로 삭제 대상이 된다. 수동 정리도 같다.
- **삭제 전 확인.** 기본값(켜짐)이면 질문 요약에 `삭제 대상: 2레코드`로 나오고 "아니요"로 막을 수 있다. "예"를 누르거나 확인을 끈 설정이면 삭제한다.
- **결과.** `/Photos` 소속 레코드가 삭제되면 그것을 가리키던 앨범 구성원도 삭제된다(같은 파일의 안쪽 레코드가 남아 있어도, PRD §7.4.1). "빈 앨범 자동 삭제"가 켜져 있고 앨범에 그 사진뿐이었다면 앨범도 연쇄 삭제된다. USB를 다시 꽂고 스캔하면 사진은 다시 나오지만(바깥 레코드가 다시 만들어진다) 앨범 구성원은 돌아오지 않는다.
- **검토한 대안(채택하지 않음).** (나) 자동 업데이트에서 빈 루트로 판정한 Source의 폴더 아래에 있는 바깥 Source 레코드도 삭제하지 않는다(수동 정리는 경고 후 "예"로 둘 다 삭제). 단점은 그 안쪽 폴더의 사진을 정말로 모두 지웠을 때 바깥 레코드가 자동 업데이트로는 안 지워지고 수동 정리를 거쳐야 한다는 것이다.
- **(가)를 고른 이유(사용자 2026-11-28).** ① USB나 Samba 공유를 사진 Source로 등록하면서 동시에 다른 사진 Source의 하위 폴더에 마운트하는 구성은 매우 드물 것으로 본다. ② PictureLib은 사진 파일이나 폴더를 직접 관리하지 않고 그 정보(예: 경로)를 관리한다. 레코드가 삭제되어도 사진 파일은 그대로 남으므로 정보의 정합성을 최대한 유지하는 것이 바람직하다. 접근할 수 없는 Source 아래의 레코드를 지우지 않는 것(PRD §7.4.1)이 효율성과 정합성 사이에서 사용자가 고른 최대한의 절충점이고, 그 선을 넘는 (나)는 채택하지 않았다.
- **알아 둘 점.** 이 일은 안쪽 Source가 마운트 지점(외장 드라이브, 네트워크 공유)이고 바깥 Source도 함께 등록되어 있을 때만 생긴다. 단서는 삭제 전 확인의 레코드 수와 시작 알림뿐이고, 확인을 끈 사용자에게는 경고가 없다. 앨범 구성원이 사라졌다는 보고가 나오거나 이런 구성이 흔해지면 (나)를 구현한다(`library/clean.py`의 빈 루트 처리 부분).

**남은 한계.** 수동 스캔·정리의 결과 알림은 종료 중에도 띄운다(자동 업데이트만 막았다). `run_default`와 컨텍스트 항목 진입점은 Monitor를 처음 쓸 때 만든다(서비스처럼 시작 때 만들지 않는다). 둘 다 이 시험에서 문제가 되지 않았다.

**코드와 시험.** 바뀐 코드: `library/autoupdate.py`(결과 8초, 종료 처리), `kodi/ui.py`(`notify_counts`에 `time_ms`, 종료 중 답 처리, 백그라운드 진행 창), `kodi/monitor.py`, `library/clean.py`, `library/scan.py`, `entry.py`, 문자열 30411–30415·30430–30438(30415와 30437을 위 문구로). 게이트 4종 통과, 4318개.

### R15 addendum (2026-12-05): 서비스 시작 시점과 첫 라이브러리 질문 (tasks T253)

**Kodi 21.3 소스 확인.**

- `xbmc/addons/Service.cpp` `CServiceAddonManager::OnEvent`: `Enabled`는 서비스를 시작하고, `ReInstalled`는 멈췄다 시작하고, `Disabled`·`Unload`는 멈춘다. Kodi 시작 때는 켜진 서비스 add-on을 모두 시작한다.
- `AddonManager.cpp` `LoadAddon`(설치 작업이 부른다): 꺼져 있으면 `EnableAddon`(→ `Enabled`), 아니면 `ReInstalled`. 그래서 설치·업데이트 직후 서비스가 돈다.
- `AddonDatabase.cpp` `SyncInstalled`: 새로 발견한 add-on(시스템 제외)은 꺼진 상태로 등록한다. 폴더에 직접 복사한 경우는 사용자가 켜는 순간 서비스가 돈다.
- `utils/POUtils.cpp` `GetString`은 `\n`을 줄바꿈으로 풀지만, 이 저장소의 문구는 `[CR]`을 쓴다(30416도 같다).

**결정(PRD §7.3.4).**

- 라이브러리 존재 확인은 `os.path.exists`로 한다(파일도 폴더도 만들지 않는다). 서비스에서 이보다 먼저 라이브러리를 여는 것은 없다.
- "아니요"에 빈 라이브러리를 만드는 것은 다시 묻지 않기 위한 기록이다(라이브러리는 PictureLib을 한 번 열면 어차피 생긴다).
- "예" 뒤 스캔을 취소해도 쓰기 작업이 이미 파일을 만들었으므로 다시 묻지 않는다.

**코드와 시험.** `library/first_run.py`(새 파일), `entry.py`(`_run_step`), 문자열 30416, `tests/integration/test_first_run.py`, `test_entry.py`의 서비스 시험.

**실기(Kodi 21.3, 새 시험 프로필, 합성 그림, quickstart Q25).**

- 애드온 활성화 직후와 Kodi 시작에서 질문이 뜬다. "예" 스캔, "아니오" 빈 라이브러리, 이후 재시작·껐다 켜기에 질문 없음.
- 질문이 열린 채 종료하면 Kodi는 abort를 알리고 5초를 기다린 뒤 스크립트를 끝낸다(`CPythonInvoker ... script didn't stop in 5 seconds - let's kill it`). 모달 대화 상자는 그때 닫히고 애드온은 아무것도 만들지 않는다. 종료가 그만큼 늦어질 뿐이라 그대로 둔다.
- 폴더에 직접 넣은 애드온은 Kodi가 시작할 때 "이 애드온을 사용 하습니까?"를 묻고, "예"를 누르면 애드온 설정 창부터 연다. 그 창을 "뒤로"로 닫으면 애드온은 꺼진 채다.

### R15 addendum (2026-12-05): 외부 스케줄러용 `action=update` (tasks T254)

- `autoupdate.run()`은 설정 검사만 하고 `autoupdate.update()`를 부른다. 스크립트 동작 `update`는 `update()`를 바로 부른다.
- **종료 신호.** `RunScript`로 시작한 인터프리터에는 첫 대기·확인 전까지 Monitor가 없고, Kodi는 그때 있는 Monitor에만 abort를 알린다. 스캔의 첫 단계 창이 뜬 직후 보낸 abort는 놓쳐서 삭제까지 진행했다(시험으로 재현). `update()`의 첫 줄에서 `monitor.ensure()`로 만든다. 서비스는 이미 시작 때 만든다.
- `clean`, `export`, `import` 동작도 첫 확인 때 Monitor를 만든다. 설정 창에서 사용자가 시작하는 동작이라 그대로 둔다.

### R15 addendum (2026-12-06): `action=update`의 `confirm` 인자 (tasks T256)

- Kodi 21.3 `CUtil::SplitParams`(`xbmc/Util.cpp`)는 따옴표 없는 스크립트 인자의 앞뒤 공백을 버린다. `action=update, confirm=false`는 `confirm=false`로 온다. `=` 양옆의 공백은 남는다: `confirm = false`의 키는 `confirm `이라 인자가 없는 것과 같고(설정을 따른다) 경고도 없다.
- 인자 해석은 `entry.py`, 우선 적용은 `autoupdate.update(confirm)`. 서비스의 시작 시 업데이트는 인자가 없어 설정을 따른다.

## R16. 백업

- **Decision**: 마이그레이션과 가져오기 직전에 `sqlite3.Connection.backup`으로
  `addon_data/backups/MyPictures-<YYYYMMDD-HHMMSS>-<이유>.db`를 만들고 최근 3개만 남긴다. 실패하면 작업을 시작하지 않는다.
- **마이그레이션 부트스트랩**(2026-11-10 추가, specs-review H-06): 플러그인·스크립트·서비스가 동시에 옛 DB(또는 새 DB)를
  열어도 한 실행자만 백업·마이그레이션한다. `write_job` 대기열에 의존하지 않는다.
  1. 연결을 열고 `user_version`을 읽는다. 최신이면 끝. 최신보다 크면 열지 않는다(다운그레이드).
  2. 낮으면 `BEGIN IMMEDIATE`로 쓰기 잠금을 얻는다. `busy_timeout` 때문에 실패하면 1초 뒤 다시 시도하며, 최대
     60초까지 기다린다. 그래도 못 얻으면 "DB 사용 중"으로 알리고 열지 않는다.
  3. 잠금을 얻은 뒤 `user_version`을 **다시 읽는다**. 그사이 다른 실행자가 끝냈으면 롤백하고 끝.
  4. 아직 낮으면 잠금을 쥔 채 별도 읽기 연결로 백업한다(WAL이라 읽기 연결은 막히지 않는다). 백업이 실패하면 롤백하고
     열지 않는다.
  5. 같은 트랜잭션에서 버전별 마이그레이션 함수를 실행하고 `user_version`을 갱신한 뒤 커밋한다. 버전 0(새 DB)의
     생성도 같은 절차다(백업은 건너뜀).
  - `write_job.kind`에서 `migrate`를 뺀다.
- **Rationale**: 온라인 백업 API는 WAL 상태에서도 일관된 사본을 만든다.

### R16 addendum (2026-12-03): Phase 11 사전 점검과 가져오기·내보내기 결정

구현 전에 [export-format.md](contracts/export-format.md)를 현재 코드와 대조했다(기준선: 게이트 네 가지 통과, 6441 passed).
세부 규칙은 계약과 PRD §7.13에 있고, 여기에는 근거를 남긴다.

- **계약이 코드와 어긋난 곳**: `file_mtime` 예시가 현지 시각이었으나 DB 저장값은 UTC다(T194). `schema_version` 예시 1은
  현재 2다. "모르는 필드 무시"는 스마트 `query`의 엄격한 해석(`domain/smart.py`)과 달랐다.
- **`location_state`를 형식에 추가(필수), `format_version`은 1**: DB에서 필수 값인데 형식에 없었다. 위치 칸이 비어 있어도
  "GPS 없음"(상태 2)과 "위치를 저장하지 않음"(상태 0)은 다음 스캔의 처리가 다르다. 내보내기가 아직 구현·배포되지 않아 옛 v1
  파일이 없으므로 버전을 올리지 않는다.
- **내보내기는 DB 값 그대로**: 가져오기가 낮은 쪽 규칙으로 현재 설정에 맞춘다. 알고 받아들인 결과: 위치를 끈 뒤 다시
  처리하기 전의 내보내기 파일에는 위치가 남는다.
- **빈 앨범은 만들고 가져오기에서 지우지 않음**: 연쇄 삭제는 레코드 삭제(정리, 자동 업데이트, "PictureLib에서 삭제"),
  앨범 삭제, 빈 앨범을 저장하는 관리자 저장에서 돌며 그때 비어 있는 모든 사용자 앨범을 지운다. 스캔은 돌리지 않는다. 남은
  주의점: 스마트 앨범이 `album` 조건으로 참조하는 빈 앨범이 지워지면 그 조건도 빠지고, 다시 가져와도 같은 공개 ID의 스마트
  앨범은 기존 정의를 유지하므로 돌아오지 않는다(그 스마트 앨범을 지우고 가져와야 한다).
- **다시 가져오기의 순서**: Source가 빠진 채 가져온 뒤 다시 가져오면, 일부만 채워진 표준 앨범의 나머지 구성원은 뒤에 붙는다
  (PRD §7.13 충돌 표).
- **제외 규칙은 적용하지 않음**: 내보낸 뒤 "삭제하고 스캔 제외"한 사진은 그 파일을 가져오면 다시 등록된다.
- **결과는 OK 대화상자 하나(사용자 결정)**: 내보내기와 가져오기 모두 끝에 대화상자를 띄우고 결과 알림은 따로 두지 않는다.
  둘째 줄은 이유와 상관없이 건너뛴 항목을 모두 세고 로그를 가리킨다(사용자가 문구를 정함). 이유별 건수와 추가할 Source
  루트는 미리보기와 로그에 둔다. 영어 문구만 `(s)`를 붙인다.
- **내보내기 구현(T132, T135)**: `transfer/export.py`가 읽기 트랜잭션 하나에서 읽어 `vfs.write_text_atomic`에 레코드 단위
  조각으로 넘긴다. 시험 30건을 더해 6471 passed. Tier 2 확인 필요: `xbmcvfs.File.write`를 레코드마다 한 번 부르므로 SMB
  폴더로 큰 라이브러리를 내보내면 느릴 수 있다. T139에서 재고, 느리면 조각을 모아서 쓴다.
- **가져오기 구현(T133, T136)**: `transfer/importer.py`. 시험 175건을 더해 6646 passed. 검토에서 고친 것 셋:
  - 병합과 미리보기의 트랜잭션은 시작할 때 쓰기 잠금을 잡는다. 지연 트랜잭션이면 바뀔 것이 없는 레코드를 읽는 동안 다른
    인터프리터가 작업을 대기열에 넣었을 때 첫 쓰기가 바로 "database is locked"로 실패했다(시험으로 재현). 삭제와 앨범
    저장도 읽은 뒤 쓰는 지연 트랜잭션이지만 읽는 구간이 짧고, 재현해 보지 않았다.
  - (0,0) 좌표는 값 없음으로 본다(data-model §5).
  - `system.*`를 가리키는 표준 앨범 구성원은 파일을 거부하지 않고 빼고 센다.
- **계약이 말하지 않은 곳의 구현 선택**: BOM 허용. `NaN`·`Infinity`·짝 없는 서로게이트·너무 깊은 JSON은 "내보내기
  파일이 아님". 순환이라 뺀 것은 빠진 구성원·조건에 함께 센다. 현재 Source 루트는 검증 때 한 번 읽어 미리보기와 병합에
  쓴다. 기존 레코드의 위치 보완은 계약 표대로 파일의 상태를 보지 않는다.
- **화면과 문자열(T134, T137, T138)**: `ui/transfer.py`, 여러 줄 대화상자용 `kodi/ui.ok_lines`, 문자열 30504–30521.
  6715 passed. 백업 실패는 작업을 `failed`로 끝내고 승인한 문구만 대화상자로 보인다(실패 대화상자의 틀에 넣으면 마침표가
  겹친다). 검증 중의 다른 오류(읽을 수 없는 `sources.xml` 등)는 FR-052 실패로 보이고 로그에 남는다. 탐색 창 제목은
  "내보낼 폴더", "가져올 파일"이다. Tier 2에서만 확인할 것: Estuary에서 여러 줄 확인 창·결과 창의 줄바꿈과 잘림,
  확인 창의 기본 포커스 "아니요", `.json` 필터, 탐색 창에 보이는 폴더.

### R16 addendum (2026-12-03): Tier 2 결과(Q22–Q24, tasks T139)

- **방법**: 개발 PC의 Kodi 21.3. `tier2-ui`를 복사한 시험 프로필 `tier2-claude`(한국어, JSON-RPC 9090, 이벤트 서버 9800)를
  창 모드로 띄우고 Claude가 조작했다. 사진은 합성 세트(10,001장)와 그 일부를 복사한 작은 Source 둘(16장, 8장)이다. 앨범
  넷(표준 둘, 스마트 둘)은 저장소 함수로 만들었다. 대화상자 글과 진행 창은 JSON-RPC 정보 라벨로 읽었고, 화면 모양은 읽지
  못한다.
- **Q22 통과**: 내보내기 "기록 n / 10,029", 약 1초(로컬 SSD), "10025 레코드, 4 앨범을 내보냈습니다." 파일 4.1 MB, `//…@`
  없음. 애드온 데이터를 치우고 가져오기: "접근 확인 폴더 n / 129개", "병합 n / 10,029", 확인 창 "추가: 10025 레코드, 4 앨범
  / 가져올까요?"(기본 포커스 "아니오", 약 3.7초 뒤), 결과 "10025 레코드, 4 앨범을 가져왔습니다." 가져오기 전 백업 생성.
  복원한 DB의 사진·앨범·포스터·구성원 순서·스마트 조건이 삭제 전과 모두 같다.
- **Q23 통과**: 8장짜리 Source를 지우고 빈 데이터에 가져오기: 확인 창에 "사진 소스 없음 8", "빠지는 구성원·조건 3", 등록할
  경로. 결과 "10017 레코드, 4 앨범", "8 레코드, 0 앨범은 건너뜀", "빈 앨범 2개 … 서울만, 서울 모음"과 안내 줄, 로그에 같은
  내용. 빈 앨범은 지워지지 않았다. Source를 다시 등록하고 가져오기: "추가 8 / 갱신 1 앨범 / 건너뜀 10017 레코드, 3 앨범",
  구성원 순서와 포스터가 원본과 같다.
- **Q24 통과**: `user_version`을 99로 올린 DB. 앨범 목록·가져오기·내보내기 모두 알림이 뜨고 로그는 `cannot open the
  library: DowngradeError`, 파일 해시 불변. 자동 업데이트가 꺼져 있으면 Kodi 시작만으로는 알림이 없다.
- **관찰**: Estuary의 확인·결과 창 본문은 165 px라 긴 글은 두 페이지가 되고 4초 뒤부터 자동 스크롤된다(`DialogConfirm.xml`).
  Q23의 첫 결과 창이 두 페이지였다. 눈으로 보는 확인은 남았다.
- **SMB 내보내기 첫 시도**: 로그인한 계정에 쓰기 권한이 없는 공유였다. 0.5초 만에 FR-052 실패 대화상자(`내보내기 실패:
  cannot write smb://…tmp. 다시 시도하세요.`)가 뜨고, Kodi 로그는 `SMBFile->Open: Unable to open file … Permission denied`,
  애드온 로그는 오류 한 줄(자격 증명 없음)이다. 파일 열기가 실패했으므로 임시 파일도 생기지 않았다.
- **SMB 내보내기(권한 수정 뒤) 통과, 그러나 느림**: 레코드 10,025개(4.1 MB)에 13.7초(로컬 약 1초). 같은 크기를 같은 공유에
  `xbmcvfs`로 한 번에 쓰면 0.07–0.08초, 64 KiB씩 쓰면 0.12초(2회씩). 시간의 대부분은 레코드마다 부르는 `write`다. 그래서
  `kodi/vfs`에서 약 64 KiB씩 모아 쓴다.
- **눈 확인(사용자, 2026-12-03)**: 결과 창과 쓰기 실패 창은 통과. 확인창 3·4행을 사용자가 바꿨다. 3행은 건너뛰는 레코드·앨범
  수 뒤에 1 이상인 이유만, 4행은 구성원·조건이 빠지는 **앨범** 수다(가져오기 보고서에 `albums_with_left_out` 추가).
  6726 passed.
- **확인창·결과창 bullet 배치(사용자, 2026-12-03)**: 두 창을 AGENTS.md의 bullet level 표기로 바꿨다. 제목(첫 줄)은
  level 2(`■`), 나머지 줄은 level 3(`•`)이다. 사용자가 실물로 확인하고 통과시켰다. 게이트 6730 passed.
- **글꼴(Kodi 21.3, 한국어, Estuary, 글꼴셋 Arial)**: 시험 프로필은 `~/.kodi/media/Fonts/arial.ttf`를 NotoSansCJKkr로
  덮어쓰고 있었다. `▌`, `■`, `•`, `▪`는 NotoSansCJKkr와 Estuary 기본 NotoSans에 있다. `⁃`(level 4), `◼`, `◾`는
  NotoSansCJKkr에 없다(`⁃`는 NotoSans에는 있다). 글자 집합 확인이며 `⁃`를 화면에 띄워 보지는 않았다.
- **level 2 bullet 변경(사용자, 2026-12-03)**: `■`를 `✓`(U+2713)로 바꿨다. 그 사이에 시도한 `✔`(U+2714)는
  NotoSansCJKkr에 없어 확인창·결과창에 깨진 네모로 나왔고, `√`(U+221A)는 정상이었다. `✓`는 두 창에서 정상 표시를
  확인했다(NotoSansCJKkr). 글자 집합상 `✓`는 Kodi의 DejaVu Sans에도 있지만 Estuary 기본 NotoSans-Regular(글꼴셋
  Default)에는 없다. 그 글꼴셋의 화면은 확인하지 않았다.
- **bullet 뒤 글자 위치 맞춤(2026-12-03, Kodi 21.3 화면 확인)**: 가변 폭 글꼴이라 공백 수로는 맞지 않는다. 윗줄과 같은
  bullet을 `[COLOR 00FFFFFF]…[/COLOR]`로 투명하게 앞에 두면 보이지 않고(그림자도 없음) 정확히 맞는다. Kodi가 긴 줄을
  스스로 접은 줄은 왼쪽 끝에서 시작한다.
- **결과창 줄바꿈(사용자, 2026-12-03)**: 두 문장에 [CR]을 넣었다. 건너뛴 수가 크면(같은 파일을 다시 가져오기,
  10025 레코드) 첫 문장이 여전히 접혀 "건너뛰었습니다."가 왼쪽 끝에 온다(화면 확인).
- **긴 확인·결과 창**: Estuary `DialogConfirm.xml`의 본문 상자는 높이 165라 처음에 3줄 남짓만 보이고, 4초 뒤부터 자동
  스크롤한다. 7줄 확인창은 연 지 11초 뒤에도 질문 줄이 보이지 않았다(초점은 "아니오").
- **모아 쓰기 뒤 재측정**: SMB 0.55–0.57초(3회), 로컬 0.38초(로그의 진행 창 열림 → `export: wrote`). 같은 라이브러리를 로컬과
  SMB에 내보낸 두 파일은 `exported_at` 말고 바이트까지 같다. 이 확인에서 공유에 만든 파일은 모두 지웠다.
- **SMB의 파일 가져오기**: 4.1 MB 파일의 형식 검증, 접근 확인, 미리보기까지 2.4초. "아니오"는 변화도 백업도 없다.
- **실패 문구(사용자 승인)**: 쓰기 실패는 "내보내기 실패: 선택한 폴더에 파일을 쓸 수 없습니다. 쓰기 권한과 남은 공간을
  확인하세요."로 보이고, 원인과 트레이스백은 로그에 남긴다.
- **Kodi 종료 멈춤(1회, 2026-12-03)**: SMB 확인 뒤 `Application.Quit`을 보낸 시험 Kodi가 끝나지 않았다. PictureLib 서비스는
  17 ms에 정상 종료했고, 마지막 로그는 `service.xbmc.versioncheck` 정지다. 프로세스는 CPU를 쓰지 않고 대기했다. 원인은
  확인하지 않았다.

### R16 addendum (2026-12-08): 손상된 DB와 구성원 색인(T266, T267)

전체 코드 리뷰(Codex)가 지적했고 가짜 Kodi와 실제 SQLite로 재현했다.

- **손상된 파일**: 라이브러리 파일이 SQLite DB가 아니면 `sqlite3.DatabaseError`가 처리되지 않고 올라가, 애드온 알림도 플러그인 목록
  종료도 없었다. Python 3.8에는 `sqlite_errorcode`가 없지만 CPython은 `SQLITE_CORRUPT`와 `SQLITE_NOTADB`에만 `DatabaseError`
  자체를 내고 잠김 등은 하위 클래스(`OperationalError`)를 낸다. 그래서 `storage.db.open_at`은 형식이 정확히 `DatabaseError`일 때만
  `DamagedLibraryError`로 바꾼다. 연 뒤의 조회에서 처음 드러나는 손상은 다루지 않는다(매번 `quick_check`를 하면 조회마다 DB 전체를
  읽는다).
- **삭제 지연**: `album_member`의 색인이 모두 `album_id`로 시작해, 사진 하나를 지울 때마다 `ON DELETE CASCADE`가 표 전체를 읽었고
  빈 폴더 구성원 정리도 폴더마다 전체를 읽었다. 개발 PC에서 구성원인 레코드 20,000개 삭제가 34초(폴더 구성원은 106초)에서 색인 추가
  뒤 0.67초(1.17초)가 되었다. 라이브러리 정리는 확인 창의 모의 삭제와 실제 삭제로 이 비용을 두 번 냈다. 버전 5 마이그레이션이 색인
  두 개를 더한다. `smart_condition`의 색인 지적은 앨범·조건 수 규모에서 영향이 미미해 넣지 않았다.
- **Tier 2(2026-12-08, 개발 PC Kodi 21.3, 프로필 `tier2-claude`, 합성 데이터).** 통과.
  - 버전 3 라이브러리가 첫 조회에서 5로 올라갔다. 마이그레이션 백업이 생기고 레코드 5건은 그대로였다.
  - 없는 파일을 가리키는 구성원 레코드 20,000건에서 "라이브러리 정리"의 확인 창이 뜨기까지 색인을 손으로 지운 상태는 34.7초, 색인이
    있으면 1.0초였고 "예" 뒤 삭제는 1.0초였다.
  - DB 파일을 텍스트로 바꾸자 플러그인 목록은 오류로 끝나고 알림 "라이브러리 DB가 손상되었습니다. 로그를 확인하세요."가 떴다. 로그는
    `DamagedLibraryError` 한 줄, 파일은 그대로였다. 알림 폭보다 길어 글자가 흐른다(약 3초 뒤 "로그를 확인"까지 보였다). 첫 시도에서는
    알림 창이 감지되지 않았고 같은 조건의 재실행에서는 떴다. 원인은 확인하지 않았다.

## R17. 스마트 앨범과 앨범 확장 평가

- **Decision**: 스마트 앨범 정의는 [contracts/smart-album-query.md](contracts/smart-album-query.md)의 규칙으로 식 트리를
  만든 뒤 매개변수화된 SQL `WHERE`로 바꾼다. "앨범" 조건은 대상 앨범의 최종 결과 ID 집합을 임시 표에 넣고 `IN`으로
  비교한다. 표준 앨범 펼침(순서 보존, 깊이 우선, 첫 등장만 유지)은 Python에서 한다. 순환 검사는 표준 앨범 구성원과
  "앨범" 조건을 합친 그래프에서 DFS로 한다.
- **Rationale**: 10,000개 규모에서 Python 펼침은 충분히 빠르고, 순서·중복 규칙을 SQL 재귀 CTE보다 명확하게 테스트할 수
  있다. 성능 PoC에서 중첩 깊이별로 측정한다.

### R17 addendum (2026-11-28): 스마트 앨범 SQL의 형태, 상관 `EXISTS` 대신 `IN (서브쿼리)` (tasks T118)

**배경**: 스마트 앨범은 조건을 사진 레코드마다 평가하고, 같은 파일의 레코드 중 하나라도 맞으면 그 파일을 대표 레코드로 한 번만 낸다
(smart-album-query §3 규칙 6, data-model §4). 이 규칙을 SQL로 옮기는 첫 구현(Codex 2단계)은 대표 레코드(`representative.VISIBLE`)마다 "같은
`identity_key`의 현재 Source 레코드 중 조건에 맞는 것이 있는가"를 상관 `EXISTS`로 물었다.

```sql
SELECT id FROM picture WHERE <VISIBLE>
  AND EXISTS (SELECT 1 FROM picture AS candidate
              WHERE candidate.identity_key = picture.identity_key
                AND candidate.source_root IN temp.current_root AND <조건>)
```

결과는 맞았고 단위 테스트가 모두 통과했다. 그러나 **조건이 인덱스를 탈 수 있으면 규모의 제곱으로 느려진다.** `media_type is image`의
`EXPLAIN QUERY PLAN`은 안쪽 검색을 `SEARCH candidate EXISTS USING INDEX picture_media_type_rep_date (media_type=?)`로 잡는다. 상관 조건
`identity_key = picture.identity_key`용 인덱스(`picture_identity_key`)가 아니라 조건 쪽 인덱스를 고르므로, 바깥 행마다 같은 미디어 유형의 모든
행을 훑는다. `country eq`와 날짜 조건도 같았다. `contains`·`not_contains`(`instr()`)나 `OR`처럼 인덱스를 못 타는 조건은 우연히 빨랐다.

**측정**(합성 레코드, 사용자 사진 아님, 개발 PC, SQLite 3.53, 가장 작은 값이 아니라 한 번 잰 값):

| 레코드 수 | 질의 | 상관 `EXISTS` (첫 구현) | `IN (서브쿼리)` (정한 것) | 결과 행 |
|---|---|---|---|---|
| 1,000 | `media_type is image` | 174.4 ms | 3.1 ms | 1,000 |
| 1,000 | `country eq` + `taken after` | 206.6 ms | 1.3 ms | 333 |
| 1,000 | `city not_contains` | 2.1 ms | 2.0 ms | 725 |
| 2,000 | `media_type is image` | 744.8 ms | 5.7 ms | 2,000 |
| 2,000 | `country eq` + `taken after` | 862.4 ms | 2.4 ms | 666 |
| 2,000 | `city not_contains` | 4.4 ms | 4.6 ms | 1,450 |

레코드가 2배가 되자 느린 질의가 약 4배가 되었다(제곱). 3만 건에서는 3분을 넘겨 측정을 멈췄다. 두 형태의 결과 ID는 모든 질의에서 같았다.

**정한 것**: 상관 없는 `IN (서브쿼리)`로 바꾼다.

```sql
SELECT id FROM picture WHERE <VISIBLE>
  AND picture.identity_key IN (SELECT candidate.identity_key FROM picture AS candidate
                               WHERE candidate.source_root IN temp.current_root AND <조건>)
```

- **의미는 같다.** 파일은 현재 Source 레코드 중 하나라도 조건에 맞으면 들어가고, 대표 레코드로 한 번만 나온다. `VISIBLE`은 그대로다.
- **왜 빠른가.** 서브쿼리가 바깥 행에 매이지 않아 한 번만 계산되어 임시 인덱스에 담기고, 그 안에서는 조건이 자기 인덱스를 써도 상관이 없다. 바깥 행은 그
  임시 인덱스를 한 번씩 조회한다. 선형이다. 상관 없는 `IN` 서브쿼리를 한 번 계산한다는 SQLite의 동작에 기대므로 플래너가 어느 인덱스를 고르는지에
  덜 민감하다(하한인 SQLite 3.31에서는 직접 재 보지 못했다).
- **적용 범위**: `storage/smart.py`의 `smart_ids`와 `smart_count`. 같은 점검을 `identity_key`로 상관하는 다른 질의에도 한다(아래 규칙).

**기각한 것**

- 상관 `EXISTS`를 두고 조건 열마다 단항 `+`를 붙이거나 `INDEXED BY picture_identity_key`로 인덱스를 고정: 질의가 열 목록과 플래너의 지금 선택에 묶이고
  인덱스가 바뀌면 조용히 느려진다.
- `GROUP BY identity_key`로 한 파일을 한 행으로 줄인 뒤 정렬 열을 다시 조인: R6 addendum(2026-11-12)이 대표 레코드를 고를 때 `GROUP BY`를 쓰지 않은 것과 같은 이유로 쓰지 않는다.
- `ANALYZE`로 통계를 쌓아 플래너를 돕기: 통계를 갱신하는 일이 늘고 하한 버전에서 보장되지 않는다.

**왜 테스트가 놓쳤나, 앞으로의 규칙**: 단위·통합 테스트의 데이터는 몇 건이라 정확성만 확인한다. 이 문제는 Claude의 검토 때 합성 데이터 2,000건으로 `EXPLAIN QUERY PLAN`과 시간을
재서 발견했고 Codex의 테스트·변이 검사는 볼 수 없었다. 그래서 규모에 의존하지 않는 회귀 테스트를 둔다. 같은 질의를 N건과 2N건의 합성 라이브러리에서 돌리며
`sqlite3.Connection.set_progress_handler`로 SQLite 가상 기계 단계 수를 세고, 단계 수의 비 `steps(2N) / steps(N)`이 2.6 미만임을 단언한다(선형이면 약 2, 제곱이면
약 4). 시간 측정이 아니라 결정적이다. 사진 표를 읽는 새 질의는 `identity_key` 같은 상관 조건과 조건 열의 인덱스가 겹치지 않는지 `EXPLAIN QUERY PLAN`으로 본다.
관련: R19(성능 기준), [data-model §4](data-model.md#4-읽기-모델).

**수정 뒤 3만 건**(같은 합성 레코드 30,000개, 개발 PC, 세 번 중 가장 빠른 값). 같은 규모에서 첫 구현은 3분을 넘겼다.

| 질의 | 시간 | 결과 행 |
|---|---|---|
| 시스템 앨범 `system.all-media`(비교용) | 162.4 ms | 30,000 |
| 조건 없음 | 147.5 ms | 30,000 |
| `media_type is image` | 212.0 ms | 30,000 |
| `country eq` + `taken after` | 86.6 ms | 10,000 |
| `folder2 starts_with` 또는 `city contains` | 41.7 ms | 6,000 |
| `within_days 3650` + `city not_contains` | 121.2 ms | 18,250 |
| 위 `country eq` + `taken after`의 `smart_count` | 56.7 ms | 10,000 |
| `album in`, 목표 앨범 사진 10,000장 | 135.4 ms | 10,000 |

모두 시스템 앨범 목록 조회와 같은 크기이고 질의 종류에 따라 갈리지 않는다. 사용자 사진 데이터는 쓰지 않았고, SQLite 3.31에서는 재지 못했다.

**회귀를 막는 테스트**: `tests/integration/test_smart_storage.py`의 `test_smart_evaluation_vm_steps_scale_linearly`(`smart_ids`·`smart_count`
× `media_type is image`·`country eq` + 날짜, 500건과 1,000건에서 단계 수 비를 본다). 상관 `EXISTS`로 되돌리면 이 테스트 4개만 실패하고 정확성
테스트 전부는 계속 통과하는 것을 확인했다. 값이 SQL 문장에 들어가지 않는지는 `test_smart_evaluation_keeps_every_user_value_out_of_sql_text`가
본다.

**T114 문구 정정**: tasks.md T114가 "`set_trace_callback`으로 실행된 SQL을 모아 값이 없는지 확인"이라고 적었지만 CPython의 trace callback은
바인딩한 값을 펼친 문장(`SELECT 'x'`)을 넘기므로 바르게 바인딩한 코드도 항상 실패한다. 위 테스트처럼 `execute`·`executemany`에 넘어온 문장을
기록하는 대리 연결로 확인한다(서비스 계층은 T114에서 같은 방식을 쓴다).

### R17 addendum (2026-11-28): 스마트 앨범 서비스 계층, 읽기 쪽 (tasks T114, T119)

저장소(T118) 위에 `library/albums.py`의 해석기·결과 수·`check_smart`를 얹으면서 정한 것이다. 구현은 tdd-agent, 검토는 Claude.

**결과가 두 가지다.** 같은 스마트 앨범이 쓰임새에 따라 두 목록을 낸다.

| 목록 | 쓰는 곳 | 유효성 검사 | `limit` |
|---|---|---|---|
| 앨범 자신의 목록 | 외부 조회 `/v1/albums?id=`, 슬라이드쇼, Check 창 | 한다 | 검사를 통과한 항목에 적용 |
| DB 기준 최종 결과 | `album` 조건의 대상, 표준 앨범의 스마트 구성원, 목록의 결과 수 | 안 한다 | 검사 전 목록에 적용 |

근거는 smart-album-query §5(`limit`은 유효성 검사를 통과한 항목에 적용)와 §4(`album` 조건은 대상의 현재 최종 결과, 유효성 검사 전 DB 기준)다. 등록된 해석기(`resolve`)는 `limit` 없이 앨범 순서의 ID를 주고, 그 뒤에서 검사를 하는 쪽이 자르는 위치를 안다:
외부 조회는 `_capped`로 페이지 `limit = min(page.limit, cap - offset)`를 쓰고(상한 이후의 페이지는 빈 목록), 슬라이드쇼는 `_final(cap)`이다. 슬라이드쇼는 "동영상 제외" 옵션을 적용하기 **전에** 상한을 자른다. 그러면 동영상도 상한에 세어져 슬라이드쇼가 앨범 목록과 같은 이미지를 재생한다.

**순환 가드.** 저장은 순환을 거부하지만(FR-026) 손상된 DB에는 순환이 있을 수 있다. 스레드별로 "지금 평가 중인 스마트 앨범" 집합을 두고, 평가 중인 앨범을 다시 만나면 그 자리에서는 비어 있는 것으로 보고 경고를 남긴다. 스마트 앨범만 지키는 이유: 스마트 앨범을 지나지 않는 순환은 표준 앨범끼리뿐이고 그것은 `domain.albums.expand`가 이미 끊는다. 모듈 전역 집합이 아니라 스레드별인 이유는 서비스의 동시 요청이 서로를 순환으로 오인하지 않게 하려는 것이다.

**표준 앨범의 스마트 구성원.** 스마트 앨범은 `album_member` 행이 없어서, 표준 앨범 펼침(`expand_standard`)은 스마트 구성원을 아무것도 없는 것으로 펼쳤다(US3에서는 스마트가 없어 드러나지 않았다). `storage.albums.register_smart_result(hook)`로 `library`가 등록하는 훅을 두어 풀었다(`storage`는 `library`를 가져오면 안 되므로 `register_resolver`와 같은 등록 방식). 훅은 공개 ID를 받아 그 앨범의 DB 기준 결과를 주고, 파일당 한 번 규칙은 `domain.albums.expand`가 그대로 적용한다. 펼칠 때마다 앨범당 기본 키 조회가 한 번 늘어난다: 10만 회에 362 ms(회당 3.6 µs)로 쟀고, 깊이 5 앨범 목록 요청 하나의 펼침 1,120회(R19 addendum 2026-11-27)는 약 4 ms다. T205 뒤 목록 요청의 콜드 중앙값 2,570·2,619·2,882 ms(깊이 1·3·5)의 약 0.15%이고, 인메모리 DB의 마이크로 측정이라 Kodi 실측은 아니다.

**위치 모드.** `place_enabled`는 `location_enabled()`와 `location_geocode()`가 모두 켜졌을 때다(PRD §7.14). 해석할 때마다 읽는다. 하나라도 꺼지면 국가·도시 조건은 값 없음으로 평가되고 저장된 정의는 그대로다. 오늘 날짜는 `times.now_local()`의 날짜 부분이다.

**난수.** 등록된 해석기는 받은 `rng`를 쓴다. 결과 수, 표준 앨범의 스마트 구성원 훅, `check_smart`, 조건 대상은 모듈의 `_RNG`를 쓴다(`expand_standard`와 결과 수 함수의 시그니처에 `rng`가 없다). 그래서 정렬이 무작위이고 `limit`이 있는 스마트 앨범이 다른 앨범의 결과 안에 들어가면 그 앨범의 결과가 호출마다 달라진다. 정의의 성격상 피할 수 없다.

**`result_limit`.** 외부 조회 페이지와 슬라이드쇼가 앨범의 `limit`을 알려고 정의를 한 번 더 읽는다(경고 없이, 손상 경고가 두 번 나오지 않게). 페이지마다 작은 읽기가 한 번 늘어난다.

**알려진 한계.** `limit`이 있는 스마트 앨범의 포스터는 상한 앞의 목록이 아니라 상한 없는 목록에서 첫 접근 가능한 이미지를 고른다. 앞의 N개가 모두 동영상이면 포스터가 상한 밖 이미지일 수 있다. 드문 경우라 고치지 않았다.

### R17 addendum (2026-11-28): 스마트 앨범 서비스 계층, 쓰기 쪽 (tasks T114, T119)

**`save_smart`의 검사 순서.** 이름 → 괄호 → 순환 → 값 형식(tasks T119). `save_standard`처럼 앨범 행을 먼저 쓰므로 `DuplicateNameError`와 `UnknownAlbumError`가 가장 먼저 나오고, 거부된 저장은 트랜잭션이 되돌려 아무것도 바꾸지 않는다. 그 사이에 FR-054를 둔다.

1. 앨범 행 쓰기(이름 검사)
2. FR-054: 편집을 시작한 뒤 삭제된 앨범을 가리키는 `album` 조건을 뺀다.
3. 괄호 검사: `unbalanced_parens`, `empty_category_parens`만 `SmartQueryInvalid`로 낸다. 괄호 수가 0–4를 벗어나는 `bad_paren_count`는 값 형식 오류다.
4. 순환 검사: 조건이 가리키는 기존 사용자 앨범의 내부 ID를 저장 뒤의 의존 그래프에 넣어 기존 `find_cycle`로 본다.
5. 값 형식: 남은 `validate()` 오류를 `SmartQueryInvalid`로 낸다.

**FR-054의 범위.** "사라졌다"는 `names.is_user_id`가 받아들이는 형식인데 그 ID의 앨범이 없는 값이다. 시스템 앨범의 ID나 형식이 틀린 값은 사라진 것이 아니므로 빼지 않고 값 형식 오류로 거부한다. 괄호 정리(`tidy_parens`)는 **조건이 실제로 하나라도 빠졌을 때만** 한다. 아니면 사용자가 편집한 짝이 안 맞는 괄호를 거부하지 않고 몰래 고치게 된다. 빠졌을 때는 그 정의의 다른 짝 없는 괄호도 함께 고쳐지는데, 참조 앨범을 삭제한 뒤의 정리(data-model §6.3)와 같은 규칙이다. 빠진 조건 수는 `SaveResult.dropped`다.

**포스터.** 지정한 포스터가 삭제되었거나 저장한 정의의 DB 기준 결과(검사 전, `limit` 적용)가 그 파일에 이르지 못하면 없음으로 저장한다(자동 포스터, 세지 않음). 무작위 정렬에 `limit`이 있는 앨범에서는 이 판정도 호출마다 달라질 수 있다.

**참조 앨범 삭제와 괄호 정리.** 모든 삭제가 지나는 `storage.albums.delete_albums` 한 곳에서 한다. 삭제 전에 `referencing_smart_albums`로 영향받을 스마트 앨범을 모으고, 삭제 뒤(외래 키가 조건 행을 지운 다음) 살아남은 것에 `cleanup_parens`를 한다. 빈 앨범 연쇄 삭제도 이 함수를 지나므로 같은 정리를 받는다. `A AND (B OR C)`에서 C의 앨범을 지우면 `A AND B`가 되는 것(data-model §6.3)을 처음부터 끝까지 시험한다. 앨범 삭제 확인 창의 "줄어드는 앨범"(`shrinking`)에는 조건을 잃은 스마트 앨범이 한 번만 나온다.

**빈 앨범 자동 삭제.** 설정이 켜져 있으면 스마트 앨범도 같은 규칙을 받는다(PRD §7.4.1). 그림 삭제, 앨범 삭제, 저장 뒤에 DB 결과가 0이면 지우고, 원래 0이던 앨범도 지운다. 설정이 꺼져 있으면 지우지 않는다.

- **한 번에 판정하고, 조건을 잃은 스마트 앨범이 있으면 다시 판정한다.** 연쇄는 모든 앨범을 아무것도 지우기 전의 상태로 판정한 다음 한꺼번에 지운다. 그래서 비워진 앨범을 `in`으로 가리키는 스마트 앨범과, 그것을 구성원이나 조건으로 가리키는 앨범의 사슬이 같은 패스에 함께 지워진다. 비워진 앨범을 `not_in`으로 가리키는 스마트 앨범은 그 패스에서는 남고 조건만 잃는다(괄호 정리 포함). 그런데 T227(2026-11-29) 뒤로는 날짜·장소·폴더·앨범 조건이 하나도 없는 스마트 앨범이 빈 앨범이므로, `not_in T` 하나가 유일한 조건이던 앨범은 T를 지운 순간 빈 앨범이 된다. 그래서 한 패스에서 조건을 잃고 남은 스마트 앨범이 있으면 남은 앨범을 다시 판정하고, 한 패스가 아무것도 지우지 않거나 조건을 잃은 앨범이 없을 때까지 되풀이한다(`delete_empty_user_albums_cascade`). 보통은 추가 패스가 없다. 이렇게 지워지는 앨범도 삭제 확인 창(`plan_album_deletion`의 `also_deleted`, 그림 삭제 요약)에 먼저 나온다.
- **손상된 스마트 앨범은 자동으로 지우지 않는다.** 정의를 읽을 수 없으면 DB 결과는 0이지만 비어 있다고 보지 않는다. 읽기 코드의 결함이나 앞으로의 마이그레이션 문제 하나가 다음 그림 삭제 때 모든 스마트 앨범을 조용히 지우는 일을 막으려는 것이다. 화면의 앨범 목록에서는 결과 0으로 보이고 사용자가 직접 지울 수 있다.
- **그림 삭제 확인 창.** `library/deletion.py`는 바꾸지 않았다. 지울 앨범 목록이 연쇄 훅에서 나오므로 스마트 앨범도 따라온다(`plan_deletion`과 `format_summary`로 시험).

**참조 앨범 삭제로 조건이 모두 사라진 스마트 앨범은 빈 앨범이다(T227).** 스마트 앨범의 유일한 조건이 `in <앨범 X>`나 `not_in <앨범 X>`일 때 사용자가 X를 지우면 그 조건이 지워져 날짜·장소·폴더·앨범 조건이 없는 정의가 된다. 처음에는 계약(smart-album-query §3 규칙 5)대로 라이브러리 전체가 결과였는데, 사용자가 2026-11-29에 이것을 빈 앨범으로 바꿨다(표준 앨범에서 구성원이 하나도 없는 앨범이 빈 앨범이듯). 결과는 비어 있고 수는 0이며, "빈 앨범 자동 삭제"가 켜져 있으면 삭제 확인 창이 먼저 알린 뒤 함께 지운다. 꺼져 있으면 남아 아무것도 보여 주지 않고, `Edit`로 열어 조건을 넣기 전에는 `Check`가 거절한다.

## R18. 테스트 전략

- **Decision**:
  - `tests/fakes/`에 `xbmc`, `xbmcgui`, `xbmcvfs`, `xbmcaddon`, `xbmcplugin` fake 모듈을 타입 주석과 함께 손으로 작성한다.
    VFS fake는 로컬 임시 디렉토리와 가짜 SMB 트리(자격 증명 규칙 포함)를 흉내 낸다. JSON-RPC fake는 쓰는 메서드만 구현한다.
  - `mypy`는 `mypy_path = tests/fakes`로 fake를 타입 스텁으로 쓴다.
  - 분류: `tests/unit/`(순수 로직), `tests/integration/`(DB + fake Kodi), `tests/contract/`(외부 조회 계약, 내보내기 형식,
    스마트 앨범 정의).
  - Tier 2는 [quickstart.md](quickstart.md)의 실기기 절차로 한다.
- **Rationale**: 헌법 원칙 IV. fake가 실제와 어긋난 사례는 Tier 2 버그 워크플로로 fake와 테스트에 반영한다.

## R19. 성능 PoC(릴리스 차단)

- **Decision**: 개발 PC(Intel Core i5-3470, RAM 7 GB)의 Kodi 21.3에서 두 단계로 측정해 PRD §9.3의 목표를 확정한다(2026-11-10 수정, 2026-11-13
  검증 환경을 개발 PC 하나로 정함: 사용자 결정). 확정한 목표는 이 환경의 실측이며 다른 환경에서는 보증하지 않는다(PRD §9.1).
  - 1단계: 저장소·스캔·조회(US1, US2)와 중첩 Source 반영(tasks Phase 4a) 구현 직후. 중첩 표준 앨범을 뺀 모든 지표. 확정 전에는 P2 이후 스토리를
    시작하지 않는다.
  - 2단계: 표준 앨범(US3) 구현 직후. 중첩 표준 앨범 집계와 그 앨범의 첫 목록 표시. 확정 전에는 US4 이후를 시작하지
    않는다. 중첩 표준 앨범은 1단계에서 측정할 코드가 없다(specs-review H-01).
  - 측정 조건(메모리, 저장 장치, 로컬/SMB, 콜드/웜 캐시, 결과 수, 2단계는 중첩 깊이와 구성원 수)은 각 단계 측정
    시작 전에 이 파일에 기록한다.
- **Rationale**: PRD §11.2에서 성능은 릴리스 차단 항목이다.

### R19 addendum (2026-11-10): 1단계 측정 조건 (tasks T080)

측정(T084)을 시작하기 전에 고정하는 조건이다. 각 값의 상태는 다음 둘 중 하나다.

- **확정**: PRD §9.3, 이 문서, tasks에 이미 정해진 값이다.
- **제안 — 측정 전 확인(proposed — confirm before measuring)**: 문서가 정하지 않아 T080에서 제안한 값이다. 사용자가
  확인하거나 바꾼 뒤에 측정한다. 바꾸면 이 표를 고치고 날짜를 적는다.

**2026-11-14: 사용자가 이 절의 제안 값을 모두 그대로 확정했다**(변경 없음). 그래서 아래 표의 상태는 모두 "확정"이다. 측정은
**로컬 Source를 먼저** 끝낸다. SMB Source 행은 계획대로 확정이지만, SMB 서버(docs/poc.md)의 공유와 사진 세트 복사는 아직 준비하지 않았으므로
SMB 측정을 언제 할지는 로컬 결과를 본 뒤에 따로 정한다(T084 기록에 그 시점의 결정을 적는다).

**범위**: PRD §9.3의 1단계 지표만 잰다. 중첩 표준 앨범 집계와 그 앨범의 첫 목록 표시는 **2단계(T099–T102)이며 이
측정의 범위 밖이다**. 1단계의 "앨범 첫 목록 표시"는 시스템 앨범만 있는 앨범 목록으로 잰다.

**기기와 환경**

| 항목 | 값 | 상태 |
|---|---|---|
| 기기 | 개발 PC: Intel Core i5-3470(4코어, 3.2 GHz), Gentoo Linux 6.12 | 확정(사용자 결정 2026-11-13, PRD §9.1) |
| 판정 환경 | Kodi 21.3(이 PC에 설치된 빌드). 지원 대상인 Kodi 20은 이 PC에 없어 측정하지 않고 보증하지 않는다(관련 C++ 코드는 20.5와 21.3이 같다, docs/poc.md) | 확정(사용자 결정 2026-11-13, PRD §9.1) |
| 메모리 | 이 PC의 RAM 7 GB. 측정 시작 때의 여유 메모리를 결과에 기록 | 확정(사용자 결정 2026-11-14) |
| 저장 장치(OS, Kodi, `addon_data`의 `MyPictures.db`) | 이 PC의 SATA SSD `/`(ext4, SanDisk SD8SBAT128G1122). 측정용 Kodi 프로필도 여기에 둔다 | 확정(사용자 결정 2026-11-14) |
| OS와 Kodi 빌드 | Gentoo의 Kodi 21.3.0(`webserver` USE 플래그를 끄고 빌드해 웹 서버가 없다. 2026-11-14 확인: `kodi.bin`에 libmicrohttpd가 링크되어 있지 않고 8080이 열리지 않는다). `System.BuildVersion`을 결과에 기록. 사용자의 `~/.kodi`를 건드리지 않도록 측정용 프로필을 따로 쓴다: 빈 폴더를 `HOME`으로 지정해 `HOME=<빈 폴더> kodi`로 띄우고 그 안의 `.kodi/addons/script.picturelib`에 이 저장소로 심볼릭 링크를 건다(`tools/perf/prepare_profile.py`, T158이 만든다) | 확정(사용자 결정 2026-11-14) |
| 화면 | 1080p 출력, Estuary, 측정 전 홈 화면(애드온 설정 같은 모달 창을 모두 닫는다. 열려 있으면 탐침 기준선이 약 900 ms가 되어 지표가 무효다, 탐침 문단). 화면 보호기 끔 | 확정(사용자 결정 2026-11-14) |
| 네트워크 | SMB 측정은 이 PC의 유선 이더넷으로 한다. `measure.py`도 같은 PC에서 실행하며 웹 서버가 없는 빌드라 Kodi의 TCP JSON-RPC(`localhost:9090`, 인증 없음, `KODI_TRANSPORT=tcp`)로 접속한다(2026-11-14, T159). 탐침의 부하는 작다. 클라이언트 왕복 시간(`lookup`, `probe`)에는 HTTP 요청 처리 시간이 빠지고, 서버 쪽 `PERF` 로그 지표는 영향이 없다 | 확정(사용자 결정 2026-11-14) |
| PictureLib 설정 | 모두 기본값: 자동 업데이트 끔, 스캔 비디오 제외 끔, 위치 사용·국가/도시 변환 켬, 시스템 앨범 개수 100 | 확정(사용자 결정 2026-11-14) |
| Kodi 로그 | 디버그 로깅 켬(T082의 `PERF` 줄은 디버그 수준이다). 구성 요소별 로깅은 모두 끔. 모든 실행에서 같게 둔다. 디버그 로깅 자체의 비용은 모든 실행에 같게 들어간다 | 확정(사용자 결정 2026-11-14. 디버그 켬은 T082 설계로 필요) |
| 측정 중 다른 부하 | 재생 없음, Kodi 라이브러리 업데이트 없음, 애드온 자동 업데이트 끔, 다른 애드온 서비스 없음. 이 PC의 다른 무거운 프로그램(브라우저, 빌드, 테스트 실행)은 끈다 | 확정(사용자 결정 2026-11-14) |

**Source 구성**

| 항목 | 값 | 상태 |
|---|---|---|
| 로컬 Source | 이 PC의 SSD `/`(ext4) 아래 폴더 하나(여유 공간 약 15 GB, 트리는 수십 MB). `/mnt/data`는 NTFS(fuseblk)라 쓰지 않는다 | 확정(사용자 결정 2026-11-14) |
| SMB Source | docs/poc.md의 PoC 서버(`192.0.2.10`)에 새 공유 하나. 비밀번호 저장소 방식으로 등록(경로에 자격 증명 없음). 서버 OS·Samba 버전·디스크 종류를 결과에 기록. Kodi SMB 설정은 기본값 | 확정(사용자 결정 2026-11-14) |
| 동시에 등록하는 Source | 측정하는 Source 하나만 Picture Source로 둔다. 로컬과 SMB는 따로 측정하고, 바꿀 때 Kodi를 끈 상태에서 `MyPictures.db`(`-wal`, `-shm` 포함)를 지운다. 그래서 라이브러리 크기는 항상 10,000개다 | 확정(사용자 결정 2026-11-14) |
| 자격 증명을 경로에 넣은 SMB Source | 성능 측정에는 쓰지 않는다. 자격 증명 확인은 Tier 2 Q4가 한다 | 확정(사용자 결정 2026-11-14) |

**사진 세트**(`tools/perf/make_library.py`의 기본값, T081). 로컬과 SMB에 같은 트리를 복사한다.

| 항목 | 값 | 상태 |
|---|---|---|
| 사진 수 | 10,000개 | 확정(PRD §9.3) |
| 폴더 구조 | Source 루트 아래 3단계, 단계마다 하위 폴더 5개. 사진은 맨 아래 폴더(125개)에만 있고 폴더마다 80개다. 폴더는 모두 155개. 폴더 이름은 생성 순번을 붙여 서로 다르다(`set-001`) | 확정(사용자 결정 2026-11-14) |
| 형식 비율 | JPEG 8,500개(85%), PNG 1,000개(10%), MP4 500개(5%) | 확정(형식 혼합은 T081, 비율은 사용자 결정 2026-11-14) |
| JPEG의 EXIF | 촬영 시각 + GPS 5,100개(JPEG의 60%), 촬영 시각만 2,550개, EXIF 없음 850개(JPEG의 10%). GPS는 서울·부산·도쿄·파리·뉴욕·시드니 주변(±0.05°)이라 역지오코딩이 실제로 도시를 찾는다 | 확정(사용자 결정 2026-11-14) |
| MP4 | 모두 `mvhd` `creation_time`이 있다 | 확정(사용자 결정 2026-11-14) |
| 촬영 시각 | 2015-01-01부터 2024-12-31 사이에 고르게 흩어진다 | 확정(사용자 결정 2026-11-14) |
| 한글 이름 | 생성 순서로 10번째마다 폴더(15개)와 파일(1,000개)의 이름이 한글이다(`모음-010`, `사진_00010.jpg`). NFC로 쓴다 | 확정(한글 포함은 T081, 비율은 사용자 결정 2026-11-14) |
| 파일 크기 | 파일마다 수백 바이트. JPEG는 8×8 회색 이미지로 디코딩된다 | 확정(사용자 결정 2026-11-14) |
| 난수 시드 | `20261110`. 같은 시드와 인자는 같은 트리를 만든다 | 확정(사용자 결정 2026-11-14) |

- **알려진 한계**: 스캔은 이미지마다 파일 앞 128 KiB까지 읽는다(R9). 합성 파일은 수백 바이트라, 특히 SMB에서 파일당
  읽기 시간을 실제보다 적게 잰다. 그래서 실제 카메라 JPEG 1,000개 이상이 든 폴더 하나를 따로 스캔해 파일당 시간
  (`scan.batch`의 배치 시간 ÷ 배치 크기)을 비교하는 보조 측정을 한다(확정, 사용자 결정 2026-11-14). 이 값은 판정에 쓰지 않고, 둘의
  차이가 크면 T085에서 판정 방법을 다시 정한다.

**콜드·웜 캐시 절차**(확정, 사용자 결정 2026-11-14)

1. **콜드 실행**: Kodi를 끈다 → 이 PC에서 `sync; echo 3 | sudo tee /proc/sys/vm/drop_caches`(root 권한 필요) → SMB 측정이면 서버에서도 같은 명령
   (Linux가 아니면 서버 재부팅) → Kodi를 켠다 → 홈 화면에서 60초 기다린다 → 측정한다. 콜드 값은 Kodi를 켠 뒤 처음
   재는 값 하나다.
2. **웜 실행**: 콜드 실행 바로 뒤, Kodi를 끄지 않고 같은 측정을 되풀이한다.
3. **스캔의 DB 상태**: "처음 스캔"은 빈 라이브러리에서 한다(Kodi를 끈 상태에서 `MyPictures.db`, `-wal`, `-shm`을 지운다).
   "다시 스캔"은 처음 스캔 바로 뒤에 파일을 바꾸지 않고 같은 Source를 스캔한다(모두 변경 없음).
4. Kodi를 켤 때마다 `kodi.log`가 새로 시작하므로(이전 파일은 `kodi.old.log` 하나만 남는다) 실행마다 `kodi.log`를
   따로 복사해 둔다.

**지표별 측정 대상과 결과 수**(확정, 사용자 결정 2026-11-14. 경로는 [external-lookup.md](contracts/external-lookup.md) v1)

| PRD §9.3 지표 | 측정 대상 | 결과 수 |
|---|---|---|
| 앨범 첫 목록 표시 | `plugin://script.picturelib/v1/albums`(시스템 앨범 목록, 포스터 포함) | 5 |
| 시스템 앨범 집계 첫 응답 | `/v1/albums?id=system.all-media&limit=20`, `/v1/albums?id=system.recently-added&limit=20` | 20, 20 |
| 시스템 앨범 집계 전체 완료 | `/v1/albums?id=system.all-media`(기본 `limit` 10,000), `/v1/albums?id=system.recently-added` | 10,000, 100 |
| 폴더 목록 집계 첫 응답 | `/v1/folders?path=<맨 아래 폴더 하나>&limit=20` | 20 |
| 폴더 목록 집계 전체 완료 | `/v1/folders?path=<같은 폴더>`, `/v1/folders?path=<Source 루트>`, `/v1/lastfolders`, `/v1/dates` | 80, 5, 125, 11 |
| 전체 스캔 시간 | Source 루트의 컨텍스트 메뉴 "Scan recursively": 처음 스캔, 다시 스캔 | 10,000 |
| 스캔 중 UI 응답 불가 최대 구간 | 위 두 스캔 동안 `measure.py scan`의 탐침 | 스캔 전 구간(`scan.start`부터 `scan.total`까지, 표본 수는 스캔 시간에 비례하고 하한 없음). 기준선(`probe`, 홈 화면 60초)만 표본 600개 이상(2026-11-14 사용자 결정으로 바뀜, 원래는 둘 다 600개) |
| 최종 단계 유효성 검사(로컬·SMB) | 위 조회 요청들이 남긴 폴더별 확인 시간 | 요청마다 확인한 폴더 수(전체 완료의 `system.all-media`는 125개) |

- 첫 응답과 전체 완료는 같은 경로를 `limit`만 바꿔 따로 요청한다. 플러그인 목록은 한 번에 끝나므로 한 요청 안에 "첫
  응답"이 따로 없다.
- 모든 조회 경로에 요청마다 다른 `reload` 값을 붙여 Kodi가 이전 결과를 쓰지 않게 한다.

**반복 횟수**(확정, 사용자 결정 2026-11-14)

| 대상 | Kodi 21.3(판정) |
|---|---|
| 조회 경로 | Source 종류마다 콜드 실행 3회(위 표의 경로를 표 순서대로 한 번씩) + 콜드 실행마다 웜 10회 |
| 처음 스캔 | Source 종류마다 3회(매번 콜드, 빈 DB) |
| 다시 스캔 | Source 종류마다 3회(처음 스캔마다 바로 뒤에 웜) |

- 결과는 지표별 중앙값과 최댓값으로 적는다(T083 `measure.py report`). 콜드 실행에서 표의 첫 경로(앨범 목록)만 진짜 콜드
  값이고, 뒤의 경로는 앞 요청이 캐시를 일부 데운 상태다. 결과 표에 그렇게 적는다.
- 측정 로그의 시간은 `time.time()`(벽시계)으로 잰다.

### R19 addendum (2026-11-10): 측정 로그와 측정 도구 (tasks T082, T083)

**측정 로그 형식**(T082, 정의는 `resources/lib/picturelib/kodi/perf.py`). 디버그 수준으로 `kodi/log.py`를 거쳐 한 줄씩 쓴다.

```text
[script.picturelib] PERF <metric> <key>=<value> ... ms=<밀리초, 소수 셋째 자리>
```

- 값은 UTF-8 퍼센트 인코딩이다(영숫자와 `_.-~/:,@<>`는 그대로). 그래서 값에 공백·`=`·줄바꿈이 없다. `:`, `/`, `@`를
  그대로 두어 `kodi/log.py`의 자격 증명 가림이 값 안의 `scheme://user:pass@`도 찾는다. 경로는 쓰지 않고 `scheme`
  (`smb`, `local` 등)만 쓴다. 플러그인 요청의 쿼리 값만 예외이며 이 값도 가려진다.
- 측정 지점과 필드:

  | metric | 필드 | 재는 것 | 위치 |
  |---|---|---|---|
  | `scan.start` | `targets` | 이벤트(`ms` 없음). 스캔이 폴더 확인을 시작함 | `library/scan.py` |
  | `scan.folder` | `scheme pictures ms` | 폴더 하나의 나열과 사진 선별 | `library/scan.py` |
  | `scan.batch` | `files written ms` | 배치 하나의 읽기와 커밋 | `library/scan.py` |
  | `scan.total` | `folders pictures added updated excluded failed cancelled ms` | 스캔 전체(쓰기 작업이 실행권을 얻은 뒤부터). `pictures`는 파일 수이고 여러 Source가 가진 파일도 한 번만 센다(사용자 결정 2026-11-15, T163. `scan.folder`의 `pictures`는 레코드 수) | `library/scan.py` |
  | `progress.update` | `ms` | 같은 진행 창의 직전 갱신부터 이번 갱신까지 | `kodi/ui.py` |
  | `lookup.request` | `route [id path limit offset reload] items ok ms` | 라우터가 요청을 받은 때부터 `endOfDirectory`가 돌아올 때까지 | `lookup/router.py` |
  | `validity.folder` | `scheme files ok ms` | 유효성 검사의 폴더 하나 나열 | `library/validity.py` |

- tasks T082와 다른 점: 진행 창 갱신 간격은 갱신 여부를 정하는 `kodi/ui.py`의 `Progress`에서 잰다(`scan.py`는 실제 갱신
  시점을 모른다). `/v1/` 요청의 끝은 `endOfDirectory`를 부르는 `lookup/router.py`에서 잰다(`lookup/v1.py`는 항목만
  만든다). 요청 시간에는 `entry.py`가 라우터 전에 DB를 여는 시간과 Python 인터프리터 시작이 들어가지 않는다. 그 몫은
  `measure.py lookup`의 클라이언트 왕복 시간에 들어간다.

**JSON-RPC로 스캔을 실행할 수 없다**(Kodi 20.5-Nexus 소스, 21.3-Omega도 같다). tasks T083은 `Addons.ExecuteAddon`으로
스캔을 실행하라고 했지만 이 애드온에서는 스크립트가 아니라 플러그인이 열린다.

- `xbmc/interfaces/json-rpc/AddonsOperations.cpp` `CAddonsOperations::ExecuteAddon`은 `RunAddon(<id>, <params>)` 내장 명령을
  보낸다. 배열 `params`는 항목마다 `StringUtils::Paramify`로 따옴표를 붙인다. `wait`는 `parameterObject`가 아니라
  `params["wait"]`에서 읽는다(Kodi의 버그로 보인다).
- `xbmc/interfaces/builtins/AddonBuiltins.cpp` `RunAddon`은 `GetAddon(id, addon, AddonType::PLUGIN, ...)`을 **먼저**
  확인한다. `CAddonMgr::GetAddonInfo`(`xbmc/addons/AddonManager.cpp`)는 확장 지점 중 하나라도 그 형식이면(`HasType`) 찾으므로,
  `xbmc.python.pluginsource`(`image`)가 있는 `script.picturelib`은 `ActivateWindow(Pictures,plugin://script.picturelib?...,return)`이
  된다. `RunScript` 분기에는 가지 않는다.
- 그래서 `measure.py`는 스캔을 실행하지 않는다. 측정자가 Source 루트의 컨텍스트 메뉴 "Scan recursively"로 시작하고(사용자가
  쓰는 실제 경로다), `measure.py scan`은 `kodi.log`의 `scan.start`부터 `scan.total`까지 탐침을 보낸다.
- 대안(구현하지 않음): 플러그인 경로에 스캔을 넘기는 숨은 경로(예: `?action=scan&path=`, 디렉토리를 바로 끝내고
  `RunScript(script.picturelib,action=scan,path=...)`)와 스크립트 동작 `scan`을 더하면 JSON-RPC로 시작할 수 있다. 다만 외부에서
  URL 하나로 쓰기 작업을 시작하게 되고, Pictures 창이 열린 상태에서 재므로 사용자의 실제 경로와 다르다.
- **결정(2026-11-11)**: 수동 시작을 유지한다. 측정자가 컨텍스트 메뉴로 스캔을 시작하고, 시간은 애드온이 남기는 `scan.total`로 잰다.
  2단계 측정에서 반복이 많이 필요해지면 위 대안을 다시 검토한다.
- **`RunAddon`과 `RunScript`는 다른 내장 명령이다**(2026-11-11, Kodi 20.5-Nexus `xbmc/interfaces/builtins/AddonBuiltins.cpp`를
  읽은 요약. 실기기 확인 전). `RunAddon`은 PLUGIN을 먼저 찾고 그다음 SCRIPT 계열, GAMEDLL을 찾는다. `RunScript`는 ID를 받으면
  SCRIPT·SCRIPT_WEATHER·SCRIPT_LYRICS·SCRIPT_LIBRARY를 차례로 찾고 없으면 종류 없이 찾는다. 이 애드온은 두 확장점을 가지므로
  같은 ID라도 `RunAddon`은 plugin으로, `RunScript`는 script로 간다(두 확장점의 `library`가 모두 `default.py`라 파일은 같고
  `entry.py`가 `sys.argv`로 구분한다).

  | 진입 경로 | Kodi가 쓰는 방식 | 이 애드온에서 |
  |---|---|---|
  | 설정 화면 action 버튼(`<data>RunScript(script.picturelib,action=...)</data>`) | `RunScript` | script. 영향 없음 |
  | 컨텍스트 메뉴 "PictureLib…" | `CContextMenuItem::Execute`가 `CScriptInvocationManager::ExecuteAsync(m_library, ...)`를 직접 부름 | 영향 없음 |
  | 시작 시 자동 업데이트(T128) | `xbmc.service`를 Kodi가 직접 시작. 내장 명령 없음 | 영향 없음 |
  | JSON-RPC `Addons.ExecuteAddon`, 외부의 `RunAddon(script.picturelib, ...)` | `RunAddon` | plugin. 스캔·동작이 시작되지 않는다 |
  | 애드온 정보 화면의 실행 버튼(`CGUIDialogAddonInfo::OnSelect`) | `RunAddon(<id>)` | plugin 루트 `plugin://script.picturelib/`로 열릴 가능성이 높다. 루트는 설정 화면을 연다(아래 결정). quickstart §4에서 확인한다 |

- **결정(2026-11-11): 플러그인 루트는 설정 화면을 연다.** 사용자는 사진 > 애드온 > PictureLib(또는 애드온 정보 화면의 실행 버튼)로
  들어오면 설정 화면(첫 범주 Library)을 본다. 사진에는 설정의 Album 범주 > 앨범 관리 버튼 > 앨범 목록 > 앨범 선택으로 이른다.
  `/v1/` 진입점 목록(앨범, 폴더, last 폴더, 날짜, 장소)은 계약대로 두되 애드온 화면은 링크하지 않는다. 처음에는 루트가 `/v1/`
  진입점을 보여주는 안(a)을 추천했으나, 사용자가 앨범 중심 흐름을 원해서 철회했다. 시안(`library.pdf`, `album.pdf`)의 왼쪽 메뉴
  Library·Album·Tools는 `settings.xml`의 세 범주이고, 앨범 목록은 `settings.xml`이 동적 목록을 만들 수 없어 앨범 관리 화면으로
  연결한다(PRD §6). Album을 첫 범주로 옮기는 안은 채택하지 않았다(시안 순서 유지; Kodi 20에는 범주를 지정해 설정 화면을 여는
  공식 방법도 없다).
  - **끝맺음 순서**: 루트는 먼저 `endOfDirectory(handle, succeeded=False)`로 디렉토리를 끝내고 그다음 `Addon.openSettings()`(모달,
    닫힐 때까지 반환하지 않음)를 부른다. 플러그인 목록이 끝나길 기다리는 동안 Kodi가 대기 표시를 띄울 수 있어서, 모달 설정 화면과
    겹치지 않게 하려는 것이다. Kodi 20.5-Nexus 소스에서 `CPluginDirectory::EndOfDirectory`는 `m_success`와 완료 표시만 하고 창을
    띄우지 않으며, `CGUIMediaWindow::Update`는 목록 읽기가 실패하면 `CGUIMediaWindow::GetDirectory(...) failed`를 로그에 남기고
    이전 폴더(없으면 루트)로 돌아간다. 일반 `plugin://` 폴더에서는 오류 창이 없다(`ShowShareErrorMessage`는 공유·드라이브 항목만).
    (소스 요약으로 확인했고, 대기 경로 `WaitOnScriptResult`와 `succeeded=False`가 `GetDirectory`의 반환값에 어떻게 이어지는지는
    보지 못했다.)
  - **실기기 확인(T079, quickstart §4)**: 설정 화면과 대기 표시가 겹치지 않는지, 설정 화면을 닫은 뒤 사진 창에 남는 화면(애드온
    목록 또는 빈 폴더)과 오류 알림이 없는지. `succeeded=False`가 문제를 일으키면 빈 성공 목록(`succeeded=True`)으로 바꾼다.
  - 라이브러리를 열 수 없으면(다운그레이드·손상) `entry`가 먼저 알림을 보이고 목록을 실패로 끝내므로 이 경로에서는 설정 화면이
    열리지 않는다. 그때는 애드온 정보 화면의 설정(Configure)으로 연다.

**"스캔 중 UI 응답 불가 최대 구간"의 탐침**(T083, 헌법 원칙 V): `XBMC.GetInfoBooleans`에 `{"booleans": ["true"]}`.
**20.5-Nexus 소스로 확인했다**(21.3-Omega도 같은 코드).

| 근거(파일, 함수) | 보여주는 것 |
|---|---|
| `xbmc/network/httprequesthandler/HTTPJsonRpcHandler.cpp` `CHTTPJsonRpcHandler::HandleRequest`, `xbmc/interfaces/json-rpc/JSONRPC.cpp` `CJSONRPC::HandleMethodCall` | HTTP JSON-RPC는 웹 서버 스레드에서 메서드 함수를 바로 부른다. 그래서 `JSONRPC.Ping`(`CJSONRPC::Ping`, `"pong"`만 돌려줌)은 GUI 스레드를 거치지 않는다 |
| `xbmc/network/TCPServer.cpp` `CTCPServer::Process`, `CTCPServer::CTCPClient::PushBuffer`, `xbmc/interfaces/json-rpc/JSONRPC.cpp` `CJSONRPC::MethodCall`(2026-11-14, T159) | TCP JSON-RPC도 같은 구조다. 서버 스레드 하나가 `select` 루프로 연결을 읽고, `PushBuffer`가 괄호가 맞는 JSON 객체 하나를 모으면 그 스레드에서 `CJSONRPC::MethodCall`을 바로 부르고 답을 `Send`한다. 그래서 TCP에서도 `JSONRPC.Ping`은 GUI 스레드를 거치지 않고 `GetInfoBooleans`는 거친다. 요청 길이 접두사나 인증이 없는 날것의 JSON 스트림이고, 답과 알림(`id`가 없는 객체)이 같은 연결에 섞여 온다. 서버 스레드가 하나라 연결 하나로 한 번에 한 명령만 실행한다. 20.5-Nexus와 21.3-Omega의 `PushBuffer`는 같다(비교함) |
| `xbmc/interfaces/json-rpc/XBMCOperations.cpp` `CXBMCOperations::GetInfoBooleans` | 전원 관련 5개를 뺀 infobool은 `GetAppMessenger()->SendMsg(TMSG_GUI_INFOBOOL, ...)`로 보낸다 |
| `xbmc/messaging/ApplicationMessenger.cpp` `CApplicationMessenger::SendMsg`, `ProcessMessages` | `SendMsg`는 GUI 스레드가 아닌 스레드에서 부르면 메시지를 큐에 넣고 `waitEvent->Wait()`로 처리될 때까지 기다린다. 큐는 `ProcessMessages`가 처리하고 끝나면 이벤트를 켠다 |
| `xbmc/application/Application.cpp` `CApplication::Create`(`SetGUIThread`), `CApplication::Run`, `CApplication::Process` | GUI 스레드는 메인 루프 스레드다. 루프는 프레임마다 `Process()` → `FrameMove` → `Render`이며 `Process()` 안에서 `ProcessMessages()`를 부른다 |
| `xbmc/guilib/GUIWindowManager.cpp` `CGUIWindowManager::ProcessRenderLoop` | 모달 창이 GUI 스레드에서 도는 동안에도 `Process()`를 불러 메시지를 처리한다 |
| `xbmc/GUIInfoManager.cpp` `CGUIInfoManager::OnApplicationMessage` | `TMSG_GUI_INFOBOOL`은 `EvaluateBool`만 한다. `"true"`는 `SYSTEM_ALWAYS_TRUE`라 계산 비용이 없다 |

- 결론: 탐침의 왕복 시간 = 네트워크·전송(HTTP 또는 TCP) 시간 + GUI 스레드가 다음 `Process()`에 이를 때까지의 시간이다. GUI 스레드가
  멈추면(렌더링이 늦거나 GUI 잠금을 기다리면) 그만큼 늘어난다. 입력 처리도 같은 루프(`FrameMove`)에서 하므로 UI 응답
  불가 구간의 대리 지표로 쓴다. 기준선은 스캔이 없을 때의 `measure.py probe --seconds 60`이다.
- 남은 확인(Tier 2, T084에서): GUI 스레드를 일부러 멈추는 동작 중 탐침 지연이 실제로 느는지 한 번 본다. 예: 큰 폴더를
  Pictures 창에서 처음 열 때. 늘지 않으면 이 지표를 확정하지 않는다.
- **남은 확인 결과(2026-11-14, 이 PC의 Kodi 21.3)**: 확인했다. 홈 화면 기준선은 601표본에서 최대 19.4~40.2 ms인데, 탐침 60초 동안 JSON-RPC
  `GUI.ActivateWindow`(`pictures`, `plugin://script.picturelib/v1/albums?id=system.all-media`)로 10,000개짜리 목록을 Pictures 창에서 열었더니 탐침
  최댓값이 **352 ms**(596표본, p99 19.5 ms), 한 번 더 했을 때 **1,690 ms**(580표본, p99 36.9 ms)로 늘었다(오류 0). 목록을 연 뒤 3초 간격의
  `Container.NumItems` 조회는 13~19 ms로 돌아왔다. 즉 탐침은 GUI 스레드의 긴 멈춤을 한 표본으로 잡는다. 이 지표를 확정한다. 부수 관찰: 시스템 앨범
  `all-media`(10,000개)를 Pictures 창에서 처음 여는 동안 GUI가 0.35~1.7초 멈춘다. 스캔과는 무관한 Kodi 목록 표시 비용이다.
- 기준선 관측(2026-11-14, 이 PC의 Kodi 21.3, 스캔 없음, 아직 R19 공식 결과 아님): 애드온 설정 창(모달)이 열려 있을 때는
  `JSONRPC.Ping`이 0.3 ms인데 `XBMC.GetInfoBooleans`는 늘 약 900 ms 걸렸고(n=20, 최소 650 ms, 최대 901 ms, 5초에 6개 표본) 렌더 루프도
  1초에 한 번쯤 돌았다. 창을 닫고 홈 화면으로 돌아오자 60초에 601개 표본, 99번째 백분위 40.4 ms, 최댓값 40.8 ms, 오류 0이었다.
  그러므로 기준선 측정과 스캔 측정은 홈 화면에서 한다(R19 조건 "화면"). 닫힌 뒤의 40 ms는 렌더 주기(약 25 fps)로 보이며 이유는
  확인하지 않았다. 모달 창이 열려 있을 때 느려지는 원인도 소스로 확인하지 않았고, 이 PC에서 관측한 사실로만 적는다.
- 탐침은 직전 탐침을 보낸 지 100 ms 뒤에 보내고, 직전 탐침이 100 ms보다 오래 걸렸으면 돌아오자마자 보낸다. 그래서 멈춘
  구간 하나는 긴 표본 하나가 되고, 최댓값이 가장 긴 멈춤이다. 99번째 백분위는 최근접 순위(`ceil(0.99 × n)`번째)다. 기준선
  탐침(`probe`)은 표본이 600개(약 60초)보다 적으면 결과에 경고를 붙이고 R19 지표로 쓰지 않는다. 스캔 탐침(`scan`)은 `scan.start`부터
  `scan.total`까지 전 구간을 덮으면 표본이 몇 개든 경고하지 않는다(2026-11-14 사용자 결정: 이 PC의 스캔은 0.5~6.6초라 600개를 채울 수 없다).
  `scan.total` 전에 시간 제한으로 끝나면 경고하고, 스캔이 너무 짧아 탐침을 한 번도 못 보냈을 때(표본 0개)도 경고한다. 탐침은 `kodi.log`를 100 ms 간격으로
  읽어 `scan.start`를 본 뒤 시작하므로 스캔 시작 뒤 최대 100 ms 동안의 멈춤은 보지 못한다. 탐침 전에 `JSONRPC.Ping`을 한 번 불러 비밀번호(HTTP)나
  호스트·포트가 틀리면 바로 멈춘다.
- 전송은 `--transport`(환경 변수 `KODI_TRANSPORT`)로 고른다: `http`(기본, Kodi 웹 서버가 있어야 함)와 `tcp`(기본 포트 9090, 인증 없음,
  이 PC에서는 `tcp`). TCP는 연결 하나를 유지하므로 연결 수립 시간이 표본에 들어가지 않는다. 측정 명령(`probe`, `lookup`, `scan`)은
  한 번에 하나씩 실행한다(TCP 서버 스레드가 하나다).

**도구 사용법**(T084에서 실행. 둘 다 Python 3.8 이상, 표준 라이브러리만 쓴다)

1. 사진 세트를 만든다(개발 PC): `python3 -I tools/perf/make_library.py <빈 폴더>`. 기본값이 위 R19 사진 세트다.
   `--seed`, `--total`, `--depth`, `--fanout`, `--png-share`, `--video-share`, `--gps-share`, `--no-exif-share`,
   `--hangul-every`로 바꿀 수 있다. 폴더가 비어 있지 않으면 거부하고, `--force`는 이 도구가 만든 폴더(표식 파일
   `.picturelib-perf.json`이 있음)만 지우고 다시 만든다. 만든 트리를 로컬 드라이브와 SMB 공유에 복사한다.
2. 측정용 프로필을 만든다(T158): `python3 -I tools/perf/prepare_profile.py <빈 폴더> --source <1의 폴더>`. 디버그 로깅, 애드온 자동
   업데이트·알림 끔, 화면 보호기 끔이 프로필에 이미 들어 있고 사용자의 `~/.kodi`는 건드리지 않는다. `<빈 폴더>/run-kodi.sh`로
   Kodi를 띄우고(`--windowed` 같은 인자는 Kodi로 넘어간다) 측정 도구를 실행하는 셸에서 `. <빈 폴더>/env.sh`로 `KODI_HOST=localhost`,
   `KODI_PORT=9090`, `KODI_TRANSPORT=tcp`를 가져온다(이 PC의 Kodi 빌드에는 웹 서버가 없다. TCP JSON-RPC는 인증이 없고 이 PC에서만
   열린다). 웹 서버가 있는 Kodi에서 HTTP로 접속할 때만 `KODI_USER`, `KODI_PASSWORD`를 환경 변수로 준다(`--password`는 프로세스
   목록에 보이므로 쓰지 않는다. 도구는 비밀번호를 출력하지 않는다). PictureLib 애드온이 꺼져 있으면 Kodi에서 켠다(설정 > 애드온 >
   내 애드온, 또는 JSON-RPC `Addons.SetAddonEnabled`).
3. 기준선: `python3 -I tools/perf/measure.py probe --seconds 60`.
4. 스캔: `kodi.log`는 측정용 프로필의 `<빈 폴더>/home/.kodi/temp/kodi.log`를 쓴다. `python3 -I tools/perf/measure.py scan --log <kodi.log 경로>`를 먼저 띄우고, Kodi에서
   Source 루트의 컨텍스트 메뉴 "PictureLib…" > "Scan recursively"를 고른다. 스캔이 끝나면 탐침 결과와 `scan.total`을 출력한다.
5. 조회: `python3 -I tools/perf/measure.py lookup --source-root <Source 루트의 동일성 키> --leaf <맨 아래 폴더 하나의 동일성 키>
   --repeat 1`(콜드 실행), 이어서 `--repeat 10`(웜). 동일성 키는 자격 증명과 끝의 `/`가 없는 경로다(예:
   `smb://192.0.2.10/perf`, `/var/media/usb/perf/set-001/set-006/set-031`). 자격 증명이 든 경로는 거부한다.
6. 실행마다 `kodi.log`를 복사해 두고, 마지막에 `python3 -I tools/perf/measure.py report kodi-*.log`로 지표별 중앙값·최댓값 표를
   만든다. `prd_9.3` 열이 PRD §9.3의 행이다(`album list` = 앨범 첫 목록 표시, `aggregation first response`/`full completion` =
   시스템 앨범·폴더 목록 집계의 첫 응답/전체 완료, `full scan time` = 전체 스캔 시간, `validity check` = 최종 단계 유효성
   검사, `diagnostic` = 원인 분석용).

### R19 addendum (2026-11-14): 1단계 측정 결과, 로컬 Source (tasks T084)

위 조건표(확정)대로 개발 PC의 Kodi 21.3.0(`System.BuildVersion` `21.3 (21.3.0) Git:20260925-nogitfound`)에서 **로컬 Source로 3회전**을 쟀다.
SMB와 실제 카메라 JPEG 보조 측정은 아직 하지 않았다(아래 "남은 측정"). 원본 로그와 출력은 저장소 밖
`~/picturelib-perf/results/`에 있고, 그 `NOTES.md`에 회전별 기록이 있다. 로컬 Source는
`~/picturelib-perf/photos`(SSD ext4, `make_library.py` 기본값, 시드 20261110), Source 루트의 동일성 키와 맨 아래 폴더
(`set-001/set-006/set-031`, 80개)는 그대로 썼다. 측정 시작 때 가용 메모리는 3,985~4,065 MB였다(`free -m` available).

각 회전은 두 번의 콜드 시작으로 이루어진다. (가) Kodi 종료 → `MyPictures.db` 삭제 → `drop_caches` → Kodi 시작 → 홈 화면 60초(이때 기준선 탐침) →
처음 스캔 → 바로 이어서 다시 스캔. (나) Kodi 종료(DB는 그대로) → `drop_caches` → Kodi 시작 → 홈 화면 60초 → 조회 10경로 1회(콜드) → 10회(웜).
회전마다 Kodi를 새 프로세스로 띄웠고 PID로 확인했다. 2회전 시작 때 사용자가 재시작 없이 "켜졌다"고 답한 것을 PID와 DB 수정 시각으로 알아채
아무것도 재지 않고 절차를 다시 했다.

**전체 스캔 시간**(`scan.total`, 10,000장, 156폴더, 실패 0)

| 실행 | 1회전 | 2회전 | 3회전 | 중앙값 | 최댓값 |
|---|---|---|---|---|---|
| 처음 스캔(콜드, 빈 DB, 추가 10,000) | 6,580 ms | 6,472 ms | 6,502 ms | 6,502 ms | 6,580 ms |
| 다시 스캔(웜, 변경 없음) | 537 ms | 531 ms | 529 ms | 531 ms | 537 ms |

보조(여섯 스캔 전체): 배치(50장) 중앙값 53.5 ms, 최대 230.6 ms. 폴더 중앙값 3.2 ms, 최대 52.8 ms. 진행 표시 갱신 중앙값 34.0 ms, 최대 203.3 ms.

**스캔 중 UI 응답 불가 구간**(`XBMC.GetInfoBooleans` 탐침, 100 ms 간격, 오류 0)

| | 1회전 | 2회전 | 3회전 |
|---|---|---|---|
| 기준선(홈 화면, 스캔 없음, 601표본) p99 / 최대 | 17.0 / 19.4 ms | 22.9 / 36.9 ms | 32.2 / 40.2 ms |
| 처음 스캔 중 표본 수, 최대 | 67, 17.7 ms | 66, 10.8 ms | 66, 17.5 ms |
| 다시 스캔 중 표본 수, 최대 | 7, 16.4 ms | 7, 3.8 ms | 6, 17.2 ms |

스캔 중 가장 긴 응답은 17.7 ms로, 기준선의 최대(40.2 ms)와 같은 수준이다. 표본 수는 스캔이 0.5~6.6초라
6~67개뿐이다. 원래 R19의 "600개 이상"은 스캔이 60초쯤 걸린다고 가정한 숫자여서, 사용자가 2026-11-14에 조건을 "스캔 전 구간(`scan.start`~`scan.total`),
기준선만 600개"로 바꿨다(위 지표 표). 탐침은 스캔 전 구간을 덮었으므로 이 값은 유효하다. R19 본문 "남은 확인"(GUI 스레드를 일부러 멈추는 동작 중 탐침 지연이 느는지)은 같은 날 해서 통과했다(위 "남은 확인 결과").

**조회**(서버 쪽 `PERF lookup.request`, ms. 콜드 3회의 중앙값(최댓값), 웜 30회의 중앙값(최댓값))

| PRD §9.3 지표 | 경로 | 결과 수 | 콜드 | 웜 |
|---|---|---|---|---|
| 앨범 첫 목록 표시 | `/v1/albums` | 5 | 733 (734) | 365 (397) |
| 시스템 앨범 집계 첫 응답 | `all-media&limit=20` / `recently-added&limit=20` | 20 / 20 | 90 (94) / 42 (43) | 86 (92) / 42 (47) |
| 시스템 앨범 집계 전체 완료 | `all-media` / `recently-added` | 10,000 / 100 | 1,199 (1,233) / 49 (49) | 994 (1,082) / 49 (86) |
| 폴더 목록 집계 첫 응답 | `folders?path=<맨 아래>&limit=20` | 20 | 108 (112) | 48 (53) |
| 폴더 목록 집계 전체 완료 | `<맨 아래>` / `<Source 루트>` / `lastfolders` / `dates` | 80 / 5 / 125 / 11 | 49 (51) / 130 (133) / 67 (69) / 63 (66) | 50 (56) / 113 (141) / 65 (71) / 61 (66) |
| 최종 단계 유효성 검사(폴더 하나, 로컬) | `validity.folder` | 콜드 408개, 웜 4,080개 | 2.6 (52.8) | 2.2 (5.3) |

클라이언트가 잰 왕복 시간(`measure.py lookup`, Kodi가 플러그인을 부르는 비용 포함)은 서버 값보다 요청마다 약 190~200 ms 길다. 콜드에서 앨범 목록 871/928/921 ms,
`all-media` 전체 1,630/1,744/1,709 ms(최대 1,744 ms), 웜에서 앨범 목록 551~570 ms, `all-media` 1,463~1,482 ms였다. 앨범 첫 목록의 초안 목표 2초와 비교할 값은
이 클라이언트 왕복(최대 928 ms)이다. 이 값은 Kodi가 목록을 화면에 그리는 시간을 포함하지 않는다.

콜드 실행에서 첫 경로(앨범 목록)만 진짜 콜드이고 뒤의 경로는 앞 요청이 캐시를 일부 데운 상태다(위 "지표별 측정 대상" 설명). 웜 열은 같은 Kodi 프로세스에서
콜드 1회 뒤 10회씩이다. `validity.folder`는 폴더 하나의 확인 시간이다(콜드 1회의 10경로는 폴더 136개를, 웜 10회는 1,360개를 확인한다).

**실제 사진 보조 측정**(R19 "알려진 한계", 2026-11-14). 1,000장 이상이 든 폴더는 없어서 사용자의 개인 사진 폴더 **전체를 Source 하나**로 재귀 스캔했다. 폴더 경로와 파일명,
사진 내용은 어디에도 적지 않는다(사용자 요청 2026-11-14, 숫자만 기록). 별도 측정 프로필을 썼고 애드온은 읽기만 했다. 측정 프로필과 원본 출력 파일은 2026-11-15에 사용자 요청으로 지웠다(숫자만 이 문서에 남았다).

- 폴더 구성(숫자만): 파일 4,498개 중 JPEG 4,310개(평균 약 2.0 MB, 합계 약 8.5 GB), PNG 36개, MP4 27개(평균 약 125 MB, 합계 약 3.4 GB), 나머지는 작은 부수 파일.
  하위 폴더 186개, 깊이 3 이하, 파일이 가장 많은 폴더 296개. **NTFS(`fuseblk`) 데이터 디스크**에 있어서 합성 세트(SSD ext4)와 달리 FUSE 비용이 섞인다.
- 조건은 위와 같다: 새 프로세스, `drop_caches`, 홈 화면 60초(기준선 탐침 601표본, p99 17.5 ms, 최대 18.9 ms), 빈 DB, PictureLib 기본 설정.
  1회만 쟀다(이 측정 전에 탐침 없이 한 시험 스캔이 14.8초였고 이 값과 비슷하나 공식 값이 아니다).

| 실행 | 등록 사진 | 스캔 시간 | 파일당 | 탐침 표본 수, 최대 |
|---|---|---|---|---|
| 처음 스캔(콜드, 빈 DB) | 4,391 추가(폴더 186, 제외 2, 실패 0) | 14,157 ms | 3.22 ms | 142, 18.0 ms |
| 다시 스캔(웜, 변경 없음) | 4,391 변경 없음 | 1,005 ms | 0.23 ms | 11, 15.1 ms |

배치(200장) 중앙값은 처음 스캔에서 586 ms(최대 719 ms), 폴더 중앙값 3.5 ms(최대 63.1 ms)다. 합성 세트(처음 스캔 10,000장 6.5초, 파일당 0.65 ms; 다시 스캔 0.053 ms)와
비교하면 **실제 사진은 파일당 시간이 처음 스캔에서 약 5배, 다시 스캔에서 약 4배**다. 스캔 중 UI 탐침 최대는 18.0 ms로 기준선과 같다(142표본, 합성 세트의 66표본보다 길게 덮었다).
같은 파일당 시간으로 10,000장을 단순 환산하면 처음 스캔 약 32초, 다시 스캔 약 2.3초다. 이 환산은 파일 크기와 NTFS 비용이 그대로라는 가정이어서 목표를 정할 때 참고로만 쓴다.

**SMB Source 측정, 1회전**(2026-11-14). 서버 `192.0.2.10`의 공유 `photos`에 같은 합성 트리(폴더 156개, JPG 8,500·PNG 1,000·MP4 500)를 두고,
자격 증명은 경로에 넣지 않고 Kodi 비밀번호 저장소로 입력했다(`passwords.xml`). 측정용 Kodi 프로필은 따로 만들었다. 절차는 로컬과 같다: 새 프로세스, 이 PC와 서버의
캐시 비움(사용자 확인), 홈 화면 60초. 서버 환경은 사용자가 2026-11-15에 알려 주었다: Windows 10.0.22631(빌드 22631은 Windows 11 23H2), 협상된 SMB 프로토콜 3.1.1(Windows 서버라 Samba가 아니다), 디스크 SATA SSD. 서버의 실시간 백신 여부는 받지 못했다. 첫 스캔 직전에 사용자가 소스 루트를 한 번 열어
로그인했으므로 루트 목록 하나는 데워진 상태다.

| 실행 | 시간 | 파일당 | 탐침 표본 수, p99, 최대 |
|---|---|---|---|
| 처음 스캔(콜드, 빈 DB, 10,000 추가) | 232,859 ms | 23.3 ms | 2,327, 37.5 ms, 40.9 ms |
| 다시 스캔(웜, 변경 없음) | 84,453 ms | 8.4 ms | 845, 39.7 ms, 41.1 ms |

배치(200장) 중앙값 2,961 ms(최대 3,187 ms), `scan.folder`(SMB) 중앙값 662 ms. 기준선 탐침은 601표본, p99 18.0 ms, 최대 21.0 ms. 스캔이 4분 가까이 걸려도
UI 탐침 최대는 기준선과 같은 수준이다(이 지표는 SMB에서도 통과).

조회(서버 쪽 `PERF lookup.request`, ms. 콜드 1회, 웜 10회의 중앙값(최댓값)). 같은 Kodi 프로세스에서 콜드 1회 뒤 웜 10회다. 클라이언트 왕복은 약 190~300 ms 더 길다.

| PRD §9.3 지표 | 경로 | 결과 수 | 콜드 | 웜 |
|---|---|---|---|---|
| 앨범 첫 목록 표시 | `/v1/albums` | 5 | **3,483**(클라이언트 3,671) | 3,057 (3,098) |
| 집계 첫 응답 | `all-media&limit=20` / `recently-added&limit=20` | 20 / 20 | 1,403 / 736 | 1,412 (1,483) / 716 (743) |
| 집계 전체 완료 | `all-media` / `recently-added` | 10,000 / 100 | **83,564** / 1,996 | 83,008 (83,681) / 2,029 (2,055) |
| 폴더 목록 첫 응답 | `folders?path=<맨 아래>&limit=20` | 20 | 779 | 720 (737) |
| 폴더 목록 전체 완료 | `<맨 아래>` / `<Source 루트>` / `lastfolders` / `dates` | 80 / 5 / 125 / 11 | 695 / 127 / 78 / 59 | 725 (740) / 108 (119) / 68 (73) / 60 (70) |
| 최종 단계 유효성 검사(폴더 하나, SMB) | `validity.folder` | 콜드 137개, 웜 1,370개 | 중앙값 679 (최대 716) | 675 (739) |

**원인(소스 코드와 숫자로 확인)**: 최종 단계 유효성 검사(`library/validity.py`)는 호출마다 서로 다른 폴더를 **하나씩 차례로 `Files.GetDirectory`로 나열**한다(R5). SMB에서
폴더 하나(80개)를 나열하는 데 약 0.68초 든다(스캔의 `scan.folder` 중앙값 662 ms와 같은 값). 그래서 걸리는 시간은 확인하는 폴더 수에 비례한다.
`all-media` 전체 완료 83,564 ms = 125폴더 × 668 ms. 앨범 목록 3,483 ms = 폴더 5개 × 697 ms. `limit=20`도 폴더 1~2개를 확인해 0.7~1.4초다.
캐시 여부와 상관없이 콜드와 웜이 같은 것도 이 때문이다(목록을 그 호출 안에서만 보관하고 버린다). 로컬 SSD에서는 폴더당 2.2~2.6 ms라 문제가 되지 않는다.
**결과: SMB에서 "앨범 첫 목록 2초 이내(초안)"를 충족하지 못한다**(콜드 3.5초, 웜 3.1초, 클라이언트 3.3~3.7초). `all-media` 전체는 83초다.
이 측정은 T085(원인과 설계 수정안)로 넘어간다. 설계를 고치면 SMB를 다시 재야 하므로 SMB 2·3회전은 수정 뒤에 한다.

**원인 확정과 수정안 조사(T085, 2026-11-15)**. Kodi 20.5 Nexus와 21.3 Omega 소스(`xbmc/platform/posix/filesystem/SMBDirectory.cpp`·`SMBFile.h`, `xbmc/filesystem/Directory.cpp`·
`DirectoryCache.cpp`·`IDirectory.h`, `xbmc/interfaces/json-rpc/FileOperations.cpp`, `xbmc/interfaces/legacy/ModuleXbmcvfs.cpp`, `xbmc/settings/AdvancedSettings.cpp`)를 읽었다.
`SMBDirectory.cpp`는 두 버전이 한 줄(오류 번호 판정)만 다르다.
1. **폴더 하나 0.68초는 파일마다 하는 stat 때문이다.** `CSMBDirectory::GetDirectory`는 `smbc_readdir`로 이름을 모은 뒤 **파일마다** `smbc_stat`와
   `smbc_getxattr("system.dos_attr.mode")`를 부른다(`DIR_FLAG_NO_FILE_INFO`가 꺼져 있고 advancedsettings `samba/statfiles`가 켜져 있을 때. 둘 다 기본값). 파일 80개 × 약 8.3 ms ≈ 662 ms가
   `scan.folder` 중앙값과, 다시 스캔의 파일당 8.4 ms가 같은 값이다. 소스는 읽어서 확인했고 호출별 시간은 재지 않았다(숫자가 맞는다는 것까지가 확인한 범위).
2. **병렬화는 효과가 없다(불가능).** 위 호출은 모두 전역 잠금 `smb`(`CSMB : CCriticalSection`) 안에서 부른다(소스 주석: "samba isn't thread safe with old interface, always lock").
   잠금을 호출마다 잡았다 놓아서 여러 목록이 번갈아 진행될 뿐 SMB 왕복은 겹치지 않는다. 총 시간이 그대로다.
3. **Kodi의 디렉토리 캐시와 stat 끄기는 애드온에서 닿지 않는다.** SMB는 `DIR_CACHE_ONCE`여서 `DIR_FLAG_READ_CACHE`를 줄 때만 캐시에서 읽는다(`DirectoryCache.cpp`). 애드온이 쓸 수 있는
   `Files.GetDirectory`는 `DIR_FLAG_DEFAULTS`를, `xbmcvfs.listdir`는 `DIR_FLAG_NO_FILE_DIRS`만 넘긴다. 둘 다 `DIR_FLAG_READ_CACHE`도 `DIR_FLAG_NO_FILE_INFO`도 줄 수 없다.
   (워밍한 조회가 콜드와 같았던 것도 이 때문이다.)
4. `samba/statfiles`를 끄는 길도 막혀 있다. 사용자의 Kodi 전역 설정이어서 애드온이 바꿀 수 없고, 스캔이 목록의 `lastmodified`와 `size`로 변경을 감지한다(`library/scan.py`).
5. **PictureLib 자체 나열 캐시는 가능하나 효과가 한정이다.** 폴더별 파일 이름 집합을 애드온 안에서 보관하면 반복해서 열 때는 빨라진다. 그러나 Kodi를 막 시작해 처음 열 때와 보관 기간이 지난 뒤에는
   첫 목록 3.5초와 `all-media` 83초가 그대로다. 또 FR-032("접근할 수 없는 항목은 마지막에 뺀다", 되돌아온 파일은 다음 호출에서 다시 보인다)의 뜻이 바뀐다: 지워진 파일이 보관 기간 동안 보인다.

**사용자 결정(2026-11-15)**
- SMB 2·3회전은 설계 수정 뒤에 한다. T084는 "로컬은 완료, SMB는 T085 뒤 재측정"이다(tasks T162).
- Kodi SMB 잠금과 나열 캐시를 확인하고, 둘 다 불가능하면 SMB 목표값을 낮춘다. 확인 결과: 잠금은 불가능(위 2), 자체 나열 캐시는 가능하나 한정(위 5). **사용자가 목표값을 낮추기로 했다. 자체 나열 캐시는 만들지 않는다**(tasks T160, 아래 "1단계 목표").
- 어느 쪽이 되든 **로컬이 아닌 연결(SMB 등)에서는 시간이 많이 걸릴 수 있다고 사용자에게 알려야 한다. 잊지 말고 반드시 구현한다**(tasks T161).

**1단계 목표(사용자 결정 2026-11-15)**. 사용자는 "로컬 목표 확정, SMB 목표 낮춤"을 정했다. 구체 값은 측정으로 정했다: 측정 최댓값의 2배 이상을 1·2·5 계열
(1, 2, 5, 10, 20, 50, 100, 200, 500)로 올림하는 계산을 출발점으로 썼다(앨범 첫 목록 2초는 초안 값을 유지, 0.93초 × 2 = 1.86초라 계산과도 맞다).
이 계산은 사용자가 정한 규칙이 아니라 값을 제안하려고 쓴 것이다. 다른 값을 원하면 PRD §9.3과 이 표를 함께 고친다.
시간은 클라이언트 왕복(스캔·유효성 검사는 서버 `PERF` 값)이다. 로컬 값은 3회전, SMB 값은 1회전 측정으로 잠정이었고 T162의 3회전 뒤 확정했다(아래 "SMB 목표 확정").

| 지표 | 로컬 측정 최댓값 | 로컬 목표(확정) | SMB 측정 최댓값(1회전) | SMB 목표(낮춤, 확정) |
|---|---|---|---|---|
| 앨범 첫 목록 표시(클라이언트) | 0.93초 | 2초 | 3.7초 | 10초 |
| 전체 스캔(10,000장) 처음 / 다시 | 6.6초 / 0.54초 | 20초 / 2초 | 233초 / 84초 | 500초 / 200초 |
| 스캔 중 UI 응답 불가 최대(탐침) | 17.7 ms(기준선 40.2 ms) | 100 ms | 41.1 ms | 100 ms |
| 집계 첫 응답 | 약 0.31초(서버 0.11 + 왕복 약 0.2) | 1초 | 약 1.8초 | 10초(잠정 5초에서 올림, 아래 "SMB 목표 확정") |
| 집계 전체 완료(`all-media` 10,000개) | 1.74초 | 5초 | 약 84초 | 200초 |
| 유효성 검사, 폴더 하나(서버) | 52.8 ms | 200 ms | 739 ms | 3초(잠정 2초에서 올림, 아래 "SMB 목표 확정") |

SMB 측정 최댓값 열은 1회전 값이다. 3회전 값은 아래 "SMB 3회전 재측정"에 있다.

실제 카메라 JPEG 보조 측정(4,391장)은 처음 스캔이 합성 세트의 파일당 약 5배라 10,000장으로 환산하면 약 32초로 로컬 목표 20초를 넘는다. 이 목표는 합성 세트(R19 "알려진 한계") 기준이고
실제 사진은 참고로만 쓴다. 중첩 표준 앨범 집계와 그 앨범의 첫 목록은 2단계(T101)에서 정한다.

**T161 뒤 로컬 점검(T164, 2026-11-15)**. 네트워크 Source 안내(T161)를 넣은 뒤 로컬 Source의 조회가 느려지지 않았는지 한 회전(콜드 1회 + 웜 10회, 홈 화면)씩 두 번 다시 쟀다.
조건은 R19와 같다(프로필 `kodi`, 레코드 10,000개 유지, `drop_caches` 뒤 시작, 61초 뒤 측정). 시작 때 가용 메모리는 두 번 모두 2.3 GB대였다(앞선 3회전은 약 4.0 GB, 사용자 데스크톱의
`gvfsd-fuse`가 2.1 GB를 잡고 있었다). 판정 기준은 앞선 로컬 3회전의 웜 중앙값(n=30)보다 서버 쪽 값이 10%를 넘게 늘지 않는 것이다.

- **A회전(첫 구현)**: 훅이 요청마다 가장 먼저 `xbmc.getCondVisibility("Window.IsMedia")`를 불렀다. Kodi 21.3의 `ModuleXbmc.cpp`는 이 호출에서 GUI 잠금(`GuiLock`)을 잡아 렌더 스레드가
  잠금을 놓을 때까지 기다린다. 그래서 작은 경로가 8~19 ms 늘었다(`recently-added limit=20` 54.7 vs 41.8 ms, `all-media limit=20` 104.2 vs 85.5, 폴더 하나 64.8 vs 50.2, `lastfolders` 79.7 vs 64.9,
  `dates` 72.4 vs 60.6). 큰 경로는 영향이 없었고(앨범 목록 362.1 vs 364.6, `all-media` 957.2 vs 993.7) `validity.folder`도 같았다(2.05 vs 2.24 ms). 로컬만 쓰는 사용자도 요청마다 이 대기를 치르는 설계 결함이다.
- **수정**: 테스트를 먼저 쓰고 순서를 바꿨다. 안내를 이미 띄웠으면 바로 끝, 네트워크 Source가 없거나 거기에 레코드가 없으면 끝, 창 조건(`Window.IsMedia`)은 **마지막에** 한 번만 묻는다.
  로컬만 쓰는 라이브러리는 창 조건도 레코드 질의도 하지 않는다(`tests/integration/test_network_notice.py`).
- **B회전(수정 뒤)**: 웜 중앙값(n=10) 대 앞선 3회전(n=30): 앨범 목록 339.9 vs 364.6 ms, `all-media` 946.5 vs 993.7, `all-media limit=20` 81.9 vs 85.5, `recently-added limit=20` 38.0 vs 41.8,
  폴더 하나 47.0 vs 50.2, `lastfolders` 61.1 vs 64.9, `dates` 58.0 vs 60.6, `validity.folder` 2.08 vs 2.24. 모두 앞선 값보다 같거나 낮다(1.5~11% 낮음, 판정 기준 +10%에 한참 못 미침). 콜드(n=1)도 같은 범위다(앨범 목록 713.7 vs 733.4,
  `all-media` 1184.9 vs 1199.0). 모두 로컬 목표 안이다. **통과**.
- 훅의 창 조건 경로(네트워크 Source에 레코드가 있는데 안내를 아직 못 띄운 상태)는 로컬 프로필로 잴 수 없다(로컬 Source만 있으면 훅이 창 조건 앞에서 끝난다). 이 경로는 T162의 SMB 프로필에서 지나가고,
  그 요청은 3초 이상이라 GUI 잠금 대기(수십 ms)는 묻힌다. 위젯이 홈에서 새로 고치는 동안 안내를 못 띄우는 상태가 이어지면 요청마다 그 대기가 있다(알려진 한계, tasks T161).

**SMB 3회전 재측정(T162, 2026-11-15)**. T161 최종 코드로 SMB Source를 3회전 다시 쟀다. 설계는 그대로이고 목표만 낮췄으므로(위) 값은 이전 SMB 1회전과 거의 같다. 환경과 절차는 R19와 같다:
프로필 `kodi-smb`(레코드 10,000개), 서버 192.0.2.10(Windows 10.0.22631, SMB 3.1.1, SATA SSD), 서버 캐시는 사용자가 RAMMap(System Working Set → Modified Page List → Standby List)으로 비우고
(비운 뒤 캐시 0.2~0.4 MB) PC는 `drop_caches`, 스캔 절반은 DB를 지우고 시작하며 첫 스캔 전에 사용자가 `perf` 루트를 한 번 열었다(계정은 Kodi 비밀번호 저장소). 조회 절반은 Kodi를 껐다 켜고 61초 뒤에 쟀다.
시작 때 가용 메모리는 2.3~2.4 GB(데스크톱 `gvfsd-fuse`가 2.1 GB를 잡고 있어 로컬 3회전의 약 4.0 GB와 다르다). 기준선(홈 화면 60초) 최댓값 41.0 ms 세 번, 오류 0.

| 지표 | 1회전 | 2회전 | 3회전 | 최댓값 |
|---|---|---|---|---|
| 처음 스캔(서버, 10,000개, 폴더 156) | 196.6초 | 186.2초 | 185.5초 | 196.6초 |
| 다시 스캔(서버, 변경 없음) | 84.7초 | 84.3초 | 85.9초 | 85.9초 |
| 스캔 중 UI 탐침 최댓값(처음 / 다시) | 41.0 / 40.8 ms | 40.9 / 40.8 ms | 40.9 / 41.0 ms | 41.0 ms |
| 앨범 첫 목록(클라이언트, 콜드 / 웜 중앙값) | 3.44 / 3.13초 | 3.52 / 3.17초 | 3.52 / 3.13초 | 3.52초(웜 최대 3.22초) |
| 집계 첫 응답 `all-media limit=20`(클라이언트, 콜드 / 웜 중앙값) | 1.60 / 1.57초 | 1.66 / 2.27초 | 2.29 / 2.26초 | 3.75초(웜 한 번, 아래) |
| `recently-added limit=20`(클라이언트, 콜드 / 웜 중앙값) | 0.90 / 0.88초 | 0.94 / 1.57초 | 0.89 / 0.89초 | 1.60초 |
| 집계 전체 완료 `all-media` 10,000개(클라이언트, 콜드 / 웜 중앙값) | 84.5 / 84.0초 | 86.0 / 85.2초 | 85.0 / 84.8초 | 86.0초 |
| 유효성 검사, 폴더 하나(서버 `validity.folder`, 최대) | 1,029 ms | 1,790 ms | 1,175 ms | 1,790 ms(중앙값 681 ms) |

- 스캔에서 폴더 하나가 한 번 느린 값이 2·3회전에 나왔다(1,113 ms, 1,132 ms, 나머지 약 700 ms 이하). 위치가 다르고(66번째, 138번째) 1회전에는 없어 폴더의 특성이 아니라 일시적 지연이다. 목표에는 영향이 없다.
- `limit=20` 첫 응답의 시간은 첫 20개 결과가 들어 있는 서로 다른 폴더 수에 비례한다(폴더 하나(80개 파일)의 유효성 검사 약 0.68초). 1회전은 `all-media` 2곳·`recently-added` 1곳, 2회전은 3곳·2곳으로 스캔이 만든 정렬 순서에 따라 달라졌다.
  이 구조의 이론적 최악은 첫 20개가 서로 다른 폴더 20곳에 흩어진 경우(약 14초)다(메커니즘에서 나온 추정, 측정값 아님). 합성 세트에서는 1~3곳이라 0.7~2.1초였다.
- 3회전의 웜 조회에서 11:20:50부터 약 2분 동안 모든 요청이 약 0.78초 느려졌다(SMB를 쓰지 않는 `dates`·`lastfolders`·루트도 약 850 ms). 같은 시각 Kodi 로그에 오디오 장치(PipeWire 노드) 제거와 렌더 활동 급감이 있고
  `xset q`는 DPMS 10분(Standby·Suspend·Off 모두 600초)이며, 사용자가 돌아온 11:22:42에 `SwapBuffers sync sleep 987361`(0.99초)과 포인터 창 초기화가 기록됐다. 모니터가 꺼져 Kodi 렌더가 약 1 fps로 떨어진 것으로 본다(실험으로 분리하지는 않았다).
  T161의 목록 안내 훅은 안내를 띄우기 전까지 요청마다 `xbmc.getCondVisibility("Window.IsMedia")`(GUI 잠금 대기)를 부르므로 렌더가 느리면 요청마다 그만큼 늦는다. 1·2회전에는 사용자가 측정 중 입력해 화면이 꺼지지 않았다.
  오염된 82개 PERF 줄(요청 53개, 유효성 검사 29개)을 빼고 합산했다(`t162-report-lookup-warm.txt`는 1·2회전 + 3회전 정상분). 비교용으로 오염 포함본도 남겼다. 콜드 값(n=3)은 영향이 없다.
  제품에서는 화면이 꺼져 있고 안내가 아직 없는 동안의 위젯 새로고침이 요청마다 약 0.8초씩 늦어질 수 있다(알려진 한계). 줄이려면 창 조건 조회에 시간 제한 캐시를 둘 수 있으나 안내를 놓칠 수 있다. **사용자 결정(2026-11-15): 그대로 둔다.** 화면이 꺼질 만큼 사용자의 입력이 없었다면 요청당 약 0.8초는 길지 않다.

**SMB 목표 확정(사용자 결정 2026-11-15)**. 3회전 값에 위 계산(측정 최댓값의 2배 이상, 1·2·5 계열 올림)을 적용한 결과를 사용자에게 보였고, 사용자가 다음과 같이 확정했다.
사용자의 판단: 목표는 우리가 정한 성공/실패 기준일 뿐 제품의 실제 성능을 바꾸지 않으며, 실제 성능은 사용자의 시스템 사양에 달려 있다.

| 지표 | 측정 최댓값 | 잠정 목표 | 계산 결과 | 확정 |
|---|---|---|---|---|
| 앨범 첫 목록(클라이언트) | 3.52초 | 10초 | 7.0 → 10초 | 10초 |
| 집계 첫 응답(클라이언트) | 3.75초(이상치를 빼면 2.29초) | 5초 | 7.5 → 10초(이상치를 빼면 4.6 → 5초) | **10초**(폴더 수에 비례하고 이상치가 있어 5초는 여유가 얇다) |
| 집계 전체 완료 | 86.0초 | 200초 | 172 → 200초 | 200초 |
| 전체 스캔 처음 / 다시 | 196.6 / 85.9초 | 500 / 200초 | 393 → 500, 172 → 200 | 500 / 200초 |
| 스캔 중 UI 응답 불가 최대 | 41.0 ms | 100 ms | 82 → 100 ms | 100 ms |
| 유효성 검사, 폴더 하나(서버) | 1.79초(중앙값 0.68초) | 2초 | 3.6 → 5초 | **3초**(계산 결과 5초 대신 사용자가 정함: 2초는 빠듯하다는 판단) |

**남은 측정(T084 전체를 닫으려면)**
1. (끝남, 2026-11-14) 탐침이 GUI 스레드 멈춤에 반응하는지 확인: 10,000개 목록을 열 때 최댓값 352 ms와 1,690 ms로 늘었다(R19 "남은 확인 결과"). 표본 수 조건 변경은 사용자가 동의해 반영했다.
2. (끝남, 2026-11-14) 실제 카메라 JPEG 보조 측정: 위 "실제 사진 보조 측정".
3. (끝남, 2026-11-15) SMB Source 측정: 위 "SMB Source 측정, 1회전"에서 앨범 첫 목록이 목표를 넘어 T085에서 목표를 낮췄고, T161 최종 코드로 3회전을 다시 쟀다(위 "SMB 3회전 재측정", T162). 서버 환경(Windows 10.0.22631, SMB 3.1.1, SATA SSD)은 위 SMB 절에 적었다.
4. (끝남 2026-11-15) 위 결과로 PRD §9.3·spec SC-002의 목표 확정(사용자 결정). 위 "1단계 목표"와 "SMB 목표 확정".

### R19 addendum (2026-11-25): 2단계 측정 조건 (tasks T099)

중첩 표준 앨범 집계와 그 앨범의 첫 목록 표시를 재기 전에 고정하는 조건이다. 상태는 1단계 조건과 같은 두 가지다: **확정**(이미 정해진 값)과
**제안 — 측정 전 확인**(T099에서 제안한 값. 사용자가 확인하거나 바꾼 뒤에 측정하고, 바꾸면 이 표를 고쳐 날짜를 적는다).

**2026-11-25: 사용자가 이 절의 제안 값을 모두 그대로 확정했다**(변경 없음). 그래서 아래 표 제목을 모두 "확정, 사용자 결정 2026-11-25"로 고쳤다.

**범위와 SMB 제외(확정, 사용자 결정 2026-11-25)**: 2단계는 로컬 Source만 잰다. 표준 앨범의 결과 수를 세고 펼치는 일은 DB만 읽어 Source가
로컬이든 SMB든 같다(`storage/albums.py`의 `expand_standard`는 `album_member`와 `picture`만 본다). SMB가 따로 드는 비용인 최종 단계 유효성 검사는
1단계에서 이미 쟀고 목표를 확정했다. 지금은 SMB 서버도 없다. 그래서 SMB 행은 없다. 이 결정으로 PRD §9.3의 2단계 지표 목표는 로컬 값만 정한다.

**1단계와 같은 것(확정)**: 기기(개발 PC, Intel Core i5-3470, 7 GB RAM, SATA SSD), Kodi 21.3.0(웹 서버 없음, TCP JSON-RPC), 1080p·Estuary·홈 화면,
PictureLib 설정 기본값(시스템 앨범 개수 100, **빈 앨범 자동 삭제 켬**), 디버그 로깅 켬, 측정 중 다른 부하 없음, 사진 세트(`tools/perf/make_library.py`의 기본값, 시드 `20261110`:
10,000개, 폴더 3단계에 단계마다 5개, 맨 아래 폴더 125개에 80장씩), 콜드·웜 절차(위 "콜드·웜 캐시 절차" 1·2·4번), 측정 로그와 도구(`measure.py lookup`, `report`).
측정 시작 때의 여유 메모리를 결과에 기록한다.

**프로필과 DB(확정, 사용자 결정 2026-11-25)**

| 항목 | 값 |
|---|---|
| 사진 세트 | `~/picturelib-perf/photos-stage2`: `make_library.py` 기본값(시드 `20261110`)으로 새로 만든 세트다(2026-11-25: 10,000개 = JPEG 8,500 + PNG 1,000 + MP4 500, 폴더 155개). 1단계에 쓴 `~/picturelib-perf/photos`는 Tier 2 확인 때 파일 하나(긴 이름 시험)가 더해지고 둘이 바뀌어 같은 세트가 아니라서 쓰지 않는다. 같은 시드와 인자는 같은 경로와 바이트를 만든다 |
| 프로필 | 새 프로필 `~/picturelib-perf/stage2`를 `prepare_profile.py`로 만든다(Source `perf` 하나, 위 사진 세트). 지금의 측정 프로필(`~/picturelib-perf/kodi`)에는 Tier 2 때 넣은 Source와 레코드 수백 건이 섞여 있어 "측정하는 Source 하나만 등록한다"는 1단계 규칙에 맞지 않는다. 그 프로필은 건드리지 않는다 |
| 기본 DB | 새 프로필에서 `photos`를 처음 스캔(빈 DB에서)한 뒤 Kodi를 끈 상태의 `MyPictures.db`(WAL 반영)를 복사한 것. 사진 10,000개, 앨범은 시스템 앨범뿐 |
| 깊이별 DB | `tools/perf/make_albums.py`(T100)가 기본 DB의 **사본**마다 `library/albums.py`의 저장 서비스로 깊이 하나의 앨범을 만든다: 깊이 1, 3, 5에 DB 셋. 원본 DB와 프로필의 DB는 바꾸지 않는다 |
| 측정할 때 | 깊이마다 Kodi를 끈 상태에서 그 깊이의 DB를 프로필의 `MyPictures.db`로 두고(`-wal`, `-shm`은 지운다) Kodi를 켠다 |

**앨범 구성(확정, 사용자 결정 2026-11-25).** 깊이 *D*는 구성원 앨범으로 이어진 사슬의 앨범 수다(깊이 1은 구성원 앨범이 없다, 깊이 3은 위→중간→아래). 깊이마다 사용자 앨범이 **101개**다(목록은 시스템 앨범 5개와 합쳐 106행).

| 항목 | 값 |
|---|---|
| 깊이 | 1, 3, 5 (깊이마다 따로 잰다) |
| 단계별 앨범 수 (아래 단계부터, 합 100) | 깊이 1: 100 · 깊이 3: 60/30/10 · 깊이 5: 40/30/15/10/5. 가장 윗단계가 "위 앨범"이다 |
| 아래 단계 앨범의 구성원 | 24개: 사진 20개(83%), 폴더 4개(17%: 맨 아래 폴더 3개 = 80장씩, 둘째 단계 폴더 1개 = 400장). 구성원은 시드로 고른다. 결과는 중복을 빼기 전 최대 660장 |
| 위 단계 앨범의 구성원 | 8개: 구성원 앨범 3개(바로 아래 단계에서 차례로 돌려 가며 잇는다. 아래 앨범은 모두 어딘가에 쓰이고 일부는 위 앨범 둘에 쓰인다 = 마름모 모양이 생긴다) + 사진 5개 |
| 순환 | 없음(항상 아래 단계만 가리킨다. 도구가 저장 서비스의 순환 검사를 통과한다) |
| "큰" 앨범 | 깊이마다 1개 더(101번째): 구성원은 Source 루트 폴더 하나. 결과 10,000개로, 시스템 앨범 `system.all-media`와 같은 규모의 표준 앨범이다 |
| 종류 비율 (구성원 수) | 위 구성에서 나오는 값이다. 깊이 1: 사진 2,000(83%), 폴더 401(17%), 앨범 0. 깊이 3: 사진 1,400(79%), 폴더 241(14%), 앨범 120(7%). 깊이 5: 사진 1,100(76%), 폴더 161(11%), 앨범 180(12%). 큰 앨범의 폴더 1개를 포함한다 |
| 이름·포스터 | 이름 `d<깊이>-L<단계>-<번호>`(큰 앨범은 `d<깊이>-big`), 포스터는 지정하지 않는다(첫 사진). 이 DB에는 한글 이름이 없다(이름 정렬 비용은 1단계 한글 비율로 이미 보았다) |

**측정 대상과 결과 수(확정, 사용자 결정 2026-11-25).** 경로는 [external-lookup.md](contracts/external-lookup.md) v1. 모든 경로에 요청마다 다른 `reload`를 붙인다.

| PRD §9.3 지표 | 측정 대상(깊이마다) | 결과 수 |
|---|---|---|
| 앨범 첫 목록 표시(2단계) | `plugin://script.picturelib/v1/albums`(시스템 앨범 5 + 사용자 앨범 101행, 앨범마다 DB 결과 수 계산) | 106 |
| 중첩 표준 앨범 집계 첫 응답 | `/v1/albums?id=<가장 윗단계 첫 앨범>&limit=20`, `/v1/albums?id=<큰 앨범>&limit=20` | 20, 20 |
| 중첩 표준 앨범 집계 전체 완료 | `/v1/albums?id=<가장 윗단계 첫 앨범>`, `/v1/albums?id=<큰 앨범>`(기본 `limit` 10,000) | 도구가 찍는 값(큰 앨범은 10,000, 위 앨범은 구성에 따라 정해져 미리 적지 않는다) |

- "첫 응답"과 "전체 완료"는 1단계와 같은 방식이다: 같은 경로를 `limit`만 바꿔 따로 요청한다(플러그인 목록은 한 번에 끝난다). 앨범 목록은 앨범마다 펼친 결과의 길이를 세므로(`library/albums.py`의 `_count_standard`) 비용이 앨범 수와 깊이에 따라 늘 수 있고, 이 2단계가 보려는 곳이 거기다.
- 위 앨범의 결과 수는 구성(마름모, 중복 제거)에 따라 달라서 미리 적지 않는다. T100의 도구가 만든 DB에서 실제 값을 찍어 T101 결과에 적는다.

**반복 횟수(확정, 사용자 결정 2026-11-25).** 깊이마다 1단계 조회 경로와 같다: 콜드 실행 3회(위 표의 경로를 표 순서대로 한 번씩) + 콜드 실행마다 웜 10회. 합쳐 Kodi 시작 9번(깊이 3 × 3). 결과는 지표별 중앙값과 최댓값(T083 `report`)이다. 콜드 실행에서 목록(`albums`)만 진짜 콜드 값이다.

**판정**: 목표 값은 사용자가 측정 뒤에 정한다(PRD §9.3의 2단계 칸은 "PoC 실측 후 확정"). 앨범 첫 목록 2초는 1단계에서 이미 정한 시스템 앨범 값이고 중첩 표준 앨범은 초안이다. T101은 측정값과 근거를 내고 목표를 제안하며, 통과와 실패를 정하는 것은 사용자다.

### R19 addendum (2026-11-25): 2단계 기준 측정, 수정 전 (tasks T101, T102)

위 "2단계 측정 조건"대로 깊이마다 **1회차만** 쟀다(콜드 1회 + 웜 10회). 앨범 목록이 초안 목표 2초를 크게 넘어 고치기로 했고(아래 원인과 설계), 고친 뒤 3회전을 다시 재야 하므로 수정 전 값은 깊이마다 1회차면 충분하다고 보았다. 수정 전 2·3회차는 하지 않았다.

**환경**: 개발 PC(i5-3470, SATA SSD, Kodi 21.3.0), 측정용 새 프로필 `~/picturelib-perf/stage2`(Source `perf` 하나, 사진 10,000개, 사용자 앨범 101개), 창 모드(`--windowed`) Kodi, 홈 화면, 디버그 로깅 켬. 시작 때 CPU idle 97~99%, 사용 가능 메모리 5.3~5.4 GB(1단계 초기 회전은 약 4.0 GB였다), 브라우저 꺼짐. 라운드 스크립트 `~/picturelib-perf/stage2/round.sh`가 DB 교체, `drop_caches`(`sudo`), Kodi 시작, 홈 화면 61초, 콜드 패스(URL마다 1회), 웜 패스(URL마다 10회), `kodi.log` 복사, Kodi 정상 종료(`Application.Quit`)를 한다. 결과 파일은 `~/picturelib-perf/results-stage2/`(`lookup-d<깊이>-r1-cold.txt`, `-warm.txt`, `kodi-d<깊이>-r1.log`, `notes-…`). 시간은 `measure.py lookup`의 클라이언트 왕복(ms)이다.

**결과(클라이언트 왕복 ms, 수정 전, 1회차. 웜은 10회의 중앙값과 최댓값)**

| 지표 | 깊이 | 콜드 | 웜 중앙값 | 웜 최댓값 | 결과 수 |
|---|---|---|---|---|---|
| 앨범 목록(시스템 5 + 사용자 101) | 1 | 7,994 | 7,266 | 7,343 | 106 |
| | 3 | 15,036 | 14,410 | 14,461 | 106 |
| | 5 | 39,534 | 38,759 | 39,092 | 106 |
| 위 앨범 첫 응답(`limit=20`) | 1 | 261 | 244 | 251 | 20 |
| | 3 | 462 | 446 | 453 | 20 |
| | 5 | 1,275 | 1,242 | 1,251 | 20 |
| 큰 앨범 첫 응답(`limit=20`) | 1 | 564 | 564 | 567 | 20 |
| | 3 | 571 | 562 | 568 | 20 |
| | 5 | 580 | 564 | 577 | 20 |
| 위 앨범 전체 완료 | 1 | 293 | 287 | 295 | 579 |
| | 3 | 1,130 | 1,033 | 1,056 | 4,363 |
| | 5 | 2,441 | 2,307 | 2,318 | 9,488 |
| 큰 앨범 전체 완료 | 1 | 1,807 | 1,724 | 1,755 | 10,000 |
| | 3 | 1,708 | 1,714 | 1,737 | 10,000 |
| | 5 | 1,689 | 1,726 | 1,736 | 10,000 |

비교: 1단계(시스템 앨범만 있는 목록)는 0.68초, `system.all-media` 전체 완료는 1.1~1.6초였다. 단일 앨범을 여는 `?id=`는 1단계 시스템 앨범과 같은 수준이다(큰 앨범 약 1.7초, 위 앨범은 깊이 5에서 2.3초). **앨범 목록만 깊이와 앨범 수에 따라 크게 늘어, 초안 목표 2초(PRD §9.3, "앨범 첫 목록 표시")를 깊이 1에서도 3.6배, 깊이 5에서 19배 넘긴다.**

**원인(2026-11-25, `cProfile`을 가짜 Kodi 위에서 같은 코드에 돌려 확인, 사용자 사진 없음)**

1. `lookup/v1.py::_album_list`는 표준 앨범마다 **전체 펼침을 두 번** 한다. 한 번은 결과 수를 세려고(`albums.album_list` → `readmodels.album_view` → `library/albums.py::_count_standard` → `storage/albums.py::expand_standard`의 길이), 한 번은 포스터를 찾으려고(`_poster` → `albums.resolve_album` → 다시 `expand_standard`)이다. 모델(개수 세기 + 포스터 펼침)이 Kodi 실측과 5% 안에서 맞았다: 깊이 1이 6.5초(Kodi 7.3초, 나머지는 유효성 검사 105폴더 약 0.3초와 항목 만들기), 깊이 3이 14.1초(14.4), 깊이 5가 38.9초(38.8).
2. 펼침 시간의 약 92%가 `domain/albums.py::_member_pictures`의 `sorted(..., key=paths.path_sort_key)`(폴더 구성원 사진의 자연 정렬 키)다. 깊이 1의 개수 세기(`album_list`) 한 번에서 키를 74,000번 계산하는데 서로 다른 경로는 10,000개뿐이다(앨범이 같은 폴더를 여러 번 담는다). 그 안에서 `_segment_key`가 666,000번 불린다.
3. 중첩 앨범은 부모가 모든 자손을 다시 펼치므로 깊이만큼 곱해진다(개수만 센 값: 깊이 1이 3.3초, 3이 7.1초, 5가 19.5초).

**설계 수정안과 모델 예측(펼침 두 번 + 정렬 키)**

| 수정 | 깊이 1 | 깊이 3 | 깊이 5 |
|---|---|---|---|
| 수정 전(모델) | 6.5초 | 14.1초 | 38.9초 |
| ① 정렬 키 캐시(`path_sort_key`는 순수 함수라 같은 경로의 키를 한 번만 계산) | 1.2초 | 2.1초 | 5.2초 |
| ② 앨범마다 펼침을 한 번만(개수와 포스터가 같은 펼침의 ID를 쓴다) | 약 0.9초 | 약 1.3초 | 약 2.8초 |

Kodi에서는 여기에 항목 만들기와 유효성 검사의 약 0.8초가 더해진다. 결과(항목, 개수, 포스터, 순서)는 바뀌지 않는다. 수정은 tasks T202(캐시)와 T203(펼침 한 번)이고 끝낸 뒤 T204로 3회전을 다시 잰다. ②까지 해도 깊이 5의 목록이 목표를 넘으면 자손 펼침을 요청 안에서 재사용하는 수정(자손 앨범의 펼침 결과를 부모가 이어 붙임)을 더하되, 그것은 T204 결과를 보고 정한다.

### R19 addendum (2026-11-25): 2단계 측정 결과, 수정 뒤 (tasks T204)

T202(정렬 키 캐시)와 T203(앨범마다 펼침 한 번) 뒤에 위 "2단계 측정 조건"대로 깊이마다 **3회전**을 쟀다: 회전마다 Kodi를 새로 켜서(DB 교체, `drop_caches`, 홈 화면 61초) 콜드 1회, 이어서 웜 10회. 환경은 수정 전 기준 측정과 같다(`round.sh`, 창 모드 Kodi 21.3.0, 시작 때 CPU idle 97~99%, 사용 가능 메모리 5.3~5.4 GB, 9회 모두 Kodi 정상 종료). 수정 전 결과는 `~/picturelib-perf/results-stage2/before-fix/`에, 수정 뒤 결과는 `~/picturelib-perf/results-stage2/t204/`의 `lookup-d<깊이>-r<회전>-cold|warm.txt`와 `kodi-d<깊이>-r<회전>.log`에 있다(2026-11-26에 T217이 같은 파일 이름으로 다시 재려고 `t204/`로 옮겼다). 시간은 `measure.py lookup`의 클라이언트 왕복(ms)이다.

**결과(ms). 콜드는 3회전의 중앙값(최댓값), 웜은 회전별 중앙값 셋의 중앙값(10회 × 3회전 중 최댓값)**

| 지표 | 깊이 | 콜드 | 웜 | 수정 전 웜(1회차) | 결과 수 |
|---|---|---|---|---|---|
| 앨범 목록(시스템 5 + 사용자 101) | 1 | 2,687 (2,705) | 2,068 (2,098) | 7,266 | 106 |
| | 3 | 3,123 (3,127) | 2,528 (2,561) | 14,410 | 106 |
| | 5 | 4,613 (4,628) | 4,038 (4,172) | 38,759 | 106 |
| 위 앨범 첫 응답(`limit=20`) | 1 | 258 (261) | 241 (253) | 244 | 20 |
| | 3 | 426 (428) | 401 (411) | 446 | 20 |
| | 5 | 722 (730) | 688 (699) | 1,242 | 20 |
| 큰 앨범 첫 응답(`limit=20`) | 1 | 586 (594) | 579 (592) | 564 | 20 |
| | 3 | 583 (594) | 579 (594) | 562 | 20 |
| | 5 | 588 (589) | 578 (592) | 564 | 20 |
| 위 앨범 전체 완료 | 1 | 298 (301) | 285 (304) | 287 | 579 |
| | 3 | 1,091 (1,124) | 986 (1,011) | 1,033 | 4,363 |
| | 5 | 1,883 (1,889) | 1,751 (1,769) | 2,307 | 9,488 |
| 큰 앨범 전체 완료 | 1 | 1,807 (1,833) | 1,718 (1,742) | 1,724 | 10,000 |
| | 3 | 1,722 (1,758) | 1,726 (1,733) | 1,714 | 10,000 |
| | 5 | 1,698 (1,699) | 1,740 (1,752) | 1,726 | 10,000 |

- 회전 사이 차이가 작다(앨범 목록의 웜 회전 중앙값이 깊이 1에서 2,058~2,074, 깊이 5에서 4,030~4,049: ±1% 안). 콜드와 웜의 차이는 목록에서 0.55~0.65초(콜드가 크다)이고 나머지 지표는 거의 같다.
- 앨범 목록은 수정 전의 웜 값에서 3.5배(깊이 1), 5.7배(깊이 3), 9.6배(깊이 5) 빨라졌다. 단일 앨범 `?id=`는 수정 전과 같은 수준이다(위 앨범의 첫 응답과 전체 완료는 깊이 5에서 1.2초→0.7초, 2.3초→1.75초로 줄었다).
- **앨범 목록은 세 깊이 모두 초안 목표 2초를 넘는다**(깊이 1은 웜 2.07초, 콜드 2.69초). 가장 큰 값은 깊이 5의 콜드 4.63초다. 첫 응답의 가장 큰 값은 0.73초(위 앨범, 깊이 5), 전체 완료는 1.89초(위 앨범, 깊이 5)다.
- 앨범 목록의 시간은 대략 시스템 앨범 5개의 목록(1단계에서 0.68~0.87초) + 사용자 앨범 101개 × (깊이 1에서 약 14 ms, 깊이 5에서 약 33 ms)이다.

**남은 비용(가짜 Kodi 위 프로파일, 수정 뒤 코드, 깊이 5, `album_entries` 한 번 2.6초)**: `storage/albums.py::_folder_pictures`(폴더 구성원의 사진을 SQL로 읽음)가 2,869번 불려 프로파일 시간(총 3.9초, 프로파일러 비용 포함)의 절반 가까이(자체 시간 1.95초, 하위 호출 포함 2.4초)를 쓴다. 중첩된 앨범은 조상마다 같은 폴더를 다시 읽기 때문이다(깊이 1은 앨범 100개가 폴더 구성원 400개를 읽는다). 정렬 키는 캐시 덕에 0.3초다. 이어서 할 수 있는 수정 후보는 ① 요청 안에서 같은 폴더의 사진 목록을 재사용(폴더 목록은 목록 요청 동안 바뀌지 않는다), ② 자손 앨범의 펼침 결과를 부모가 이어 붙임이고, 어느 쪽이든 결과는 바뀌지 않는다. 효과는 가짜 Kodi 위에서 시험해 본 뒤 정한다. 이 수정을 할지, 지금 값으로 목표를 정할지는 사용자 결정이다(아래 "2단계 목표").

### R19 addendum (2026-11-25): 2단계 목표 확정과 게이트 통과 (tasks T101, T102, T204)

**목표(사용자 결정 2026-11-25, 로컬만)**. 위 결과로 사용자가 1단계와 같은 방법으로 확정했다: 측정 최댓값의 2배 이상을 1·2·5 계열(1, 2, 5, 10, 20, …)로 올림한다. 이 계산은 사용자가 정한 규칙이 아니라 값을 제안하려고 Claude가 쓴 것이고, 사용자가 이번에도 이 값을 골랐다(대안은 5초·1초·5초의 빠듯한 안, 또는 요청 안에서 폴더 목록과 자손 펼침을 재사용하는 수정 T205를 한 뒤 2초로 다시 재는 안이었다).

| PRD §9.3 지표 | 측정 최댓값(깊이 5, 콜드) | 2배 | 목표(로컬) |
|---|---|---|---|
| 앨범 첫 목록 표시(중첩 표준 앨범 101개) | 4.63초 | 9.3초 | **10초 이내** |
| 중첩 표준 앨범 집계의 첫 응답 | 0.73초(위 앨범, `limit=20`) | 1.5초 | **2초 이내** |
| 중첩 표준 앨범 집계의 전체 완료 | 1.89초(위 앨범, 깊이 5) | 3.8초 | **5초 이내** |

- 앨범 목록 초안 2초는 시스템 앨범만 있는 목록(1단계)에 남는다. 중첩 표준 앨범이 든 목록은 깊이 1에서도 2.1~2.7초라 초안을 넘지만 사용자가 위 값을 골랐다.
- 목표는 개발 환경에서 통과와 실패를 가르는 기준일 뿐 제품의 실제 속도를 바꾸지 않는다. 위 값은 사용자 앨범 약 100개(앨범마다 구성원 8~24개), 깊이 5까지의 합성 세트 기준이고, 앨범 목록은 앨범 수와 깊이에 비례해 늘 수 있다(T205 후보로 남긴다. 후보의 1번은 2026-11-27에 했다: 아래 R19 addendum "폴더 사진 목록 재사용").
- **알려진 한계, SMB**: 2단계는 SMB를 재지 않았다(사용자 결정). 앨범 목록은 앨범마다 포스터를 찾으려고 폴더 하나를 확인하는데(수정 뒤에도 요청마다 폴더 약 105개) 1단계 SMB의 폴더당 유효성 검사가 약 0.68초이므로 SMB에서 사용자 앨범이 많으면 목록이 수십 초 걸릴 수 있다(추정, 측정하지 않았다). 지원 환경은 개발 PC의 로컬이다(PRD §9.1).
- **후보로 남긴 수정(T205, 이 시점에는 하지 않았다)**: 요청 안에서 같은 폴더의 사진 목록 재사용, 자손 앨범의 펼침 결과 재사용. 남은 비용의 절반 가까이가 폴더 구성원 조회라 깊이 5에서 크게 줄 것으로 보지만 모델로 확인하지 않았다. (2026-11-27에 첫째만 T205로 했고 모델로 확인했다: 아래 R19 addendum "폴더 사진 목록 재사용".)

**2단계 게이트 통과(2026-11-25)**: 세 지표 모두 확정한 목표 안이다(수정 뒤 3회전). 이로써 US4 이후를 시작할 수 있다.

### R19 addendum (2026-11-26): 2단계 재측정, 앨범 노드 뒤 (tasks T217)

앨범 노드(tasks Phase 8a, R21)가 앨범 목록에 항목 4개와 개수 질의 3개를 더했고 연도·장소 폴더를 새 규칙으로 바꿨다. 그래서 위 2단계 게이트를 같은 조건으로 다시 쟀고, 새로 생긴 경로를 더했다. 목표는 바꾸지 않았다.

**조건**: 위 "2단계 측정 조건"과 같다(`round.sh`, 합성 사진 10,000장, 사용자 앨범 101개, 깊이 1·3·5마다 3회전, 회전마다 Kodi를 새로 켜서 DB 교체·`drop_caches`·홈 화면 61초, 콜드 1회 + 웜 10회, 창 모드 Kodi 21.3.0). 다른 점은 둘이다.

- **앨범 목록의 URL**: plain `/v1/albums`는 이제 노드 루트(가볍다)여서 앨범 목록은 `/v1/albums?list=all`로 쟀다(시스템 앨범 5 + 노드 4 + 사용자 앨범 101 = 110개. T204는 106개). `measure.py`의 분류와 `urls-d*.txt`의 첫 URL을 같이 고쳤다(T217a). 그대로 두었다면 게이트가 가벼운 노드 루트를 재고 조용히 통과했을 것이다. (측정한 뒤 같은 날 노드가 공개 ID로 열리게 바뀌어 같은 목록의 주소는 `/v1/albums?id=system.all-albums`다. 이 절의 `list=all`은 측정 당시의 주소이고 도구는 T221에서 새 주소로 고쳤으며, 새 주소로는 T223에서 다시 쟀다(아래 "노드 공개 ID 뒤의 재확인"). R21 addendum "노드 공개 ID".)
- **환경**: 시작 때 CPU idle 88~99%(깊이 0의 1회전만 88%, 나머지는 93% 이상), 사용 가능 메모리 4.19~4.31 GB(T204는 5.3~5.4 GB). 사용자의 데스크톱에서 브라우저(brave)가 CPU 약 6%를 쓰고 있었다(T204는 코드 편집기만). 15회전 모두 Kodi가 정상 종료됐다. 15개 `kodi.log` 모두 애드온의 warning·error가 없다(Kodi 자체의 시작 경고·오류 7줄은 매번 같다: 애드온 폴더 경로, DBus 속성, 오디오 장치, JSON-RPC 형식).

결과 파일은 `~/picturelib-perf/results-stage2/`(`lookup-d<깊이>-r<회전>-cold|warm.txt`, `notes-…`, `kodi-….log`)에 있고 T204 결과는 `t204/`로 옮겼다. `round.sh`의 깊이 인자는 DB 파일 이름(`stage2-albums/MyPictures-d<깊이>.db`)과 URL 파일(`urls-d<깊이>.txt`)을 만드는 문자열이라 `0`과 `w`도 쓸 수 있다.

**결과 1. 중첩 표준 앨범이 든 목록(깊이 1·3·5, 9회전).** 표기는 T204 표와 같다: 콜드는 3회전 중앙값(최댓값), 웜은 회전별 중앙값 셋의 중앙값(10회 × 3회전 중 최댓값), 단위 ms.

| 지표 | 깊이 | 콜드 | 웜 | T204 콜드 | T204 웜 | 결과 수 |
|---|---|---|---|---|---|---|
| 앨범 목록(`list=all`) | 1 | 2,723 (2,749) | 2,117 (2,276) | 2,687 (2,705) | 2,068 (2,098) | 110 |
| | 3 | 3,176 (3,206) | 2,558 (2,593) | 3,123 (3,127) | 2,528 (2,561) | 110 |
| | 5 | 4,686 (4,703) | 4,084 (4,130) | 4,613 (4,628) | 4,038 (4,172) | 110 |
| 위 앨범 첫 응답(`limit=20`) | 1 | 269 (288) | 250 (259) | 258 (261) | 241 (253) | 20 |
| | 3 | 430 (437) | 407 (416) | 426 (428) | 401 (411) | 20 |
| | 5 | 731 (735) | 692 (704) | 722 (730) | 688 (699) | 20 |
| 큰 앨범 첫 응답(`limit=20`) | 1 | 597 (614) | 588 (601) | 586 (594) | 579 (592) | 20 |
| | 3 | 586 (597) | 585 (601) | 583 (594) | 579 (594) | 20 |
| | 5 | 595 (606) | 583 (600) | 588 (589) | 578 (592) | 20 |
| 위 앨범 전체 완료 | 1 | 304 (311) | 290 (316) | 298 (301) | 285 (304) | 579 |
| | 3 | 1,101 (1,109) | 998 (1,031) | 1,091 (1,124) | 986 (1,011) | 4,363 |
| | 5 | 1,882 (1,882) | 1,759 (1,782) | 1,883 (1,889) | 1,751 (1,769) | 9,488 |
| 큰 앨범 전체 완료 | 1 | 1,840 (1,856) | 1,729 (1,791) | 1,807 (1,833) | 1,718 (1,742) | 10,000 |
| | 3 | 1,750 (1,757) | 1,749 (1,773) | 1,722 (1,758) | 1,726 (1,733) | 10,000 |
| | 5 | 1,698 (1,711) | 1,739 (1,760) | 1,698 (1,699) | 1,740 (1,752) | 10,000 |

- 앨범 목록의 콜드 중앙값은 T204보다 36(깊이 1), 53(깊이 3), 73 ms(깊이 5), 곧 +1.3~1.7% 늘었다. 노드 4개와 개수 질의 3개의 비용으로 보면 맞는 크기다. 앨범 노드와 상관없는 지표(첫 응답, 전체 완료)도 환경 차이로 −1~+33 ms(최대 +4%) 달라졌으므로, 노드가 더한 값은 약 40~70 ms로 추정하고 환경 오차와 완전히 가르지는 못한다.
- 최댓값(콜드, 깊이 5): 앨범 목록 4.70초(목표 10초), 위 앨범 첫 응답 0.735초(목표 2초), 위 앨범 전체 완료 1.88초(목표 5초). **세 지표 모두 확정한 목표 안이다.**
- 서버 쪽 로그가 목록을 `PERF lookup.request route=v1/albums list=all … items=110 ok=1`로 남겨, 도구가 노드 루트가 아니라 목록을 재고 있음을 확인했다.

**결과 2. 시스템 앨범만 있는 목록(깊이 0)과 새 연도·장소 경로(3회전).** 사용자 앨범이 없는 같은 사진 10,000장(`stage2-albums-base/base.db`의 사본을 `MyPictures-d0.db`로 둠, URL은 `urls-d0.txt`)으로 쟀다. 사진은 11개 연도(2015~2024에 각 약 800장, 2026에 1,850장. 2026은 촬영 시각이 없어 등록 시각을 쓴다)와 도시 10개(5개국, 위치가 있는 사진 5,100장)에 퍼져 있다.

| 경로 | 결과 수 | 콜드 | 웜 |
|---|---|---|---|
| `albums?list=all`(시스템 앨범 5 + 노드 4) | 9 | 932 (957) | 531 (546) |
| `dates`(연도 폴더) | 11 | 237 (240) | 230 (237) |
| `dates?year=2026&limit=20` | 20 | 196 (197) | 191 (198) |
| `dates?year=2026` | 1,850 | 809 (844) | 614 (629) |
| `places`(도시 폴더) | 10 | 198 (199) | 211 (216) |
| `places?country=Australia&city=Sydney&limit=20` | 20 | 229 (233) | 228 (235) |
| `places?country=Australia&city=Sydney` | 883 | 555 (560) | 562 (577) |

- 시스템 앨범만 있는 목록은 노드 4개가 더해져도 콜드 최댓값 0.96초로 목표 2초 안이다. 1단계의 같은 목록(`/v1/albums`, 5개)은 콜드 871/928/921 ms(최댓값 928), 웜 551~570 ms였다. 이번 콜드 957/898/932 ms, 웜 531~534 ms와 구분이 안 된다.

**결과 3. 최악의 경우: 사진 10,000장이 모두 한 연도와 한 도시(3회전).** 연도·도시 폴더가 가질 수 있는 가장 큰 크기다. `base.db`의 사본(`MyPictures-dw.db`, URL은 `urls-dw.txt`, 인자 `w`)에서 촬영 시각의 연도를 모두 2024로 바꾸고(`taken_at = '2024' || substr(taken_at, 5)`, 시각이 없던 사진은 `date('2024-01-01', '+' || (id % 365) || ' days') || ' 12:00:00'`), 위치를 모두 Sydney로 바꿨다(`country`, `city`, `*_cmp`, `location_state`는 Sydney 표본 행의 값, 좌표는 표본에서 0.01도 안). 그래서 모든 사진에 촬영 시각과 좌표가 있다(메타데이터가 가장 많은 경우).

| 경로 | 결과 수 | 콜드 | 웜 |
|---|---|---|---|
| `dates?year=2024&limit=20` | 20 | 385 (401) | 252 (259) |
| `dates?year=2024` | 10,000 | 1,645 (1,668) | 1,457 (1,471) |
| `places?country=Australia&city=Sydney&limit=20` | 20 | 241 (241) | 253 (261) |
| `places?country=Australia&city=Sydney` | 10,000 | 1,479 (1,480) | 1,464 (1,494) |

- 가장 큰 연도·도시 폴더도 첫 응답이 0.40초 이하, 전체 완료가 1.67초 이하다. 1단계 `all-media`(10,000개, 클라이언트 콜드 1,630~1,744 ms)와 같은 크기이고, 큰 앨범 전체 완료(1.7~1.86초)와도 같다. 연도 폴더의 첫 응답은 폴더가 클수록 느려진다(콜드 기준 1,850장 196 ms, 10,000장 385 ms).
- **내 환산이 틀렸다.** 결과 2의 883장·1,850장 값에서 직선으로 이으면 도시 폴더가 약 4초로 나와 목표 5초에 가까워 보였지만, 실측은 1.48초였다. 작은 폴더와 큰 폴더의 값을 이은 직선은 사진당 약 0.10 ms에 고정 약 0.4~0.5초다(883장과 10,000장, 1,850장과 10,000장). 작은 폴더의 값에서 큰 폴더를 환산하지 말고 잰다.
- 도시 폴더 목록(`places`)은 위치가 있는 사진을 한 번 읽어 묶는 질의 하나이고(`storage/browse.py::cities`) 도시 수에 비례하는 일은 항목 만들기와 정렬뿐이다. 도시가 많은 목록은 재지 않았고 코드를 읽어서 한 판단이다.

**판정: 통과(2026-11-26).** 이번에 확인한 경로의 최댓값은 모두 목표 안이다.

| PRD §9.3 지표 | 목표(로컬) | 이번 최댓값 | 근거 |
|---|---|---|---|
| 앨범 첫 목록 표시, 중첩 표준 앨범 101개 | 10초 | 4.70초(깊이 5, 콜드) | 결과 1 |
| 앨범 첫 목록 표시, 시스템 앨범만 | 2초 | 0.96초(콜드) | 결과 2 |
| 중첩 표준 앨범 집계의 첫 응답 / 전체 완료 | 2초 / 5초 | 0.735초 / 1.88초 | 결과 1 |
| 연도·도시 폴더의 첫 응답 / 전체 완료 | (행 없음) 1초 / 5초 | 0.40초 / 1.67초(10,000장) | 결과 3 |

- 연도·도시 폴더는 PRD §9.3에 따로 행이 없어서 가장 비슷한 행인 "시스템 앨범·폴더 목록 집계"(로컬 첫 응답 1초, 전체 완료 5초)와 비교했다. 이 비교는 내가 고른 것이고 사용자 확인을 받지 않았다. 새 목표를 정하려면 사용자 결정이 필요하다.
- 합성 사진 기준이고 SMB는 재지 않았다. 그 밖의 한계는 위 "2단계 목표 확정과 게이트 통과"와 같다(앨범 목록은 앨범 수와 깊이에 비례, SMB는 추정).

### R19 addendum (2026-11-26): 노드 공개 ID 뒤의 재확인 (tasks T223)

앨범 목록의 주소가 `/v1/albums?list=all`에서 `/v1/albums?id=system.all-albums`로 바뀌었다(R21 addendum "노드 공개 ID"). 같은 목록에 경로 분기만 바뀌어 비용은 같을 것으로 보았고, 이를 확인하려고
위 결과 1·2와 같은 조건으로 깊이 5와 깊이 0을 3회전씩 다시 쟀다(사용자 요청, 커밋 `005f319`의 코드). `urls-d5.txt`와 `urls-d0.txt`는 첫 URL만 새 주소이고 나머지는 같다. 결과 파일은 T217 파일을 덮어쓰지
않으려고 `~/picturelib-perf/results-stage2/t223/`에 두었다(`round.sh`를 복사해 `OUT`을 그 폴더로, URL 파일은 원래 위치로 바꿔 썼다).

**환경**: 시작 때 CPU idle 91~98%, 사용 가능 메모리 4.54~4.59 GB(T217은 4.19~4.31 GB), 브라우저(brave)가 돌고 있었다. 6회전 모두 Kodi가 정상 종료됐다. 6개 `kodi.log` 모두 PictureLib의 warning·error가 없고
(Kodi 자체 줄 7줄. 깊이 0의 1회전에는 Kodi의 `CGLContextEGL::SwapBuffers` warning이 하나 더 있다), 서버 로그의 `lookup.request`는 깊이 5가 회전마다 55건, 깊이 0이 77건이며 모두 `ok=1`이다. 앨범 목록 요청은
`id=system.all-albums items=110`(깊이 5)과 `items=9`(깊이 0)로 남아, 도구가 노드 루트가 아니라 목록을 재고 있음을 확인했다.

표기는 위 결과 표와 같다(콜드는 3회전 중앙값(최댓값), 웜은 회전별 중앙값 셋의 중앙값(10회 × 3회전 중 최댓값), 단위 ms).

| 지표 | 깊이 | 콜드 | 웜 | T217 콜드 | T217 웜 | 결과 수 |
|---|---|---|---|---|---|---|
| 앨범 목록(`id=system.all-albums`) | 5 | 4,718 (4,730) | 4,112 (4,180) | 4,686 (4,703) | 4,084 (4,130) | 110 |
| 위 앨범 첫 응답(`limit=20`) | 5 | 737 (777) | 697 (711) | 731 (735) | 692 (704) | 20 |
| 큰 앨범 첫 응답(`limit=20`) | 5 | 602 (608) | 587 (603) | 595 (606) | 583 (600) | 20 |
| 위 앨범 전체 완료 | 5 | 1,890 (1,896) | 1,768 (1,826) | 1,882 (1,882) | 1,759 (1,782) | 9,488 |
| 큰 앨범 전체 완료 | 5 | 1,706 (1,709) | 1,744 (1,775) | 1,698 (1,711) | 1,739 (1,760) | 10,000 |
| 앨범 목록(시스템 앨범 5 + 노드 4) | 0 | 926 (927) | 532 (542) | 932 (957) | 531 (546) | 9 |
| `dates` | 0 | 236 (238) | 230 (274) | 237 (240) | 230 (237) | 11 |
| `dates?year=2026&limit=20` | 0 | 201 (202) | 193 (197) | 196 (197) | 191 (198) | 20 |
| `dates?year=2026` | 0 | 835 (855) | 613 (650) | 809 (844) | 614 (629) | 1,850 |
| `places` | 0 | 201 (209) | 213 (219) | 198 (199) | 211 (216) | 10 |
| `places?country=Australia&city=Sydney&limit=20` | 0 | 228 (231) | 227 (238) | 229 (233) | 228 (235) | 20 |
| `places?country=Australia&city=Sydney` | 0 | 562 (569) | 561 (598) | 555 (560) | 562 (577) | 883 |

- 앨범 목록의 콜드 중앙값은 깊이 5에서 +31 ms(+0.7%), 깊이 0에서 −7 ms(−0.7%)다. 앨범 목록과 상관없는 행도 콜드가 −1~+26 ms(최대 +3.2%, `dates?year=2026` 전체 완료) 움직였으므로, 주소를 `id=`로
  바꾸며 더해진 비용은 환경 오차와 가려지지 않는다. 곧 비용은 같다는 예상이 맞았다.
- 위 앨범 첫 응답의 최댓값 777 ms는 첫 회전의 값이다(회전별 777/737/732). T217의 최댓값 735 ms보다 42 ms 높지만 목표 2초의 39%다.
- 최댓값은 모두 목표 안이다: 앨범 목록 4.73초(목표 10초), 시스템 앨범만 있는 목록 0.93초(2초), 중첩 표준 앨범 집계의 첫 응답 0.78초(2초)와 전체 완료 1.90초(5초), 연도·도시 폴더의 첫 응답 0.27초(1초)와 전체
  완료 0.86초(5초. 비교 기준은 위 판정과 같다).

**판정: 통과(2026-11-26).** 앨범 목록의 새 주소는 성능 게이트(PRD §9.3)에 영향이 없다. 합성 사진·로컬 기준이고 SMB는 재지 않았다(위와 같다).

### R19 addendum (2026-11-27): 폴더 사진 목록 재사용 (tasks T205)

T204가 후보로 남긴 두 수정 가운데 첫째만 했다(사용자 요청 2026-11-27): 앨범 목록 요청 안에서 같은 폴더 구성원의 사진을 한 번만 읽고 정렬한다. 둘째(자손 앨범의 펼침 결과를 부모가 이어 붙임)는 하지 않았다. 항목, 개수, 순서, 포스터는 바뀌지 않는다.

**되풀이의 크기**(합성 사진 10,000장, 사용자 앨범 101개, 사용자 사진 아님). 목록 요청 하나(`album_entries`)에서 폴더 구성원을 읽는 횟수와 서로 다른 폴더 수를 합성 DB를 읽기 전용으로 세었다. `expand`와 같은 규칙으로 중첩을 따라간 계산이고, 깊이 5의 2,869는 위 프로파일의 호출 수와 같았다.

| 합성 세트 | 폴더 읽기 | 서로 다른 폴더 | `expand` 안의 앨범 펼침 |
|---|---|---|---|
| 깊이 1 | 401 | 137 | 101 |
| 깊이 3 | 961 | 117 | 311 |
| 깊이 5 | 2,869 | 98 | 1,120 |

깊이 5에서는 같은 폴더를 평균 29번 읽고 정렬한 셈이다. 프로파일(가짜 Kodi, 3.6초, 프로파일러 비용 포함)에서 `_folder_pictures`가 2.2초(`Picture` 469,000개를 만듦), `sorted`가 0.6초, `expand`의 자체 시간이 0.3초, `members_of`가 0.4초였다.

**정한 것**

- **무엇을 메모하나**: 읽은 행만이 아니라 앨범 순서(자연 경로 순서, 같으면 레코드 ID)로 정렬한 결과를 튜플로 메모한다. 프로토타입에서 깊이 5의 `album_entries` 시간이 수정 전의 약 36%(읽은 행만 메모)와 약 25%(정렬한 결과까지 메모)였다(깊이 1은 68%·61%, 깊이 3은 47%·39%). 같은 폴더를 조상마다 다시 정렬하는 것도 읽기만큼 낭비라서 뒤의 것으로 했다.
- **얼마나 오래**: 목록 요청(`album_entries` 호출) 하나다. 호출마다 새 메모를 만들고 끝나면 버린다. 전역 캐시는 아니다. 서비스 프로세스가 오래 살고 스캔이 폴더 내용을 바꾸므로 오래된 목록을 줄 수 있다. T202의 정렬 키 캐시는 경로 문자열만의 순수 함수라 전역이어도 안전했다는 점이 다르다.
- **어디에**: `domain/albums.py::expand`의 선택 인자 `folder_cache`(호출자 몫의 사전, 별칭 `FolderCache`). 안 주면 아무것도 기억하지 않으므로 `resolve_album`, 저장, 계획, 슬라이드쇼, 도구는 비용까지 그대로다. 같은 DB 상태와 같은 Source 루트로 읽는 호출끼리만 같은 캐시를 써야 한다(docstring에 적었다). `expand_standard`가 이를 넘기고 `album_entries`가 호출마다 하나를 만들어 모든 `expand_standard`에 준다.
- 메모리 상한은 두지 않았다. 요청이 끝나면 풀리고, 합성 세트에서 메모가 쥔 것은 폴더 137·117·98개와 사진 항목 28,880·26,320·23,840개다.

**결과(가짜 Kodi 위, 합성 DB 복사본, `album_entries` 한 번, 중앙값 5회)**

| | 깊이 1 | 깊이 3 | 깊이 5 |
|---|---|---|---|
| 수정 전 | 0.44초 | 0.86초 | 2.32초 |
| 수정 뒤 | 0.28초 | 0.34초 | 0.58초 |
| 폴더 읽기(수정 전 → 뒤) | 401 → 137 | 961 → 117 | 2,869 → 98 |
| 요청 하나의 최대 메모리(`tracemalloc`) | 3.2 → 8.0 MB | 6.6 → 8.2 MB | 13.4 → 9.4 MB |

- 수정 뒤 폴더 읽기는 서로 다른 폴더 수와 같다.
- 결과가 같다: 세 깊이 모두 모든 앨범의 공개 ID·개수·ID 순서(`album_entries`)와 `album_list`의 sha256이 수정 전 코드(커밋 `005f319`)와 같았다.
- 깊이 1·3에서는 최대 메모리가 늘고 깊이 5에서는 줄었다. 깊이 5에서 준 까닭은 프로파일하지 않았다.
- Kodi에서의 실측은 아래에 적었다. 측정 전의 추정은 깊이 5의 앨범 목록이 T223의 콜드 4.72초, 웜 4.11초에서 모델이 줄인 1.7초를 뺀 콜드 3.0초, 웜 2.4초 안팎이었다.

**Kodi 실측(2026-11-27, 사용자 요청)**: T205를 넣은 코드(작업 트리 깨끗. 이 문서를 담은 커밋의 코드와 같다. 결과 파일의 `code:` 줄에 적힌 `202af76`은 문서와 합치기 전의 해시다)로 깊이 5·3·1을 3회전씩, 모두 9회전을 쟀다. `round.sh`의 복사본을 썼고 결과는 이전 파일을 덮어쓰지 않으려고 `~/picturelib-perf/results-stage2/t205/`에 뒀다. 조건은 T217·T223과 같다(창 모드 Kodi 21.3.0, 회전마다 캐시를 비우고 Kodi를 새로 띄워 홈 화면에서 61초 뒤 콜드 1회, 웜 10회). 회전마다 CPU 유휴율이 93~99%였고, 9회 모두 Kodi가 정상 종료했으며, 로그에 Traceback과 애드온의 warning·error가 없었다(Kodi 자체의 오류 5줄(DBus, 애드온 폴더 읽기)은 9개 로그에 똑같다). 아래는 앨범 목록(`id=system.all-albums`, 110개)의 3회전 중앙값이고 괄호는 최댓값이다. 수정 전 값은 T217(`list=all`)이다.

| | 수정 전 콜드 | 수정 뒤 콜드 | 변화 | 수정 전 웜 | 수정 뒤 웜 | 변화 |
|---|---|---|---|---|---|---|
| 깊이 1 | 2,723 (2,749) ms | 2,570 (2,573) ms | −153 ms (−5.6%) | 2,117 (2,276) ms | 1,918 (1,948) ms | −199 ms (−9.4%) |
| 깊이 3 | 3,176 (3,206) ms | 2,619 (2,645) ms | −556 ms (−17.5%) | 2,558 (2,593) ms | 2,005 (2,102) ms | −553 ms (−21.6%) |
| 깊이 5 | 4,686 (4,703) ms | 2,882 (2,889) ms | −1,804 ms (−38.5%) | 4,084 (4,130) ms | 2,306 (2,409) ms | −1,778 ms (−43.5%) |

- 깊이 5를 T223(`id=` 주소, 콜드 4,718 (4,730) ms, 웜 4,112 (4,180) ms)과 견주면 콜드 −1,836 ms(−38.9%), 웜 −1,806 ms(−43.9%)다. 깊이 1·3의 수정 전 값은 `list=all` 주소로 쟀지만 같은 목록이고 주소 분기의 비용은 같았다(T223: 깊이 5에서 +0.7%).
- **효과가 가짜 Kodi 위의 계산과 거의 같다.** `album_entries`가 줄인 시간은 가짜 Kodi 위에서 0.16·0.52·1.74초(깊이 1·3·5)였고, Kodi에서 목록이 줄어든 시간(콜드)은 0.15·0.56·1.80초(T217 대비)다. 측정 전 추정(깊이 5에서 콜드 3.0초, 웜 2.4초)은 조금 비관적이었다(실측 2.88초, 2.31초).
- **잡음보다 크다.** T205가 건드리지 않는 네 행(첫 앨범과 큰 앨범의 첫 응답·전체 완료)은 T217 대비 −2.8~+0.9%, T223 대비 −1.1~+0.4%만 움직였다. 앨범 목록 행의 가장 작은 변화(깊이 1 콜드 −5.6%)도 이 범위 밖이고, 수정 뒤 세 회전이 수정 전 세 회전과 겹치지 않는다(깊이 1 콜드 2,535·2,570·2,573 ms 대 2,749·2,683·2,723 ms, 웜 1,921·1,916·1,918 ms 대 2,119·2,117·2,096 ms).
- **남은 시간은 깊이와 거의 무관하다.** Kodi 콜드 값에서 가짜 Kodi 위의 `album_entries` 시간을 빼면 수정 전 2.28·2.32·2.37초, 수정 뒤 2.29·2.28·2.30초(깊이 1·3·5)로 거의 일정하다. 깊이에 따라 늘던 앨범 펼침 비용은 이제 작고(깊이 5에서 0.58초), 남은 약 2.3초는 요청의 다른 부분이다(Kodi와 JSON-RPC 왕복, 항목 110개 만들기 등으로 짐작하나 프로파일하지 않았다). 두 값은 조건이 달라(가짜 Kodi 위 중앙값 5회 대 실제 Kodi 콜드) 대략의 비교다.
- **판정(PRD §9.3): 통과.** 앨범 목록은 최악 2.89초로 목표 10초 안이다(수정 전 4.70초). 다른 행은 코드가 같아 그대로이고 목표 안이다(첫 응답 최악 0.74초/목표 2초, 전체 완료 최악 1.91초/목표 5초). 합성 사진·로컬 기준이고 SMB는 재지 않았다.

**남은 비용(깊이 5, 수정 뒤, 프로파일 0.99초(프로파일러 비용 포함), 프로파일 없이 0.58초)**: `members_of` 1,120번이 0.38초(앨범 구성원과 대표 레코드 조회), `expand`의 사진 거르기 루프가 자체 0.24초, `_member_pictures` 0.15초, `_folder_pictures` 98번 0.11초, 시스템 앨범 개수 0.10초다. 앞의 둘은 앨범 펼침이 1,120번인 데서 나오고 후보의 2번(자손 펼침 재사용)이 줄일 몫이다. 이제 절대값이 작고(전체 0.6초 안팎), 2번은 `expand`의 핵심 규칙(FR-026·028)을 건드리며 하위 앨범의 목록을 부모가 쓸 때까지 들고 있어야 해서 T203이 둔 "한 번에 한 앨범의 목록만 보관"이라는 메모리 상한이 풀린다. 지금은 하지 않는다.

**시험과 변경 실험**: tasks T205에 적었다(시험 15개, 변경 실험 6종을 모두 시험이 잡음).

### R19 addendum (2026-12-04): 릴리스 전 로컬 지표 재측정 (release.md R-3)

T205(11-27) 뒤의 변경(스마트 앨범, 자동 업데이트, 내보내기·가져오기, T242)은 재지 않았으므로, 사용자 결정(2026-12-04)으로 PRD §9.3의 **로컬 지표만**
다시 쟀다. 목표는 바꾸지 않았다. SMB는 재지 않았다.

**조건**

- 코드는 커밋 `f63615a`의 `resources/lib`다(그 뒤 작업 트리의 변경은 시험, 문구, 도구, 문서뿐). 개발 PC의 Kodi 21.3, 창 모드.
  CPU idle 95~99%, 사용 가능 메모리 4.11~4.28 GB. 깊이 5의 1·2회전에는 docker가 CPU를 약 6% 썼다.
- **1단계**: 새 측정 프로필 `~/picturelib-perf/stage1-r3`(`prepare_profile.py`), 로컬 Source `photos`. T084의 절차(회전마다 콜드 시작 두 번)
  그대로 3회전이고, 손으로 하던 조작을 스크립트가 했다(컨텍스트 메뉴의 재귀 스캔은 JSON-RPC 입력, 화면이 꺼지지 않게 `xset s reset`).
  합성 트리에는 11-23의 긴 이름 시험 폴더(`set-001/set-006/set-031/모음-999`, 파일 1개)가 남아 있어 10,001장·157폴더다(T084는 10,000장·156폴더).
- **2단계**: T205와 같은 `round.sh`의 복사본으로 깊이 5·3·1을 3회전씩. 측정용 DB는 스키마 v1이라 지금 코드로 v2로 올린 사본
  (`stage2-albums-v2/`)을 써서 마이그레이션 시간이 섞이지 않게 했다.
- 처음 돌린 1단계 1회전은 `measure.py`의 `--leaf`에 상대 경로를 줘서 맨 아래 폴더 두 경로가 0건이었다. 그 회전은 버리고 다시 쟀다.
- 점검: `kodi.log` 15개에 애드온의 warning·error는 0줄이다. 화면 동기 대기(`sync sleep`)는 최대 16.5 ms로 화면 정지에 의한 오염은 없다.
- 결과와 스크립트는 `~/picturelib-perf/results/r3-20261204/`(`stage1.py`, `run-all.sh`, `analyze.py`, `summary.txt`)와
  `~/picturelib-perf/results-stage2/r3-20261204/`에 있다.

**1단계 결과**(3회전 중앙값(최댓값), ms. 조회는 §9.3대로 클라이언트 왕복이고 콜드 값)

| 지표 | 경로 | 이번 | 2026-11-14 |
|---|---|---|---|
| 처음 스캔(빈 DB) | `scan.total` | 6,802 (6,817) | 6,502 (6,580) |
| 다시 스캔(변경 없음) | `scan.total` | 619 (621) | 531 (537) |
| 스캔 중 UI 응답 불가 최대 | GUI 탐침 | 17.2(기준선 최대 40.8) | 17.7(기준선 최대 40.2) |
| 시스템 앨범만 있는 목록 | `albums?id=system.all-albums` 9개(11-14는 `/v1/albums` 5개) | 956 (965) | 921 (928) |
| 첫 응답(`limit=20`) | `all-media` | 284 (286) | 291 (294) |
| | `recently-added` | 235 (236) | 228 (235) |
| | 맨 아래 폴더 | 284 (298) | 296 (300) |
| 전체 완료 | `all-media`(10,000개) | 1,717 (1,739) | 1,709 (1,744) |
| | `recently-added` | 247 (247) | 248 (256) |
| | 맨 아래 폴더 | 243 (245) | 251 (256) |
| | Source 루트 | 314 (320) | 329 (332) |
| | `lastfolders` | 259 (264) | 270 (271) |
| | `dates` | 248 (255) | 263 (272) |
| 폴더 유효성 검사(서버 쪽 최댓값) | `validity.folder` | 콜드 60.3(n=417), 웜 3.8(n=4,170) | 콜드 52.8, 웜 5.3 |

서버 쪽 `PERF lookup.request` 중앙값도 T084와 같은 수준이다(앨범 목록 콜드 758, 웜 350. `all-media` 콜드 1,220, 웜 981. 작은 경로의 웜 38~104).

**2단계 결과**(클라이언트 왕복. 콜드는 3회전 중앙값(최댓값), 웜은 회전별 중앙값 셋의 중앙값(10회 × 3회전 중 최댓값), ms. 직전 값은 앨범 목록은
T205, 나머지 행은 T217)

| 지표 | 깊이 | 콜드 | 웜 | 직전 콜드 | 직전 웜 | 결과 수 |
|---|---|---|---|---|---|---|
| 앨범 목록 | 1 | 2,613 (2,637) | 1,957 (1,982) | 2,570 (2,573) | 1,918 (1,948) | 110 |
| | 3 | 2,636 (2,696) | 2,097 (2,228) | 2,619 (2,645) | 2,005 (2,102) | 110 |
| | 5 | 2,899 (2,941) | 2,328 (2,345) | 2,882 (2,889) | 2,306 (2,409) | 110 |
| 위 앨범 첫 응답(`limit=20`) | 1 | 301 (307) | 276 (283) | 269 (288) | 250 (259) | 20 |
| | 3 | 456 (474) | 436 (516) | 430 (437) | 407 (416) | 20 |
| | 5 | 771 (772) | 724 (736) | 731 (735) | 692 (704) | 20 |
| 큰 앨범 첫 응답(`limit=20`) | 1 | 619 (630) | 620 (628) | 597 (614) | 588 (601) | 20 |
| | 3 | 635 (658) | 627 (827) | 586 (597) | 585 (601) | 20 |
| | 5 | 628 (644) | 617 (633) | 595 (606) | 583 (600) | 20 |
| 위 앨범 전체 완료 | 1 | 334 (336) | 319 (338) | 304 (311) | 290 (316) | 579 |
| | 3 | 1,115 (1,137) | 1,052 (1,136) | 1,101 (1,109) | 998 (1,031) | 4,363 |
| | 5 | 1,921 (1,937) | 1,791 (1,807) | 1,882 (1,882) | 1,759 (1,782) | 9,488 |
| 큰 앨범 전체 완료 | 1 | 1,843 (1,853) | 1,762 (1,788) | 1,840 (1,856) | 1,729 (1,791) | 10,000 |
| | 3 | 1,767 (1,827) | 1,805 (1,853) | 1,750 (1,757) | 1,749 (1,773) | 10,000 |
| | 5 | 1,733 (1,748) | 1,774 (1,796) | 1,698 (1,711) | 1,739 (1,760) | 10,000 |

**판정(PRD §9.3, 로컬): 모두 통과.**

| 지표 | 목표 | 이번 최댓값 |
|---|---|---|
| 앨범 첫 목록 표시, 시스템 앨범만 | 2초 | 0.96초 |
| 앨범 첫 목록 표시, 중첩 표준 앨범 101개 | 10초 | 2.94초 |
| 전체 스캔, 처음 / 다시 | 20초 / 2초 | 6.8초 / 0.62초 |
| 스캔 중 UI 응답 불가 | 100 ms | 17 ms |
| 시스템 앨범·폴더 목록 집계, 첫 응답 / 전체 완료 | 1초 / 5초 | 0.30초 / 1.74초 |
| 중첩 표준 앨범 집계, 첫 응답 / 전체 완료 | 2초 / 5초 | 0.83초 / 1.94초 |
| 폴더 유효성 검사 | 200 ms | 60 ms |

**이전보다 느려진 곳.** 다시 스캔은 531 → 619 ms(+17%), 처음 스캔은 +5%다. 2단계의 첫 응답·전체 완료 행은 콜드 중앙값이 T217보다
3~49 ms(최대 +12%) 크고, 앨범 목록은 T205보다 0.6~1.7%(깊이 3의 웜은 4.6%) 크다. 웜의 단발 최댓값 827 ms(깊이 3, 큰 앨범 첫 응답) 하나가
있다. 원인은 프로파일하지 않았다. 모두 목표에서 멀어 고치지 않는다.

재지 않은 것: SMB, T217의 연도·도시 폴더와 최악의 경우(§9.3에 따로 행이 없다), 실제 카메라 사진.

## R20. tasks에서 쓰는 Kodi API와 infobool 확인

tasks.md가 기대는 Kodi 동작을 20.5-Nexus 소스로 확인했다(2026-11-09, `/speckit-analyze` C1).

| 항목 | 결과 | 근거 |
|---|---|---|
| `addon.xml`의 `xbmc.python` 의존 버전 | Kodi 20은 `3.0.1`을 제공한다 | `addons/xbmc.python/addon.xml` (`version="3.0.1"`) |
| 컨텍스트 메뉴 `visible` 조건이 가리키는 항목 | 메뉴를 연 항목으로 평가한다. `ListItem.*`은 그 항목이다 | `CContextMenuItem::IsVisible`가 `m_infoBool->Get(INFO::DEFAULT_CONTEXT, &item)` 호출(`xbmc/ContextMenuItem.cpp`) |
| `ListItem.IsFolder`, `ListItem.Property(<이름>)` | 유효한 infobool·infolabel | `GUIInfoManager.cpp` `listitem_labels`의 `isfolder`, `property` |
| `Window.IsActive(pictures)` | `pictures`는 `WINDOW_PICTURES`로 번역된다 | `xbmc/input/WindowTranslator.cpp`, `GUIInfoManager.cpp`의 `isactive` |
| 컨텍스트 메뉴 스크립트의 대상 항목 | `sys.listitem`에 `xbmcgui.ListItem`으로 들어온다 | `ContextItemAddonInvoker.cpp`의 `PySys_SetObject("listitem", ...)` |
| JSON-RPC `Addons.ExecuteAddon` | `addonid`, `params`, `wait`를 받는다 | `xbmc/interfaces/json-rpc/AddonsOperations.cpp` `ExecuteAddon` |
| `DialogProgressBG.isFinished()` | 있다 | `xbmc/interfaces/legacy/Dialog.h` |
| `Dialog().yesno(..., autoclose=ms)` | 있다. 기본은 자동으로 닫지 않음 | `xbmc/interfaces/legacy/Dialog.h` |

- **Tier 2 확인 필요**: 컨텍스트 메뉴 표시 조건 전체 식이 Picture 창의 폴더·파일·플러그인 앨범 항목에서 기대대로
  보이고 숨는지(quickstart §4 "컨텍스트 메뉴 표시 토글" 확인과 함께).

### R20 addendum (2026-11-16): Tier 2 버그, `xbmcgui.REMOTE_0`

**증상.** US3 앨범 목록 슬라이스(T095) 뒤 처음 켠 실제 Kodi 21.3(애드온 0.1.0, 로컬 측정 프로필)에서 서비스가 시작할 때 죽었다:
`service.py` → `picturelib.entry` → `kodi/window.py:19 REMOTE_0 = xbmcgui.ACTION_REMOTE_0` → `AttributeError: module 'xbmcgui' has no attribute 'ACTION_REMOTE_0'`.
`entry`가 앨범 목록을 import하므로 애드온 전체(서비스, 플러그인, 스크립트, 컨텍스트 메뉴)가 불러와지지 않았다.

**원인(Kodi 소스).** 숫자 키 액션의 이름은 `REMOTE_0`~`REMOTE_9`(값 58~67)이고 `ACTION_` 접두사가 없다. `xbmc/input/actions/ActionIDs.h`가 선언하고
`xbmc/interfaces/swig/AddonModuleXbmcgui.i`의 `%include "input/actions/ActionIDs.h"`가 `xbmcgui`로 내보낸다(20.5-Nexus와 21.3-Omega 모두 같다).
애드온이 쓰는 나머지 상수(`ACTION_SELECT_ITEM`, `ACTION_HIGHLIGHT_ITEM`, `ACTION_PREVIOUS_MENU`, `ACTION_PAUSE`, `ACTION_NAV_BACK`, `ACTION_CONTEXT_MENU`)는 두 버전에 모두 있다.

**테스트가 놓친 이유.** 손으로 만든 `xbmcgui` 가짜(`tests/fakes/xbmcgui.py`)가 실제 Kodi에 없는 `ACTION_REMOTE_0`을 정의해서 코드와 가짜가 같은 틀린 이름에 동의했다.
Tier 1 게이트 4종은 통과했으므로 가짜와 실제 Kodi API의 대응은 게이트로 지켜지지 않는다.

**수정(TDD).** ① 가짜를 실제 이름 `REMOTE_0`으로 바꿔 import 오류로 테스트 12개 모듈이 수집에 실패하는 것을 확인했다(사용자의 로그와 같은 오류). ② `kodi/window.py`를 `xbmcgui.REMOTE_0`으로 고쳤다.
③ 가짜가 `ACTION_REMOTE_0`을 다시 제공하지 않도록 `tests/unit/test_fakes_xbmcgui.py::test_remote_number_key_action_uses_kodi_real_name`을 더했다. 게이트 4종 통과(2543개).

**같은 종류의 오류 점검(소스 대조, 2026-11-16).** UI 코드(`kodi/window.py`, `kodi/ui.py`, `ui/*.py`)가 부르는 Kodi API를 20.5-Nexus와 21.3-Omega의 `xbmc/interfaces/legacy/*.h`와 대조했다.
메서드 이름은 모두 있다: `Dialog`(`select`, `multiselect`, `contextmenu`, `yesno`, `yesnocustom`, `ok`, `input`, `numeric`, `notification`, `browse`), `DialogProgress`·`DialogProgressBG`(`create`, `update`, `iscanceled`, `close`),
`Window*`(`getControl`, `getFocusId`, `setFocusId`, `doModal`, `close`, `onAction`), `ControlList`(`getSelectedPosition`, `getListItem`, `addItem`, `selectItem`, `reset`), 컨트롤(`setLabel`, `setImage`, `setSelected`), `ListItem`(`setArt`, `setProperty`, `select`).
쓴 키워드 인자(`autoclose`, `preselect`, `defaultt`, `heading`, `message`)도 헤더의 인자 이름과 같다. `DialogProgress.update(percent, message)`와 `DialogProgressBG.update(percent, heading, message)`의 모양도 맞다.
**`WindowXMLDialog` 하위 클래스에 키워드 인자를 넘기는 방식**(`kodi/window.py`의 `show(..., **options)`)은 안전하다: `AddonModuleXbmcgui.i`가 `Window`, `WindowXML`, `WindowXMLDialog`, `WindowDialog`, `Dialog`의 생성자에
`python:nokwds`를 지정해서 생성자가 `PyArg_ParseTuple`로 위치 인자만 해석하고 `kwds`는 건드리지 않는다(`PythonSwig.cpp.template`). 그래서 하위 클래스의 `__init__`이 받는 추가 키워드 인자가 `__new__`에서 거부되지 않는다.
**남은 구조적 약점.** 가짜가 실제 API에 없는 이름이나 메서드를 제공해도 지켜 주는 테스트가 없다. 가짜의 모든 공개 이름을 Kodi 20.5와 21.3에서 뽑은 목록과 대조하는 검사가 해법이다(tasks T167).

**T167 완료(2026-11-19): 가짜와 운영 코드가 쓰는 Kodi API 이름 검사.**
- **데이터 파일** `tests/fakes/kodi_api.json`: 모듈 `xbmc`, `xbmcaddon`, `xbmcgui`, `xbmcplugin`, `xbmcvfs`에서 가짜가 제공하거나 운영 코드가 쓰는 상수·함수·클래스(메서드, 매개변수; 끝의 `=`는 선택 인자)와 항목마다 Kodi 소스 경로, swig 이름 변경·`nokwds`·생성 불가 클래스 메모를 적었다. 두 태그 `20.5-Nexus`와 `21.3-Omega`에서 모두 확인한 이름만 넣었다.
  출처(raw.githubusercontent.com, 기본 curl): `xbmc/input/actions/ActionIDs.h`, `xbmc/interfaces/swig/AddonModuleXbmc{,addon,gui,plugin,vfs}.i`, `xbmc/interfaces/legacy/`의 `ModuleXbmc*.h`, `Addon.h`, `Monitor.h`, `Dialog.h`, `Window*.h`, `Control.h`, `ListItem.h`, `InfoTagPicture.h`, `File.h`, `Stat.h`. 바인딩 규칙은 `xbmc/interfaces/python/PythonSwig.cpp.template`, `swig.cpp`, `swig.h`와 `tools/codegenerator/Helper.groovy`로 읽었다. 내려받은 소스는 스크래치 폴더에서 검색과 비교만 했고 실행하지 않았다.
  두 태그에서 뽑은 선언은 같다. 이 이름들에 닿는 차이는 swig `.i`의 `KeyIDs.h`/`Key.h` 파일명, `ActionIDs.h` 주석 배치, 무관한 `%nodefaultctor Settings` 한 줄뿐이다.
- **시험** `tests/unit/test_kodi_api.py`: 매개변수 규칙 표 시험, 가짜의 모든 공개 이름·매개변수가 데이터 파일에 있고 규칙을 지키는지(이름별), 가짜 객체의 시험용 속성은 `fake_*`로만 이름 붙였는지, 운영 코드 스캐너 표 시험, 실제 운영 코드 스캔(`resources/`와 진입점 4개를 `ast`로 훑어 `xbmc*` 이름과 보이는 키워드 인자가 데이터 파일에 있는지, 어긋나면 `파일:줄`을 알림). 가짜 전용 보조 함수는 `xbmc*` 가짜가 아니라 `fakekodi`에 둔다(`read_po`를 `xbmcaddon`에서 옮김).
- **Kodi 바인딩 동작(두 태그의 소스로 확인).** ① 매개변수가 0개인 메서드·생성자는 인자 해석 코드를 만들지 않아 Kodi가 넘긴 인자를 조용히 무시한다. ② `nokwds` 생성자(`Window`, `WindowXMLDialog`, `Dialog`)는 키워드 인자를 무시한다(`xbmcgui.Window(existingWindowId=...)`는 조용히 새 창을 만든다). ③ 첫 생성자가 public이 아닌 클래스는 파이썬에서 만들 수 없다(`Control`). ④ Kodi 클래스의 `__init__`은 모두 `dummy_tp_init`이고 인자는 `__new__`에서만 검사한다. 그래서 하위 클래스가 `super().__init__`에 여분 인자를 넘겨도 Kodi는 무시하고, 가짜만 이를 잡아낼 수 있다.
- **가짜를 조인 곳(각각 먼저 실패하는 사례로 드러남).** `xbmcgui.InfoTagPicture`를 `xbmc` 가짜로 옮김(Kodi에서는 `AddonModuleXbmc.i`). `Action()`은 인자 없음(기본 id -1). `ControlRadioButton`의 `getLabel` 삭제(Kodi에 없음). `Control()`은 `TypeError`, 나머지 컨트롤은 Kodi처럼 위치 인자(x, y, width, height와 있는 곳은 label·filename)가 필요하고 가짜 창은 생성자 없이 컨트롤을 만들며 `window_layouts`는 클래스를 담는다. `Window`·`WindowXMLDialog` 생성자 매개변수는 위치 전용. 이 때문에 기존 시험 4곳(`ControlList()` → `ControlList(0, 0, 400, 300)`)과 `read_po` 호출 1곳을 고쳤다(옛 너그러움이 Kodi 소스와 달랐다).
- **운영 코드에서 나온 것: `isMedia`.** `AlbumListWindow`와 `StandardManagerWindow`가 `WindowXMLDialog`의 `super().__init__`에 5번째 인자 `isMedia`를 넘기고 있었다. `isMedia`는 `WindowXML`에만 있고 `WindowXMLDialog`에는 없다(두 태그의 `WindowXML.h`, 생성자는 xmlFilename·scriptPath·defaultSkin·defaultRes). 실제 Kodi는 이 인자를 무시해서 동작에 영향은 없었고 Tier 2도 정상이었다. 가짜는 이 인자를 받아 주어 Tier 1이 몰랐다. T167을 둘 다 하기로 한 결정(사용자 2026-11-19)에 따라 두 창, 시험용 `Probe` 창, 가짜에서 `isMedia`를 지웠다(가짜를 먼저 엄격하게 하자 두 창을 여는 시험이 `TypeError`로 실패해 운영 코드의 잘못이 드러난 뒤 고쳤다). 그 밖에 운영 코드가 쓰는 `xbmc*` 이름과 키워드 인자는 모두 두 버전에 있다.
- **한계.** 상수 값은 검사하지 않고 이름만 본다. 운영 코드 스캔은 변수에 대한 메서드 호출(`self.getControl(...)` 등)과 위치 인자 개수를 정적으로 보지 않는다(엄격한 가짜가 시험이 거기 닿을 때 런타임에 잡는다). 가짜 모듈이 import한 이름(`xbmcplugin.ListItem` 등)은 가짜에서 접근할 수 있고 운영 코드 사용만 스캔이 잡는다.
- **테스트 먼저가 아니었던 부분:** 새 컨트롤 생성자가 설정하는 label과 image는 구현 뒤에 시험을 더했고(`test_label_control_built_in_python_shows_its_constructor_label`, `test_image_control_built_in_python_shows_its_constructor_image`), 각 동작을 빼면 실패함을 확인했다. 게이트 네 가지 통과(2985 passed).

**Add-ons → Picture add-ons에 PictureLib이 두 개 보이는 이유와 결정(2026-11-16, Tier 2 관찰, 21.3-Omega).** `CAddonsDirectory::GetScriptsAndPlugins("image")`(`xbmc/filesystem/AddonsDirectory.cpp`)는
`image`를 제공하는 플러그인 확장점을 먼저, 이어서 스크립트 확장점을 각각 한 항목으로 나열한다. 애드온이 두 확장점 모두 `<provides>image</provides>`로 선언했으므로(tasks T002) 항목이 둘이었다.
**실행으로 확인한 동작:** 첫째 항목(플러그인)은 설정 화면을, 둘째 항목(스크립트)은 앨범 목록 창(New·Edit·Delete 버튼)을 연다. 소스만 읽고 "두 항목이 같은 `plugin://` 경로를 가리켜 둘 다 설정을 연다"고 추정한 것은 틀렸다(항목 경로를 만드는
분기를 잘못 읽었다). 또 스크립트가 `provides` 없이 Program add-ons에 나온다는 추정은 `image`를 명시한 이 애드온에는 해당하지 않는다.
**결정(사용자, 2026-11-16):** 플러그인 소스의 `<provides>`를 지워 항목을 하나(스크립트)로 만들고, 그 항목이 앨범 목록이 아니라 **설정**을 열게 한다(인자 없는 스크립트 실행 = 설정 화면, `entry.py`).
`<provides>image</provides>`는 첫 번째 확장점(스크립트)에만 둔다. Program add-ons 쪽에는 나오지 않는 것을 사용자가 확인했다. 앨범 목록은 설정의 Album 범주 > "Open album manager" 버튼
(`RunScript(script.picturelib,action=albums)`)에서 연다. 플러그인 경로(`/v1/...`)는 그대로 쓸 수 있으나 `provides`로 플러그인을 나열하는 화면(스킨의 위젯 선택기 등)에는 나오지 않으므로 경로를 직접 지정해야 한다.
사진 창에서 `ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id=...)`로 앨범을 여는 것과 위젯이 `provides` 없이도 열리는지는 Tier 2(T098, quickstart Q5·Q9)에서 확인한다.

### R20 addendum (2026-11-17): 설정 화면의 구역·들여쓰기·제목 줄과 제외 glob 분리 (tasks T168)

사용자 요청(앨범 화면 Tier 2 확인 전): ① Library 범주를 Options와 Actions로 나누고 제목 밑에 선을 긋는다. 실행 버튼은 모두 Actions에 둔다(옵션과 실행이 섞인 다른 범주에도 같다). ② 하위 항목은 두 칸 들여쓴다.
③ "Glob patterns to exclude from scanning"을 "Exclude from scanning"으로 바꾸고 File(glob)·Path(glob) 하위 항목 둘로 나눈다. ④ "Delete empty albums automatically"를 Album 범주로 옮긴다. ⑤ "Number of recent and random items to show"를
"Number of items to show"로 바꾸고 recent·random 하위 항목으로 나눈다. 아래는 구현 전에 Kodi 21.3-Omega 소스에서 확인한 사실이다(`xbmc/settings/dialogs/GUIDialogSettingsBase.cpp`, `xbmc/settings/lib/*`, `xbmc/settings/SettingControl.cpp`,
`xbmc/addons/settings/AddonSettings.cpp`, `xbmc/addons/gui/GUIDialogAddonSettings.cpp`, `xbmc/utils/POUtils.cpp`, Estuary `SettingsCategory.xml`).

- **구역 제목과 밑줄.** `<group label="...">`의 `label`이 0보다 크면 그룹 위에 제목 줄(`AddGroupLabel`, Estuary에서는 컨트롤 14: 가운데 정렬, `font25_title`, 회색)이 생긴다. 구분선(Estuary 컨트롤 11)은 기본이 **제목 위**이고(첫 그룹은 숨김),
  그룹에 `<control type="title">`이 있어야 제목 **아래**(`separatorposition` 기본값 `bottom`, 소스의 `m_separatorBelowLabel = true`)로 간다. 애드온 설정 XML 로더는 `title` 컨트롤을 등록한다(`CAddonSettings`가 toggle, spinner, edit, button, list, slider, range,
  title, colorbutton을 등록). 그래서 두 구역 모두 `<control type="title"><separatorposition>bottom</separatorposition></control>`을 둔다.
- **하위 항목은 `parent`로 들여쓸 수 없다.** `CGUIDialogSettingsBase::AddSetting`은 `parent` 사슬이 있으면 라벨을 `Format(g_localizeStrings.Get(168), indentation, label)`(`"{0:s}- {1:s}"`)로 만든다. 들여쓰기 공백은 사슬이 **두 단계 이상**일 때만 붙으므로
  첫 단계 하위 항목은 들여쓰기 없이 `- 라벨`로 보인다. 또 `CSetting::IsEnabled`는 부모가 비활성이면 자식을 비활성으로 만든다. 그래서 `parent`를 쓰지 않고 **라벨 문자열 앞에 공백 두 칸**을 넣고(PO 파서는 따옴표 안의 앞 공백을 보존한다:
  `CPODocument::GetString`), 켜짐 조건이 있는 토글(`autoupdate_confirm_delete`, `location_geocode`)은 `<dependencies>`로만 비활성 조건을 둔다. 편집 상자 제목(키보드 입력 창)은 이 라벨(앞 공백 포함)을 그대로 쓰지만 가운데 정렬이라 거의 보이지 않는다.
- **값 없는 부모 줄은 만들 수 없다.** 요청한 "Exclude from scanning"과 "Number of items to show"는 값이 없는 부모다. 대화상자에는 글자만 보이는 `label` 컨트롤 분기가 있지만 애드온 설정 로더는 `label` 컨트롤을 **등록하지 않아**(`CreateControl`이
  nullptr, "unable to create new control") 새 형식 `settings.xml`에서 쓸 수 없다(`CSettingControlLabel`은 옛 형식의 `lsep` 변환에서만 만들어진다). 그래서 부모 줄은 `type="action"`, `<enable>false</enable>`, `<data>` 없음인 설정 하나로 만든다
  (`exclude_heading`, `count_heading`). 비활성 컨트롤은 포커스를 받지 않고 회색으로 보일 것이다. 이 모양은 소스로만 확인했으나 **실제 Kodi에서 2026-11-24 사용자가 확인해 기대와 같았다**(quickstart "설정 화면 구조" 행, T098). 모양이 나쁘면 구역 제목(`<group label>`)으로 바꾸는
  방법이 있으나 Options·Actions와 같은 모양이 된다.
- **제외 glob 분리의 의미(사용자 결정 2026-11-17).** File(glob)은 기존 `exclude_globs`와 같은 규칙(기본값 포함)으로 파일에 대조한다. Path(glob)은 폴더에 대조하고 맞는 폴더 아래의 사진을 하위 폴더까지 모두 제외한다. `/` 없는 패턴은 폴더 이름(어느 깊이든),
  `/` 있는 패턴은 소속 Source 루트 기준 폴더 상대 경로, 맨 앞 `/` 하나는 루트 고정, Source 루트 폴더 자체는 대조하지 않는다. 문법(`*`, `?`, `[...]`, `**`)과 잘못된 패턴 처리는 두 설정이 같고, 잘못된 패턴은 한 알림으로 알린다. 경로 패턴 끝의 `/` 하나는 떼고 비교한다(사용자 결정,
  `raw/` = `raw`, `/2024/raw/` = `/2024/raw`; 뗀 다음에 `/` 유무로 이름 대조와 경로 대조를 가른다. 파일 glob에는 없는 규칙). 이전 설정 `exclude_globs`는 이전 값을 가져오지 않는다(0.1.0 릴리스 전).

**R20 addendum 후속(2026-11-17, 같은 날 두 번째 요청).** ① 모든 범주에 "Options" 구역 제목을 둔다(Tools 포함). ② 하위 항목 라벨은 `  - 라벨`(공백 두 칸, `- `)로 한다. Kodi가 `parent`로 붙이는 "- "는 들여쓰기가 없고 비활성 부모 줄의 자식을
비활성으로 만들므로 라벨 문자열에 직접 넣는다. ③ 값 없는 부모 줄을 **활성 상태의 무동작 실행 설정**으로 바꿨다. 비활성 줄의 글자색은 스킨의 `disabledcolor`(Estuary는 회색)라서 애드온 설정으로 바꿀 수 없고, 활성 줄은 다른 옵션과 같은 글자색이다.
`CAddonSettings::OnSettingAction`은 실행 데이터가 비면(`actionData.empty()`) 바로 반환하므로 OK를 눌러도 아무것도 하지 않는다(소스, 21.3-Omega). 대신 커서가 이 줄에 멈춘다. ④ **구분선 두께는 애드온이 정할 수 없다.**
`CGUIDialogSettingsBase::AddSeparator`는 스킨의 구분선 컨트롤(Estuary `SettingsCategory.xml`의 `<control type="image" id="11">`, 높이 3, `dialogs/separator-grey.png`)을 복제할 뿐이고, 애드온은 `<control type="title">`로 위치
(`separatorposition`)와 숨김(`hideseparator`)만 고를 수 있다. 얇게 하려면 ⓐ스킨 파일의 높이를 고치거나(모든 설정 화면과 모든 애드온에 적용되고 스킨 업데이트 때 되돌아간다. 개발 PC에서 모양만 시험하는 용도), ⓑPictureLib 설정 화면을
직접 만든 창으로 대체하는 방법이 있다(설정 저장·읽기·의존 관계·모든 범주를 다시 만들어야 하는 큰 작업). 이번에는 하지 않았다.

### R20 addendum (2026-11-24): US2 Tier 2, 외부 조회 v1과 중첩 Source (tasks T079)

사용자가 개발 PC Kodi 21.3·Estuary에서 확인했다. 플러그인 목록(`plugin://script.picturelib/v1/…`)은 메뉴에 없고(PRD §7.1: 플러그인 확장점이 `<provides>`를 선언하지 않는다) Estuary에는 플러그인 경로를 직접 쓰는 위젯 선택기도 없어서, 목록은 Kodi의 TCP JSON-RPC(`Files.GetDirectory`, 위젯과 같은 요청)로 읽고 사진 창에는 `GUI.ActivateWindow`로 열었다. 도구는 모두 저장소 밖(scratchpad)에 있다.
- **계약 점검 14개 통과(`check_us2.py`, 읽기만).** `/v1/` 진입점 5개의 순서, `/v1/albums`의 시스템 앨범 5개 다음 사용자 앨범의 자연 정렬, `limit=20`과 등록 시각 내림차순(같으면 경로), 모든 사진의 개수가 DB의 사진 파일 수와 같고 같은 파일이 두 번 나오지 않음(레코드가 여럿인 중첩 Source 포함), 폴더 목록의 폴더 우선과 자연 정렬(이름이 같으면 경로로 가름: `photos`와 `Photos`가 루트에 둘 다 있을 때 `photos`가 앞), 연도 내림차순과 날짜 없음 마지막, 연도의 사진은 촬영 시각 오름차순, 국가·도시의 자연 정렬과 도시 없음 마지막, 어떤 항목에도 `://…@`가 없음. 점검 도구의 첫 판은 동명 폴더의 순서를 라벨로 가려 둘을 틀렸다고 했으나 계약(FR-053)은 경로로 가르므로 도구를 고쳤다.
- **Q5.** 위젯의 요청과 같은 `albums?id=system.recently-added&limit=20&reload=…`가 20개를 돌려주고, 스캔 뒤 `Window(Home).Property(PictureLib.LibraryVersion)`이 바뀌어(위젯이 `reload`로 다시 읽는 신호) 목록 맨 앞이 방금 등록한 여섯 장이었다. 위젯 화면은 Estuary에 선택기가 없어 못 봤다.
- **Q6.** 화면에서 `apple`, `Banana`, `IMG_2`, `IMG_9`, `IMG_10`, `m-1…`, `Zebra` 순서로 `IMG_9`가 `IMG_10`보다 앞이었다.
- **R19 플러그인 루트.** `plugin://script.picturelib/`를 열면 설정 화면이 첫 범주로 열리고 바쁨 표시와 겹치지 않으며 오류 알림이 없다. 닫으면 열기 전 사진 Source 화면으로 돌아온다. kodi.log에 `CGUIMediaWindow::GetDirectory(plugin://script.picturelib/) failed`가 error 수준으로 설정 화면을 닫은 뒤 한 줄 찍히는데, 디렉토리를 `succeeded=False`로 먼저 끝내는 설계의 결과다. 애드온 > 사진 애드온 목록에는 PictureLib이 하나만 보인다.
- **중첩 Source.** `n-photos`(`tier2-nest/Photos`)와 `n-trip`(`Photos/Trip`)을 등록하고 `n-photos`를 스캔하니 "추가 5파일"이고 DB에는 `Photos` 5건과 `Photos/Trip` 3건이 들어갔다(같은 파일 c, d, e가 두 레코드). 폴더 루트에 `Photos`와 `Trip`이 모두 나오고 `Photos` 아래에도 `Trip`이 나온다. `n-trip`을 제거하자 루트에서 `Trip`이 사라졌지만 `Photos`를 통해 5장이 모두 그대로 보였고, 라이브러리 정리는 `Trip` 소속 3레코드만 삭제했다. Kodi UI의 소스 제거는 첫 시도에서 반영되지 않았다(Kodi가 `sources.xml`과 메모리에서 아직 가지고 있었다). 한 번 더 하자 반영됐다. 애드온의 문제가 아니다.
- **Q8(로컬로 흉내).** Source `mp2`의 한 부분 폴더 이름을 바꿔 접근 불가를 만들자 "모든 사진"이 9,581 → 9,579로 줄고 그 폴더는 비어 보였으며 레코드는 그대로였고, 이름을 되돌리자 다시 나타났다(PRD §7.9, AC 8). 로그에는 `validity: cannot list …` 디버그 줄이 한 줄이다. 폴더 목록이 비어도 알림은 뜨지 않았다(알림은 앨범을 열었을 때와 네트워크 Source 용). SMB 서버를 실제로 끄는 확인은 T131 Q19a와 함께 한다.
- **R12.** 2026-11-23: 사진 정보 창에 해상도와 촬영 시각만 보이는 것은 알려진 한계다(`InfoTagPicture`에 그 둘만 넣는다).
- **Q7.** 사용자 결정으로 PoC C2·C4와 Q4 점검으로 갈음하고 US4 Tier 2(T111)에서 SMB 재생과 함께 확인한다.

### R20 addendum (2026-11-26): 설정 창의 설명 영역과 컨텍스트 항목 순서 (tasks T208, T209)

- **설명 영역(Kodi 21.3 소스, Estuary 21.x)**: Estuary의 `DialogAddonSettings.xml`에는 id 6 텍스트 상자 "description area"가 있다(`top` 815, 좌우 50, 높이 70,
  `font12`, 양쪽 맞춤, 자동 스크롤). `CGUIDialogSettingsBase`는 범주 단추나 설정 컨트롤로 포커스가 옮겨질 때 그 `category->GetHelp()` 또는
  `setting->GetHelp()`를 이 영역에 쓴다. `help`는 `ISetting::Deserialize`가 `QueryIntAttribute`로 읽으므로 `label`처럼 **숫자 문자열 ID**다. `help`가 없으면
  (`ISetting::m_help`의 기본값 -1) `SetControlLabel`이 영역을 빈 글자로 만든다. 제목 줄과 실행 버튼도 `<setting>`이라 `help`를 가질 수 있다. 그래서 모든 범주와 설정에 `help="라벨 번호 + 50"`을 달고
  문구를 번역 파일 30650~30678에 둔다. 영역은 스킨의 것이라 높이·글꼴·위치는 애드온이 바꿀 수 없고, Estuary가 아닌 스킨은 영역이 없을 수 있다.
  문구는 한 줄 폭이 넘으면 두 번째 줄로 흘러가며(대략 150자까지를 두 줄로 본다) 더 길면 자동 스크롤한다.
- **하위 옵션**: "슬라이드쇼에서 비디오 제외"를 메뉴 토글(`menu_slideshow`)의 하위 항목으로 두고 `<dependency type="enable" setting="menu_slideshow">`로
  메뉴 토글이 꺼지면 비활성으로 한다(다른 하위 토글과 같은 방식, 2026-11-17 결정). 저장된 값은 건드리지 않는다.
- **컨텍스트 항목 순서(Kodi 21.3-Omega `ContextMenuManager::GetAddonItems`)**: 애드온 항목은 `m_addonItems`를 돌며 보이는 것만 담고, 메뉴
  "Manage" 하위 메뉴만 라벨로 정렬한다. 그래서 메인 메뉴에서는 애드온 안에서 `addon.xml`의 `<item>` 순서가 그대로 순서다. 사용자 결정(2026-11-26)으로
  "Recursive slideshow(PictureLib)"를 "PictureLib…" 앞에 두려고 `addon.xml`에서 슬라이드쇼 항목을 앞에 적었다.
- **설명 영역의 위치와 글자색은 `settings.xml`로 바꿀 수 없다(2026-11-26 사용자 요청, 소스로 두 번 확인)**: Estuary `DialogAddonSettings.xml`에서 id 6 "description area"는
  대화 상자 전체 폭에 걸친 텍스트 상자다(`left`·`right` 50, `top` 815, `height` 70, `textcolor` `button_focus` = `FF12A0C7`). 범주 목록(id 3, 폭 400)·옵션 영역(id 5, 왼쪽 429, 폭 1060)·
  단추 상자(id 9000, 왼쪽 1510)와 별개의 컨트롤이다. 이 배치는 Estuary의 선택이지 Kodi의 제약이 아니다(스킨이 좌표만 바꾸면 ② 아래에 둘 수 있다). 실행 중인 Tier 2 Kodi는
  `/usr/share/kodi/addons/skin.estuary` v4.0.0을 읽는다(kodi.log `load skin from`).
  - **`settings.xml`에는 방법이 없다(Kodi 21.3-Omega 소스)**: `settings.xml`이 읽는 요소·속성 전체(`SettingDefinitions.h`, `SettingControl.h`)에 위치·크기·색 속성이 없다(`help`는 문구의 번역 번호만 정한다).
    컨트롤 종류는 toggle, spinner, edit, button, list, slider, range, title, label, colorbutton이다. `CGUIDialogSettingsBase`는 설정 행을 스킨의 grouplist(id 5)에 넣으며 폭만 정하고,
    설명은 `SetDescription` → `SetControlLabel(CONTROL_SETTINGS_DESCRIPTION…)`로 id 6에만 쓴다. `title`·`label` 행은 ② 목록 안의 행이라 목록과 같이 스크롤되고 포커스를 따라 바뀌지 않는다.
  - **스킨 XML을 고치는 방법**은 사용자 PC의 스킨 설치를 건드리거나(Tier 2 프로필에 복사본을 두면 그 프로필만), 애드온이 설정 창을 직접 그려 Kodi 표준 설정 창을 버려야 한다. 둘 다 하지 않기로 했다.
  - **Python으로 실행 중에 옮기는 방법**: 소스상 `xbmcgui.Window(기존 창 번호).getControl(6)`(텍스트 상자 지원)과 `Control.setPosition/setWidth/setHeight`가 있어 서비스가 대화 상자가 열릴 때 좌표를 옮기는 것은 이론상 가능하다.
    그러나 텍스트 상자의 글자색을 바꾸는 메서드가 없고, 대화 상자가 열리는 시점을 잡는 폴링과 스킨별 좌표가 필요한 취약한 방법이라 채택하지 않았다(시험하지 않음).
  - **결정(2026-11-26, 사용자)**: 설명 영역은 스킨의 배치와 색을 그대로 따른다. 위치·색을 맞추는 일은 하지 않는다(스킨 복사본과 Python 방법 모두 채택하지 않음).
- **실제 Kodi 확인(2026-11-26, 사용자, quickstart Q13b ①~③)**: 슬라이드쇼 항목이 "PictureLib…" 앞에 오고, 설명 영역이 범주와 항목의 포커스를 따라 바뀌고, 메뉴 토글을 끄면
  "Exclude videos from slideshow"가 회색이 되는 것을 확인했다(Estuary 4.0.0, 영어 UI).
- **문구 변경(2026-11-26 사용자 요청)**: 30664 "앨범을 만들고 편집하고 삭제합니다."(영어 "Create, edit, and delete albums."), 30668 "재귀 슬라이드쇼에서 비디오 클립을 재생하지 않습니다."
  (영어는 같은 뜻으로 "Do not play video clips in recursive slideshows."). 30668에서 "뺀 개수를 알린다"는 설명은 뺐지만 동작(알림 30421)은 그대로다.

## R21. 앨범 노드와 연도·장소 탐색 규칙 (2026-11-26, tasks Phase 8a)

사용자가 시스템 앨범 일곱 개(All albums, System albums, User albums, Recently added albums, Random albums, Albums by years, Albums by places)를 요청했다.
이미 있던 것: 시스템 앨범 5개(PRD §7.6), 외부 경로 `/v1/dates`(촬영 연도, "날짜 없음" 폴더), `/v1/places`(국가 → 도시, "도시 없음" 폴더), 앨범 목록 창(System/User 그룹).
요청의 모호한 곳은 구현 전에 사용자에게 물었다(사용자 요청: "불명확한 부분이 있으면 반드시 미리 물어줘").

### 사용자 결정(질문 8개)

| 질문 | 결정 |
|---|---|
| 어디에 만드는가 | 폴더 트리(`/v1/albums` 루트)와 앨범 목록 창의 System 그룹 둘 다 |
| Recently added albums·Random albums | 사진이 아니라 앨범 N개(최근에 만든 사용자 앨범, 무작위 사용자 앨범) |
| System albums에 나오는 것 | 시스템 앨범 5개 + 노드 4개(All·System·User는 순환을 막으려고 뺀다) |
| 개수 N | 같은 설정값("표시할 항목 수"의 최근 추가·무작위)을 사진 앨범과 앨범 노드가 함께 쓴다 |
| `/v1/dates` | 새 규칙(대표 날짜 연도, "날짜 없음" 폴더 없음)으로 바꾼다 |
| `/v1/places` | 새 규칙(도시 폴더 → 사진, 국가·"도시 없음" 폴더 없음)으로 바꾼다 |
| 폴더 안 사진 정렬 | 최신 먼저(대표 날짜 내림차순). 폴더는 연도 최신부터, 도시는 이름순 |
| 같은 이름의 도시 | 나라까지 같아야 한 폴더. 이름이 겹치는 폴더만 "도시, 국가" |

### 내가 정한 것(사용자가 말하지 않아 기본값으로 정했다. 틀리면 바꾼다)

- Recently added albums는 생성 시각(`album.created_at`) 기준이고 사용자 앨범만 다룬다(시스템 앨범은 "추가"되지 않는다). Random albums도 사용자 앨범만 다룬다.
- 장소 노드는 PRD §7.14와 같은 조건(국가·도시가 보이는 설정)에서만 보인다. 연도·도시 폴더는 이미지와 비디오 클립을 모두 보인다(기존 `/v1/dates`와 같다).
- 앨범 목록 창에서 노드 행은 시스템 앨범 5개 뒤에 사용자가 말한 순서대로 온다. 노드 행의 수는 그 안의 항목 수이고 편집·삭제는 시스템 앨범처럼 막는다.
- `/v1/` 진입점 다섯 개(앨범, 폴더, last 폴더, 날짜, 장소)는 그대로다. 날짜·장소는 같은 경로를 연다.
- 노드는 DB 행이 아닌 코드의 고정 정의다(마이그레이션 없음). ~~공개 앨범 ID가 없다.~~ 공개 ID는 구현 뒤 사용자가 요청해 붙였다(아래 "R21 addendum: 노드 공개 ID").
- `/v1/places`에 `country`만 있는 요청과 `/v1/dates?year=unknown`은 더 이상 지원하지 않아 성공한 빈 목록이다.
- 문구(한국어): 모든 앨범, 시스템 앨범, 사용자 앨범, 최근 추가된 앨범, 무작위 앨범, 연도별 앨범, 장소별 앨범. 도시 충돌 이름 "도시, 국가".
- 구현 중 정한 것(tdd-agent, 사용자 확인 대기): 노드 행은 `album_type=system`이라 이름이 시스템 앨범처럼 약간 회색이다. 항목이 없는 노드 행도 알림 없이 연다(`30218`은 앨범의 사진에 대한 문구다). `list` 값은 대소문자를 구분한다. 도시 폴더는 표시 이름으로 정렬한다. System 그룹은 시작할 때 접혀 있으므로(2026-11-21 결정) 노드 행은 System 제목에서 OK로 펼쳐야 보인다.

### 설계

- 경로(계약 external-lookup §2): `/v1/albums` 루트는 노드 폴더 7개, ~~`?list=all|system|user|recent|random`은 앨범 폴더~~ 노드는 공개 ID `?id=system.all-albums` 등으로 열고(아래 addendum), 앨범 `?id=`는 그대로 사진 목록. 연도·도시 폴더 안은 기존 경로를 쓴다.
  계약의 호환성 정책(§6)은 0.1.0 공개 전이라 `/v2/` 없이 개정하고 그 사실을 §6에 적었다.
- 폴더 항목 속성 `picturelib.kind=node`와 ~~`picturelib.node`(`all`, `system`, …)~~ `picturelib.public_id`(노드의 공개 ID, 아래 addendum). 슬라이드쇼 컨텍스트 메뉴 조건은
  `picturelib.kind`가 비었거나 `album`일 때만 보이므로(R20) 노드·연도·도시 항목에는 나오지 않는다.
- **앨범 목록 창의 함정**: `_browse`/`_shows`는 열린 URL과 사진 창의 `Container.FolderPath`가 같은 동안만 "앨범을 보는 중"으로 본다(T199).
  노드는 한 단계 더 들어가므로(앨범 폴더 → 사진, 연도 → 사진) 그대로 두면 사용자가 폴더로 들어가는 순간 목록 창이 다시 열린다. 노드 행은
  `FolderPath`가 `plugin://script.picturelib/v1/`로 시작하는 동안을 "보는 중"으로 본다(`below`가 Pictures일 때 필요한 판정이다. 다른 창에서 열면 새 Pictures 창이 열리고
  판정이 창 종류만 본다). Back으로 노드 목록으로 돌아가는 동작은 Kodi의 창 이력에 맡기며 Tier 2(Q13c ②)에서 확인한다(2026-11-26 사용자 확인: 이상 없음. 아래 "R21 addendum: Tier 2 결과").
- 문자열: 노드 이름 30250~30256, 도시와 국가를 잇는 형식 30257(`{city}, {country}`). 30132 "No date"·30133 "No city"는 쓰지 않게 되므로 지운다(문자열 사용 검사).
  설정 설명 30665·30677·30678은 사진 수가 아니라 항목 수로 고친다.
- 성능: 앨범 목록 창은 열 때마다 `album_list`를 읽는다. 노드 행의 수(연도 수, 도시 수, 사용자 앨범 수)가 질의를 더하므로 구현 뒤 2단계 게이트의 앨범 첫 목록 표시(PRD §9.3)를 다시 잰다(T217).
  **통과(2026-11-26)**: 앨범 목록(110개)의 콜드 최댓값이 깊이 5에서 4.70초(목표 10초)이고 노드가 더한 값은 약 40~70 ms다. 시스템 앨범만 있는 목록은 0.96초(목표 2초).
  새 연도·도시 폴더는 사진 10,000장이 한 폴더에 몰려도 첫 응답 0.40초, 전체 완료 1.67초다(R19 addendum "2단계 재측정, 앨범 노드 뒤").

### R21 addendum (2026-11-26): 노드 공개 ID (사용자 요청, tasks T219~T223)

구현과 성능 재측정을 마친 뒤 사용자가 "앨범 노드 7개도 시스템 앨범 5개처럼 public id를 붙이는 방법으로 접근 경로를 만들자"고 했다. 처음 설계는 노드에 공개 ID를 두지 않고
`list=`와 `/v1/dates`·`/v1/places`로 열었다(위 "내가 정한 것"). 사용자가 이를 바꿨다.

**사용자 결정(질문 2개, 둘 다 권장안)**

| 질문 | 결정 |
|---|---|
| 공개 ID 이름 | 기존 시스템 앨범과 같은 `system.<영어 이름>`: `system.all-albums`, `system.system-albums`, `system.user-albums`, `system.recently-added-albums`, `system.random-albums`, `system.albums-by-years`, `system.albums-by-places` |
| 기존 `list=` | 없애고 `id=`로 대체(0.1.0 공개 전이고 앨범 노드는 커밋 전이라 쓰는 곳이 없다) |

**내가 전제로 둔 것(사용자가 따로 바꾸라고 하지 않았다. 틀리면 바꾼다)**

- `/v1/dates`와 `/v1/places`는 `/v1/` 진입점이라 그대로 둔다. `albums?id=system.albums-by-years`와 `/v1/dates`는 같은 연도 폴더 목록을, `albums?id=system.albums-by-places`와 `/v1/places`는 같은 도시 폴더 목록을 준다(장소가 숨겨지면 둘 다 빈 목록이고 경고는 없다).
- 노드는 DB 행이 아니라 코드의 고정 정의다. DB의 시스템 앨범 5개(`SYSTEM_ALBUMS`)와 스키마는 그대로이고 마이그레이션이 없다. 노드는 앨범이 아니라서 다른 앨범의 구성원이 될 수 없고 내보내지 않는다. 공개 ID는 코드의 상수다.
- 노드 항목은 앨범처럼 `picturelib.public_id` 속성을 갖고, 같은 일을 하던 `picturelib.node`는 없앤다(식별자가 둘일 이유가 없다). `picturelib.kind=node`는 그대로라서 슬라이드쇼 컨텍스트 메뉴 조건(R20)에는 영향이 없다.
- 노드 ID는 폴더 목록을 주므로 `limit`·`offset`·`year`·`country`·`city`를 무시한다(노드 루트와 옛 `list=`가 그랬다). 앨범 ID의 `limit`·`offset` 규칙은 그대로다.
- `list`는 이제 알 수 없는 매개변수라 무시된다. `albums?list=all`은 루트 목록과 같다(예전에는 시스템 항목과 사용자 앨범이었다). 공개 전이라 소비자가 없다.
- 성능 도구는 앨범 목록을 `albums?id=system.all-albums`로 분류한다(T221). 위 R19 addendum "2단계 재측정, 앨범 노드 뒤"는 이 변경 전 주소(`list=all`)로 쟀고 같은 목록이며 경로 분기만 바뀐다. 새 주소로는 T223에서 다시 쟀고(2026-11-26) 비용이 같았다(R19 addendum "노드 공개 ID 뒤의 재확인").

### R21 addendum (2026-11-26): Tier 2 결과 (tasks T218)

사용자가 Kodi를 다시 시작한 뒤 quickstart Q13c ①~⑥을 확인하고 "이상 없음"이라고 알렸다(개발 PC Kodi 21.3). 화면에서 본 것은 사용자의 보고이고, 아래는 같은 세션의
`kodi.log`(22:46~23:03, 프로필 `~/picturelib-perf/kodi`)에서 내가 요청·항목 수와 warning·error 줄(과 그 앞뒤)만 읽어 확인한 것이다.

- **열린 것(`lookup.request`, `v1/albums` 23건 모두 `ok=1`)**: 노드 공개 ID 7개가 모두 열렸고 항목 수는 기대와 같다: `system.all-albums` 14(시스템 앨범 5 + 노드 4 + 사용자 앨범 5),
  `system.system-albums` 9(5 + 4), `system.user-albums` 5, `system.recently-added-albums` 5, `system.random-albums` 5, `system.albums-by-years` 11,
  `system.albums-by-places` 98. 폴더 트리 루트(`/v1/albums`, `id` 없음)는 2번, 각각 7개다. 시스템 앨범 5개도 열렸다: `all-pictures` 9,601, `all-videos` 503,
  `recently-added` 100, `random` 100, `all-media` 10,000(사진과 비디오 10,104개 중 `limit` 기본값 10000에서 잘린 수다). 사용자 앨범 하나(83개)와 연도 폴더(`/v1/dates`) 2건도 열렸다.
- **PictureLib 자신의 줄**: warning은 하나다. `no album with public ID 'system.albums'`는 JSON-RPC로 연 없는 ID(`system.albums`) 1건에서 났고 계약대로 빈 목록과 경고다(요청은
  `items=0 ok=1`). PictureLib의 error는 없다.
- **Kodi 자체 줄(애드온 결함이 아니다)**: (a) 폴더 트리 루트에서 Back을 누르면 Kodi가 상위인 플러그인 루트 `plugin://script.picturelib/`를 연다. 루트는 설정 화면을 열고
  디렉토리를 `succeeded=False`로 닫는 설계라(`router.py` 문서, 2026-11-16 Tier 2) Kodi가 `GetDirectory - Error getting plugin://script.picturelib/`와
  `CGUIMediaWindow::GetDirectory(plugin://script.picturelib/) failed` error 두 줄을 남기고 설정 창이 뜬다. 같은 줄이 앞선 세션(20:46~21:13)에도 있다. (b) 사진 창의 Add-ons
  목록에서 PictureLib 항목에 포커스가 가면 `CreateLoader - unsupported protocol(script)` warning이 나온다(바로 뒤에 `GetImageHash - unable to stat url script://script.picturelib/`가
  붙으므로 항목 썸네일 해시를 읽는 Kodi의 줄로 본다).
- **확인하지 못한 것**: ①~④의 화면(System 그룹 행 수와 이름, Edit·Delete 알림, 연도 폴더에서 Back이 목록 창을 다시 여는지)은 로그에 남지 않아 사용자 보고에 의존한다. 위치 설정을 끈 상태
  (장소 노드가 빠지는지)는 로그에서 보이지 않는다(루트는 7개일 때만 열렸다). SMB Source는 이 확인에서 다루지 않았다.

### R20 addendum (2026-12-05, T146): 사진 정보 창의 파일 크기

- **관찰(실기, 합성 사진).** PictureLib 목록의 사진에서 정보 창을 열면 해상도, 촬영 시각과 Kodi가 파일에서 읽은 EXIF는
  나오지만 "파일 크기"가 "0.00 B"이고 "파일 날짜 / 시간" 줄이 없다. 같은 파일을 Kodi의 폴더에서 열면 102.4 kB와 파일
  날짜가 나온다.
- **원인(코드 확인).** 목록 항목에 크기와 날짜를 주지 않고(`kodi/plugin.py`), 라이브러리 스키마에는 파일 크기가 없다
  (`file_mtime`만 있다). Kodi가 이 값을 항목에서 가져오는 것은 소스로 확인하지 않았다.
- **상태.** 사용자 결정(2026-12-05)으로 스키마를 바꿔 고쳤다(아래 addendum, T252).

### R20 addendum (2026-12-05): 파일 크기 저장과 목록 항목의 크기 (T252)

- **Kodi(21.3-Omega 소스).** 정보창의 "파일 크기"(`SLIDESHOW_FILE_SIZE`)는 현재 슬라이드 항목의 `m_dwSize`이고,
  `CPicturesGUIInfo::SetCurrentSlide`는 목록 항목을 복사한다. Python에서 이 값을 주는 방법은
  `ListItem.setInfo("pictures", {"size": ...})`뿐이다. `ListItem::setInfo`의 pictures 갈래는 값을 문자열로 읽어
  `strtoll`하고, `size`는 사용 중단 경고 대상이 아니며 사진 정보 태그를 만들지 않는다(`exif:*`만 만든다). 그래서 동영상
  항목은 동영상으로 남는다.
- **결정.** 파일마다 크기를 목록 때 읽지 않고, 스캔이 `Files.GetDirectory`에서 이미 받는 크기를 저장한다(스키마 3,
  `picture.file_size`). 기존 레코드는 다음 스캔이 파일을 읽지 않고 채운다. 파일 날짜(`m_dateTime`)는 주지 않는다(요청에
  없고, 사진 창의 날짜 정렬에 영향을 줄 수 있다).
- **구현(tdd-agent).** 마이그레이션 단계 `add_file_size`, 스캔의 크기만 쓰기(`update_file_size`), 외부 목록과
  슬라이드쇼 목록의 사진·동영상 항목에 `setInfo`, 내보내기·가져오기의 선택 필드 `file_size`.
- **게이트.** ruff, format, mypy 통과, pytest 7084개 통과(Claude가 다시 돌림). 변경 실험 24종 가운데 23종을 시험이
  잡았고 남은 하나는 Kodi에서 결과가 같은 변경(크기 0을 주지 않음)이라고 tdd-agent가 보고했다(직접 다시 돌리지 않음).
- **실기(2026-12-05, 합성 시험 프로필, 라이브러리 12,226레코드).** 스키마 2 → 3으로 올라가고 직전 백업(버전 2)이
  생겼으며 레코드·앨범 수와 무결성은 그대로다. 첫 스캔: `perf` "갱신 10001파일" 6.4초, `smb-a`(2,080) 22.4초. 크기가
  채워진 로컬 10,017건이 디스크의 크기와 모두 같다. 남은 빈 크기 129건은 스캔하지 않은 Source다. 합성 사진의 정보창에
  "파일 크기 102.4 kB"(Kodi 폴더에서 연 것과 같음), 동영상 항목을 고르면 동영상이 재생된다.
- **남는 것.** "파일 날짜 / 시간" 줄은 PictureLib 항목에서 여전히 없다. 업그레이드 뒤 첫 스캔은 모든 파일을 "갱신"으로
  세고 라이브러리 버전을 한 번 올린다. 스키마 3 라이브러리는 이전 빌드가 열지 않는다(더 새 버전 알림).

### R20 addendum (2026-12-06): 제외 glob의 대소문자 설정 (tasks T257)

- **사용자 결정.** 설정 "스캔에서 제외" 아래 File (glob) 위에 "Case sensitive"(`exclude_case_sensitive`)를 두고, 기본값은
  꺼짐이다. 이 값이 File (glob)과 Path (glob)의 대조를 함께 정한다. File (glob)의 기본값은 `folder.jpg` 하나다.
  처음에는 기본값을 켜짐으로 시작했다가 같은 날 꺼짐으로 바꿨다. 켜짐이면 새 기본값 `folder.jpg`가 `Folder.jpg`를
  제외하지 못하기 때문이다(이전 기본값은 대소문자 세 가지를 따로 적었다).
- **구현.** `exclusions._compile`은 꺼짐일 때 `re.DOTALL | re.IGNORECASE`로 컴파일한다. NFC 정규화는 그대로다.
  Python의 `re.IGNORECASE`는 유니코드 문자열에서 문자 단위의 대소문자 접기를 하므로 `Ä`/`ä`도 같게 본다. 문자 집합도
  같은 규칙이다: `[a-c]`는 `B`와 맞고 `[!a-c]`는 `B`와 맞지 않는다. 이 동작은 `case_sensitive=False`일 때만이다. 두 컴파일
  함수의 인자 기본값은 켜짐(구분)으로 두어 설정을 읽지 않는 호출이 이전과 같게 했다. 설정을 읽는 곳은 스캔 하나다.
- **영향이 없는 것.** 제거할 때 만드는 제외 경로 목록은 동일성 키라서 이 설정과 관계없이 정확히 대조한다. 잘못된 패턴을
  알리고 무시하는 규칙(`[z-a]` 등)도 두 모드에서 같다.
- **게이트.** ruff, format, mypy 통과, pytest 7238개 통과(Claude가 다시 돌림). tdd-agent가 변경 실험 17종(플래그 무시,
  반전, 두 컴파일 함수 중 하나만 전달, 스캔이 설정을 읽지 않음 또는 한쪽에만 넘김, 기본값 뒤집기, 도움말 ID 등)을 모두
  시험이 잡는 것을 확인했다고 보고했다(직접 다시 돌리지 않음).
- **실기(2026-12-06, 프로필 `tier2-claude`, 합성 그림).** 설정을 건드리기 전에 애드온이 읽은 값이 꺼짐, `folder.jpg`, 빈 Path다.
  Library 범주에서 "스캔에서 제외" 바로 아래에 "  - 대소문자 구분"이 있고 그 아래에 "  - 파일 (glob)"(`folder.jpg`)과
  "  - 경로 (glob)"이 이어진다. 줄을 고르면 도움말이 아래에 보인다. 스캔은 꺼짐에서 `photo.jpg`만 등록하고
  `folder.jpg`·`Folder.jpg`·`FOLDER.JPG`와 `raw`·`Raw` 아래를 모두 제외했다. 켠 뒤에는 `Folder.jpg`, `FOLDER.JPG`,
  `Raw/y.jpg`가 등록되고 `folder.jpg`와 `raw/x.jpg`만 제외됐다. 다시 끄면 이미 등록한 레코드는 그대로이고 새로 등록되는
  것도 없다(스캔은 제외 설정이 바뀌어도 레코드를 지우지 않는다).
- **Kodi 설정 창 조작 메모.** 애드온 설정 창의 "뒤로 가기"는 취소라서 바꾼 값을 저장하지 않는다. 저장하려면 "확인"(컨트롤
  28)을 누른다. 설정 줄의 라벨은 `Container(5)`로 읽히지 않고, 포커스를 옮기며 `System.CurrentControl`로 읽는다(켜짐은
  라벨 끝에 `(*)`, 꺼짐은 `( )`가 붙는다).

### R6 addendum (2026-12-07): 디렉토리 존재 확인과 `xbmcvfs.exists` (스마트 앨범 경로 조건, T262)

- **사용자 결정.** 경로 조건이 가리키는 폴더가 사라졌는지는 DB가 아니라 실제 폴더로 판정한다(PRD §7.4.1).
- **Kodi 소스(20.5-Nexus, 21.3-Omega 같음).** `xbmc/interfaces/legacy/ModuleXbmcvfs.cpp`의 `exists(path)`는
  `URIUtils::HasSlashAtEnd(path, true)`이면 `XFILE::CDirectory::Exists(path, false)`를, 아니면 `XFILE::CFile::Exists(path, false)`를
  부른다. 그래서 폴더는 접근 경로 끝에 `/`를 붙여 물어야 디렉토리로 확인한다(없으면 파일로 묻는다). 호출은
  `DelayedCallGuard` 안이라 애드온 스레드의 다른 Python은 막지 않는다. 20.5와 21.3의 해당 함수는 글자까지 같다.
- **Tier 2 확인 필요**: 로컬 폴더, 비밀번호 저장소 SMB 폴더, 경로 방식 자격 증명 SMB 폴더, 꺼진 SMB 서버(그 Source의 루트를 읽을 수
  없으므로 판정하지 않고 조건이 남아야 한다), 빈 마운트 지점(루트가 비어 있으므로 판정하지 않는다)에서 `exists(경로 + "/")`의 값.
  NFS·SFTP·WebDAV는 서버가 없어 확인하지 못한다(R6의 기존 미확인과 같다).

### R14 addendum (2026-12-07, T264): 스마트 앨범 경로 조건 Tier 2(실기, 진행 중)

프로필 `tier2-claude`(개발 PC Kodi 21.3, 한국어, Estuary), 합성 사진만(`tier2-t264-data/q15j`: `a`(사진 3, 비디오 1), `a/b`(사진 2, 비디오 1), `a/b/c`(사진 1), `a2`(사진 1), 빈 폴더 `e`).
Claude가 JSON-RPC로 조작하고 화면 문구와 컨트롤을 읽었다(Q15j, quickstart).

- **시작 질문(FR-061)**: 라이브러리가 없는 새 프로필에서 시작 때 "현재 Kodi의 사진 소스를 스캔(재귀)해서 라이브러리를 만드시겠습니까?"가 떴고 "예"로 9레코드(사진 7, 비디오 2)가 만들어졌다. DB는 스키마 버전 4이고 `smart_category`의 CHECK에 `path`가 있다.
- **① 폴더 선택 창 통과**: 사진 소스 목록(`q15j`, 9개)에서 시작해 폴더만 보이고(`a` 8개, `b` 4개), 폴더 안에서 `..`이 나오며, "이 폴더 선택"은 소스 목록에서 비활성이고 폴더 안에서 활성이다. 값 칸은 경로를 앞을 잘라 `…turelib-perf/tier2-t264-data/q15j/a`로 보인다(36열). 기본 연산자는 "아래에 있음"이고 정렬과 개수 제한이 켜져 있다. `Check` 결과는 8개(사진 6, 비디오 2: `a`와 하위 폴더 전부, `a2`는 없음).
- **② "바로 안에 있음" 통과**: 연산자를 바꾸면 정렬 필드·방향·개수 제한이 비활성이 된다. `Check`는 All 5개(폴더 `b` 4개, 사진 3, 비디오 1), Pictures 4개(`b` 3개, 사진 3), Videos 2개(`b` 1개, 비디오 1)이고 폴더 행이 사진보다 먼저 나온다.
- **③ 단독 조건 규칙 통과**: 날짜 범주에 "비어 있지 않음" 조건을 더하고 `Check`하면 "\"바로 안에 있음\"은 앨범의 유일한 조건일 때만 쓸 수 있습니다. 다른 조건을 지우거나 \"아래에 있음\"을 고르세요."가 OK 대화상자로 뜨고 포커스가 경로 행의 연산자로 간다. 날짜 행을 `-`로 비운 뒤에는 저장된다. 저장된 정의는 `path`/`in`, 정렬 촬영 시각 오름차순, 개수 제한 없음이다.
- **④ 목록과 조회 통과**: 앨범 목록의 개수는 `5개`(폴더 1 + 사진·비디오 4). `Files.GetDirectory`로 `/v1/albums?id=<공개 ID>`를 읽으면 폴더 항목 `b`(`/v1/folders?path=…/a/b`)와 사진·비디오 4개가 나온다. 미디어 유형을 Pictures로 바꿔 저장하면 폴더 항목의 주소에 `&media=image`가 붙고(비디오 없음), 그 주소를 열면 하위 폴더 `c`의 주소에도 `media=image`가 이어지며 `v2.mp4`가 빠진다. `media` 없이 열면 `v2.mp4`가 나온다.
- **⑦ 슬라이드쇼 통과**(⑥ 미디어 유형별 `Check`는 ② 항목에 적었다): Pictures 유형의 "바로 안에 있음" 앨범에서 Kodi 자체의 "순환 슬라이드쇼"는 사진 6장(`1.jpg`…`6.jpg`)만 재생하고 비디오는 나오지 않는다(폴더 주소의 `media`가 하위 폴더까지 이어진 덕이다). "재귀 슬라이드쇼(PictureLib)"는 같은 6장을 경로순(`1,2,3,4,5,6`)으로 재생한다.
- **알게 된 점(시험 도구)**: Kodi의 `Container.NumItems`는 `..` 행을 세지 않는다(마지막 행을 놓칠 수 있다). `kodi-send`는 시스템 Python(`/usr/bin/python3.14`, `PYTHONPATH=/usr/lib/python3.14/site-packages/kodi`)으로 실행해야 한다(프로젝트 venv의 Python에서는 `xbmcclient`를 못 찾는다). 컨텍스트 메뉴의 버튼은 컨트롤 1001부터이고 `Control.GetLabel(1000+n)`으로 읽는다.
- **⑧ 사라진 폴더의 조건 정리 통과**: 합성 폴더로 스마트 앨범 4개를 화면에서 만들었다("Q15j under b" `a/b` 아래, "Q15j in c" `a/b/c` 바로 안, "Q15j e"와 "Q15j outside"는 `a2`로 만든 뒤 Kodi를 끄고 값을 빈 폴더 `e`와 어느 소스에도 없는 경로로 바꿨다). 그다음 폴더 `a/b`를 지우고 설정의 라이브러리 정리를 실행했다. 확인 질문은 "삭제 대상: 4레코드 / 함께 삭제될 앨범: Q15j in c, Q15j outside, Q15j under b / 폴더가 사라져 경로 조건이 지워지는 스마트 앨범: Q15j in c, Q15j outside, Q15j under b"였고 빈 폴더 `e`의 앨범과 `a`의 앨범은 나오지 않았다. "아니오"(뒤로 가기)는 아무것도 바꾸지 않았다(레코드 9, 경로 조건 5, 앨범 10 그대로). "예" 뒤 레코드 5, 경로 조건 2("Q15j in", "Q15j e"), 앨범 7이 되었고 조건이 하나뿐이던 세 앨범은 빈 앨범으로 연쇄 삭제되었다. 로그에는 지운 조건마다 앨범 이름과 폴더 경로 한 줄이 남았다(자격 증명 없음).
- **빈 앨범 새 정의(Q9o ②) 부분 통과**: 사진이 하나도 없는 폴더를 가리키는 "Q15j e"는 결과가 0이지만 조건이 있어서 같은 정리의 연쇄 삭제에서 살아남았다.
- **화면 확인(Claude가 캡처로 봄, 합성 사진뿐)** 과 고친 결함: 경로 값 단추는 36열로는 380 px에 들어가지 않았다. Kodi가 라벨을 끝에서 `...`로 잘라 `…turelib-perf/tier2-t264-d...`처럼 폴더 이름이 사라졌다. 측정: 이 단추는 라틴 문자 약 28자(글자당 약 12.5 px, 한글 한 글자는 2열에 약 25 px)가 들어간다. 그래서 값 단추를 26열로 줄였고(`smart_manager.PATH_VALUE_COLUMNS`) 고친 뒤 `…rf/tier2-t264-data/q15j/a`처럼 끝이 보인다. 폴더 창의 위치 줄도 100열이 1120 px보다 길어 88열로 줄였고, Check 창의 폴더 행 이름이 아이콘(x 775–823) 아래로 들어가지 않게 이름 라벨 폭을 800에서 740으로 줄였다. 그대로 괜찮았던 것: 연산자 단추의 "바로 안에 있음", 고정 문구 "항목", 비활성 정렬·방향·개수 제한(회색 글자), 경로 값에서 아래로 내려가면 비활성 컨트롤을 건너뛰어 `+`와 확인 단추로 가는 이동(`CGUIWindow::OnMove` 가정이 맞았다), 폴더 창(폴더 아이콘이 이름 앞, 개수는 오른쪽, 소스 목록에서 회색 "이 폴더 선택", `..` 아이콘), Check 창의 폴더 행(이름과 개수, 아이콘은 오른쪽 끝).
- **한국어 문구(사용자 수정, 2026-12-07)**: 이 실기 뒤 사용자가 한국어 연산자 라벨을 "아래에 있음"에서 "하위 경로에 있음"으로, "바로 안에 있음"에서 "폴더 안에 있음"으로 고쳤다(30368, 30369, 거절 문구 30370도 같이). 위 기록은 실기 당시 문구로 남겼다. 사용자는 한국어 폴더 이름이 단추와 목록에서 잘 보이는 것을 직접 확인했다.
- **아직 안 한 것**: "앨범 조건으로 쓰기"(Q15j ⑤), 빈 앨범 새 정의의 나머지(Q9o ①③④⑤), 표준 앨범 저장 거절의 이름 나열(T259), 가져오기·내보내기에 경로 조건 넣기, 자동 업데이트와 `action=update`에서의 조건 정리, 꺼진 SMB의 폴더 유지. 모두 자동 시험이 있고 실기는 다음 기회로 둔다. 사람 눈이 필요한 것: 긴 한국어 폴더 이름이 단추와 목록에서 어떻게 보이는지.

### R12 addendum (2026-12-08): `library://pictures` 노드(보류)

- **질문(사용자).** Kodi는 `library://video`와 `library://music`을 지원하지만 사진은 지원하지 않는다. PictureLib이 `library://pictures`를 지원할 수 있는가? 안 된다면 스킨에서 `library://pictures/...`를 `plugin://script.picturelib/...`로 보낼 수 있는가?
- **Kodi 소스(21.3-Omega).** `xbmc/filesystem/LibraryDirectory.cpp`의 `GetNode()`는 주소의 호스트 이름으로 폴더를 찾는다. 먼저 `special://profile/library/<호스트>/`(`CProfileManager::GetLibraryFolder()` 아래)를 보고, 없으면 `special://xbmc/system/library/<호스트>/`를 본다. `video`와 `music`만 받는 제한은 없다. 지금 `library://pictures/`가 안 되는 것은 두 곳에 `pictures` 폴더가 없어서다.
  - `type="folder"` 노드는 `<path>`를 그대로 연다. `plugin://`도 된다. Kodi가 끝에 `/`를 붙이지만 라우터가 앞뒤 `/`를 지우므로(`lookup/router.py`) 문제없다.
  - `type="filter"` 노드는 스마트 재생목록을 쓴다. `playlists/SmartPlayList.cpp`에 사진 유형이 없어서 사진에는 쓸 수 없다.
  - 화면 쪽은 `library://`를 종류와 상관없이 처리한다(`view/GUIViewState.cpp`의 `CGUIViewStateLibrary`). `GUIWindowPictures`에도 막는 코드가 없다.
  - 스킨에는 주소의 프로토콜을 가로채 다른 주소로 보내는 기능이 없다. 그 연결 역할을 하는 것이 노드 XML이다. 스킨 메뉴와 위젯은 `plugin://` 주소를 직접 쓸 수도 있다.
- **Tier 2(2026-12-08, 개발 PC Kodi 21.3, 프로필 `tier2-claude`, 합성 데이터).** 사진 창에서는 동작한다. `userdata/library/pictures/`에 노드 파일 세 개를 넣었다: `index.xml`(라벨 PictureLib), `albums.xml`(folder, `plugin://script.picturelib/v1/albums`), `files.xml`(folder, `sources://pictures/`).
  - `ActivateWindow(Pictures,library://pictures/,return)`은 `..`, `Albums`, `파일`을 보였다.
  - `Albums`를 고르면 경로가 `plugin://script.picturelib/v1/albums/`가 되고 add-on의 앨범 노드 7개가 나왔다. 뒤로 한 번이면 `library://pictures/`, 두 번이면 홈 화면으로 갔다. 로그에 관련 오류는 없었다.
  - 시험 뒤 노드 파일을 지우고 add-on 데이터를 되돌렸다.
- **JSON-RPC로는 열 수 없다.** `Files.GetDirectory("library://pictures/")`는 "Invalid params"로 거부된다. `utils/FileUtils.cpp`의 `CFileUtils::RemoteAccessAllowed`가 원격 접근을 허용하는 경로를 직접 나열하는데, 그 목록에 `library://video`와 `library://music`만 있고 `library://pictures`는 없다. 그래서 원격 앱은 볼 수 없다. 다만 `plugin://`은 그 목록에 있으므로 원격 앱은 add-on 주소를 직접 쓰면 된다. 스킨 메뉴와 위젯은 원격 접근 검사를 거치지 않는다.
- **결정하지 않은 것(보류, 사용자 2026-12-08).**
  - 노드 파일을 어떻게 제공할지: 첫 실행 때 자동으로 만들기, 설정의 동작 버튼, README 안내.
  - 자동 생성이나 버튼은 add-on 데이터 폴더 밖(`userdata/library/pictures/`)에 쓰게 되고, add-on을 지워도 파일이 남는다.
  - Estuary 홈의 사진 메뉴는 `ActivateWindow(Pictures)`라서 소스 목록을 연다. `library://pictures/`는 메뉴 항목이나 즐겨찾기에 따로 넣어야 보인다.

### R8 addendum (2026-12-14): 대표 날짜에 파일 수정 시각을 쓴다 (tasks T269)

- **문제.** 대표 날짜가 `COALESCE(taken_at, added_at)`이라 촬영 시각이 없는 파일(EXIF 없는 JPEG, PNG·GIF·BMP, `mvhd` 시각이 없는
  비디오)은 등록 시각을 쓴다. 예전 사진을 나중에 라이브러리에 넣으면 연도 탐색에서 넣은 해로 간다. 파일 수정 시각이 실제 날짜에 더 가깝다.
- **사용자 결정.** 대표 날짜는 유효한 촬영 시각, 없으면 유효한 파일 수정 시각(현지 시각)과 등록 시각 중 이른 쪽이다. 유효는
  1990-01-01 00:00:00 이상(EXIF가 일반화된 시점; epoch 0, FAT 기본값 1980-01-01, 시계를 맞추지 않은 카메라 값을 거른다)이고 등록 시각
  + 1일 미만(미래 시각을 거르고 시간대 차이를 하루까지 허용한다)이다. 수정 시각은 저장 형식이 UTC `YYYY-MM-DDTHH:MM:SSZ`일 때만 쓴다
  (`jsonrpc._utc_text`가 바꾸지 못한 Kodi 문자열은 현지 시각이라 섞으면 안 된다). 파일이 바뀌어 다시 처리하면 그때의 값으로 다시 계산한다
  (편집한 파일은 이전 수정 시각을 잃고 등록 시각이 될 수 있다. 이전 `rep_date`를 남기는 안은 같은 이름으로 덮어쓴 다른 사진에도 옛 날짜를
  남겨 고르지 않았다). 외부 계약은 경로와 속성이 그대로이므로 1.x 안의 변경으로 본다(external-lookup §6).
- **고르지 않은 안.** 세 시각 중 가장 이른 값(사용자 처음 제안): 촬영 시각은 시간대 없는 카메라 현지 시각이라, 해외에서 찍었거나 시계가
  몇 시간 어긋난 사진은 수정 시각이 몇 시간 이르게 보여 이긴다. 12월 31일 밤 사진은 연도가 바뀐다. 유효한 촬영 시각을 우선한다.
- **구현.** SQLite는 생성 열에서 `datetime(x, 'localtime')`을 거부한다("non-deterministic use of datetime() in a generated column",
  3.53에서 확인). 그래서 `rep_date`를 저장 열로 바꾸고 `picture`의 삽입 트리거와 `taken_at`·`file_mtime`·`added_at` 갱신 트리거가 같은
  SQL 식으로 계산한다. 트리거는 스캔, 가져오기(새 레코드, 빈 필드 채우기), 마이그레이션 모든 경로를 한 곳에서 덮고, upsert의 갱신은 지켜진
  옛 `added_at`으로 계산한다. SQLite의 `localtime`은 C 라이브러리 `localtime`이라 Python의 `time.localtime`과 같은 Kodi 시간대를 따른다(R8).
  `datetime('...Z', 'localtime')`은 UTC로 읽어 현지 시각으로 바꾼다(확인). 트리거 비용은 20,000행 측정에서 삽입 약 9 µs → 19 µs,
  upsert 갱신 약 4 µs → 14 µs다. 트리거는 새로 추가되거나 바뀐 파일에만 도는데, 그런 파일은 내용을 읽어야 해 밀리초 단위라 무시할 만하다.
- **마이그레이션(버전 6).** SQLite 3.31에는 `DROP COLUMN`(3.35)이 없어 생성 열을 저장 열로 바꾸려면 `picture`를 새로 만들어야 한다. 마이그레이션은 `BEGIN IMMEDIATE` 안이라 `PRAGMA foreign_keys`를 끌 수 없어, `picture`를 지우면 `album_member`가 연쇄 삭제되고 `album.poster_picture_id`가 NULL이 된다. 그래서 버전 4(T260)처럼 두 표의 내용을 임시 표에 옮겨 두고 `album_member`를 먼저 지운 뒤 `picture`를 다시 만들어 행을 옮기고(`id` 유지, `rep_date`를 새 규칙으로 채움) 구성원과 포스터를 되돌려 넣는다. 처음에는 생성 열을 `rep_date_unused`로 이름만 바꿔 남기는 안(20줄 안팎, 저장 공간·쓰기 비용 없음)으로 구현했으나 쓰지 않는 열이 스키마에 영구히 남아 사용자 결정(2026-12-14)으로 다시 만드는 안으로 바꿨다. 비용은 합성 DB(사진 10만 장, 85 MB, 앨범 100개, 구성원 5천, 포스터 50)에서 약 6.3초이며 마이그레이션 때 한 번이다(복사 1.9초, 옛 `picture` 삭제 2.5초, 색인 14개 재생성 1.8초). 옛 표를 지울 때 외래 키 때문에 SQLite가 행을 하나씩 지우며 행마다 `picture`의 색인 15개를 고치고 `album`(포스터 색인 없음)을 훑어 `SET NULL`을 찾으므로, 지우기 전에 `picture`의 색인을 먼저 지우고 `album(poster_picture_id)`에 임시 색인을 둔다. 그렇게 하지 않으면 같은 DB에서 21초다(지우기만 17.5초). 기존 행은 마이그레이션 때의 시간대로 한 번 채우고 파일은 다시 읽지 않는다. 버전 6은 배포된 적이 없어(0.1.1 태그 전) 버전을 더하지 않고 6단계를 고쳤다.
- **Tier 2 확인(2026-12-15, Kodi 21.3, 프로필 `tier2-claude`, 합성 데이터).** (1) 사진 11장, 앨범 구성원 4개(rowid 간격 포함), 포스터 2개를 채운
  버전 5 DB를 Kodi에서 열자 버전 6으로 올랐다. `id`·값·구성원·포스터가 그대로이고 `foreign_key_check`·`integrity_check`가 깨끗하며, 버전 5
  스키마와 달라진 객체는 새 트리거 2개뿐이고 `rep_date_unused`는 없다. 11개 행의 `rep_date`가 독립 계산(zoneinfo)과 같았다. (2) EXIF 없는
  PNG를 스캔하면 `rep_date`가 수정 시각의 현지 시각이다. 수정 시각이 UTC 2015-12-31T18:00:00Z(KST 2016-01-01 03:00)인 파일은 `/v1/dates`의
  2016 폴더에 들어가고 항목의 `picturelib.year`는 2016, `picturelib.date`는 2016-01-01이다(UTC로 잘랐다면 2015). 파일을 고쳐 수정 시각이
  바뀐 뒤 다시 스캔하면 `rep_date`가 새 값으로 다시 계산됐다(2014 → 2013). (3) Kodi 안에서 SQLite `localtime`은 Kodi의 시간대 설정을
  따른다(`tzname`·`%z`와 같은 값). `tier2-claude` 프로필은 설정이 기본값 `zoneinfo/ROK`(Kodi가 `/etc/localtime` 링크 경로에서 얻은 값을
  glibc가 해석하지 못해 UTC가 된다)라 `Asia/Seoul`로 바꾼 뒤 확인했다. 사용자 Kodi와 `kodi` 프로필은 처음부터 `Asia/Seoul`이다.

### R20 addendum (2026-12-20): 정보창의 Run 버튼과 `addon.xml` 확장점 순서

**문제(Tier 2, 사용자 보고).** Add-on 정보창에서 PictureLib의 Run을 누르면 창이 닫히고 아무 일도 일어나지 않는다. 로그에도 흔적이 없다. 스킨과 무관하다(Run은 Kodi 내장 버튼 12이고 Estuary도 같다).

**원인(Kodi 21.3-Omega 소스).**
- `CGUIDialogAddonInfo::OnSelect`(`xbmc/addons/gui/GUIDialogAddonInfo.cpp`)는 창을 닫고, `CanOpen()`(주 타입이 플러그인) 또는 `CanRun()`(주 타입이 스크립트)이면 `RunAddon(<id>)`를 실행한다. 버튼도 같은 조건일 때만 켜진다. 주 타입이 둘 다 아니면 꺼진다.
- 주 타입은 `addon.xml`의 첫 확장점이다(`CAddonInfoBuilder::ParseXML`: `m_mainType = m_types[0].Type()`. 메타데이터는 타입에 들어가지 않는다).
- `RunAddon`(`xbmc/interfaces/builtins/AddonBuiltins.cpp`)은 스크립트보다 먼저 `GetAddon(id, PLUGIN)`을 찾는다. `CAddonInfo::HasType`은 보조 확장점도 맞으므로, 스크립트와 플러그인을 둘 다 가진 이 애드온은 플러그인 분기로 간다. 거기서 `provides`(video·audio·executable·image·game)가 하나도 없으면 `RunPlugin(<id>)`를 부르는데, `CPluginDirectory::RunScriptWithParams`는 `plugin://` 주소가 아니라서 호스트 이름이 비어 있다고 보고 로그 없이 `false`를 돌려준다. 그래서 창이 닫히고 아무 일도 없다.
- `RunScript(script.picturelib,…)`는 스크립트 확장점으로 찾아 `default.py`를 실행하므로 주 타입과 무관하다(아래 실기로 확인).

**고르지 않은 안.** 플러그인 소스에 `<provides>`를 준다. Run은 동작하지만 값이 곧 나열되는 목록이 된다. `executable`은 Programs 목록에, `image`는 Picture add-ons에 두 번(위 2026-11-16 결정) 나온다. 스킨에서만 Run을 숨기는 안은 다른 스킨에서는 그대로 남아 고르지 않았다.

**결정(사용자, 2026-12-20).** `xbmc.service`를 첫 확장점으로 올려 주 타입을 service로 한다. Run이 꺼진다. 스크립트의 `<provides>image</provides>`는 그대로라 Picture add-ons에는 하나만 나온다. 위 2026-11-16 기록의 "첫 번째 확장점(스크립트)"은 이제 두 번째 확장점이다.

**Tier 2 확인(2026-12-20, Kodi 21.3, 별도 프로필, 빈 사진 소스, JSON-RPC와 `kodi-send`로 구동).** 현재 순서(스크립트 첫째)와 바꾼 순서(서비스 첫째)를 같은 방법으로 비교했다.
(1) 정보창: Run(`Control.IsEnabled(12)`) true → false, Type "Script" → "Services". Settings(9)·Versions(14)·Disable(7) 단추는 그대로 켜져 있다.
(2) 목록: Pictures ▸ Add-ons(`addons://sources/image/`)에 PictureLib 1개 → 1개. Programs·Video·Audio·Game 소스 목록은 0개 → 0개. My add-ons는 Picture add-ons 1개로 같고, Services에 PictureLib이 더해지며(Version Check 옆), Context menus 범주가 새로 생겨 PictureLib 1개가 들어간다.
(3) 동작: `RunScript(script.picturelib,action=update)`는 `default.py`를 시작해 정상 종료했고, `service.py`는 부팅 때 1회, 플러그인 `/v1/albums?id=system.random`도 응답했다(빈 라이브러리). PictureLib 관련 오류·경고는 로그에 0건이었다. 두 순서 모두 같다.
(4) 코드는 `getAddonInfo`로 `path`와 `version`만 읽어 타입에 의존하지 않는다. `addon.xml`을 읽는 테스트 파일 9개(699개)가 바뀐 순서에서 통과했다(이 시험을 더하기 전).
Kodi는 새로 발견한 애드온을 사용자 비활성 상태(`DisabledReason` 1)로 둔다. 새 프로필에서는 `Addons.SetAddonEnabled`로 켜야 목록과 `RunScript`에 나타난다.

**부작용(사용자가 받아들임).** 정보창 Type이 "Services"로 보이고, My add-ons의 Services와 Context menus에도 나온다. Run으로는 설정을 열 수 없다. 설정은 Settings 단추로 연다.

**시험.** `tests/unit/test_resources_xml.py::test_run_button_is_off_while_the_plugin_source_declares_no_content`. 순서 글자가 아니라 Kodi의 규칙(첫 확장점이 주 타입, 스크립트나 플러그인이면 Run이 켜짐)과 "`provides`가 없는 플러그인 소스의 Run은 아무것도 시작하지 못한다"를 함께 본다. 테스트를 먼저 썼고 원래 순서(git HEAD)에서 `main type xbmc.python.script turns on a dead Run`으로 실패함을 본 뒤, 지금 순서에서 통과함을 확인했다. 변이: 스크립트나 플러그인 소스를 첫째로 두기, service를 지우기, 메타데이터를 앞에 두기는 실패하고, 컨텍스트 항목을 첫째로 두기와 플러그인에 `provides`를 주기는 통과한다(둘 다 Run이 정상이다).

### R10 addendum (2026-12-20): GeoNames·Ionicons 출처 표시를 애드온 설명에서 `LICENSE.txt`·README·`<license>`로 옮긴다

**결정(사용자, 2026-12-20).** 애드온 설명(`addon.xml`의 en_GB, ko_KR `<description>`)을 짧게 고치면서 GeoNames와 Ionicons의 출처 표시를 설명에서 뺐다. R10과 2026-11-17 기록의 "`addon.xml` 설명과 README에 표시"는 아래로 바뀐다. 법적으로 충분한지는 따로 검토하지 않았고 사용자가 정했다.

**표시하는 곳.**
- `LICENSE.txt` 개요: 2항에 아이콘별 Ionicons 원본 파일·버전과 MIT 저작권·허가 고지, 3항에 CC BY 4.0, GeoNames 주소와 데이터 파일(`resources/data/geonames-cities15000.tsv.gz`).
- 아이콘 폴더의 `LICENSE-icons.txt`와 README의 라이선스 항목(Ionicons MIT, GeoNames CC BY 4.0 링크).
- `addon.xml`의 `<license>` 한 줄: "GPL-2.0-or-later (code); MIT (icons, Ionicons); CC BY 4.0 (place data). Details: LICENSE.txt". Kodi 21.3은 스킨에 애드온 라이선스 정보 라벨을 주지 않아(`GUIInfoLabels.h`의 `LISTITEM_ADDON_*`에 없다) 정보창에는 이 줄이 나오지 않는다. 그래서 사용자가 Kodi 정보창에서 출처를 볼 수는 없게 된다.

**시험.** 설명에 출처를 요구하던 `test_description_credits_geonames_under_cc_by`와 `test_description_credits_the_icons_to_ionicons_under_mit`(각각 en_gb·ko_kr, 4건)을 지웠다. 같은 내용을 새 위치에서 지키는 시험은 그대로다(`tests/unit/test_licenses.py`: 장소 데이터 항 `test_overview_place_data_section_credits_geonames_under_cc_by`, 아이콘 항과 MIT 고지, `<license>` 한 줄). `freeiconspng.com` 같은 옛 크레딧이 돌아오지 못하게 하는 `test_no_shipped_file_keeps_an_obsolete_icon_credit`은 `addon.xml`을 포함해 계속 지킨다. README의 표시에는 시험이 없다.

**옛 기록.** R10(2026-11-16·17)과 tasks.md 완료 항목에 있는 "설명에 표시"는 당시의 이력이라 그대로 두었다. 지금의 사양은 tasks.md T002의 `xbmc.addon.metadata` 줄에 반영했다.

### R20 addendum (2026-12-24): File (glob) 기본값에 미디어 센터용 그림 패턴을 더한다

- **결정(사용자, 2026-12-24).** `exclude_file_globs`의 기본값을 `folder.jpg`에서 `folder.jpg|landscape.*|thumb.*|poster*|fanart*`로 바꾼다. 폴더 그림과 미디어 센터용 그림이 라이브러리에 등록되지 않게 하기 위해서다. 2026-12-06 addendum(T257)의 기본값은 이 값으로 바뀐다. 대소문자는 그대로 기본값에서 구분하지 않는다.
- **`.*`를 붙이는 이유.** `/`가 없는 파일 패턴은 확장자를 포함한 파일명 전체와 맞아야 하므로 `landscape`와 `thumb`만 쓰면 `landscape.png`, `thumb.jpg`가 제외되지 않는다. `thumb*`로 쓰면 `thumbnail.jpg`까지 제외된다.
- **받아들인 부작용.** `poster*`와 `fanart*`는 이름이 그렇게 시작하는 사용자의 사진도 제외한다. README 두 개와 PRD §7.3.3에 적었다.
- **시험.** `tests/unit/test_exclusions.py::test_default_settings_exclude_media_center_artwork`, `tests/unit/test_settings_xml.py`의 `DEFAULT_GLOBS`. 실기 확인은 하지 않았다.

### R20 addendum (2026-12-24): 정리와 자동 업데이트가 제외 glob에 맞는 레코드도 삭제한다 (tasks T270)

- **결정(사용자, 2026-12-24).** 수동 정리와 자동 업데이트(`action=update` 포함)는 지금 설정된 File·Path glob에 맞는 레코드를 삭제한다. 처음에는 수동 정리만으로 정했다가 같은 날 자동 업데이트까지 넓혔다. 삭제 전 확인이 꺼져 있으면(`confirm=false` 포함) 묻지 않고 삭제한다. 스캔은 여전히 레코드를 지우지 않는다.
- **대조.** 스캔의 `exclusions.is_excluded`를 그대로 쓰고 레코드의 `rel_path`(소속 Source 루트 기준)에 맞춘다. 파일 접근이 필요 없으므로 접근할 수 없는·제한된 Source와 빈 루트의 레코드에도 적용한다. 자동 업데이트의 빈 루트 보호는 그대로이고, 그 아래에서 패턴에 맞는 레코드만 삭제한다. 비디오 제외 설정과 제외 경로 목록은 대상을 만들지 않는다.
- **건수와 문구.** 다른 이유로 이미 대상인 레코드는 `CleanPlan.excluded`에 넣지 않아 두 번 세지 않는다. 그래서 새 줄(30441)은 "제외 패턴에만 해당"이라고 쓴다. 접근할 수 없는 Source의 레코드도 패턴으로 지워질 수 있으므로 30408을 "검사하지 않은"에서 "파일을 검사하지 않은"으로 고쳤다.
- **시험.** `tests/integration/test_clean.py`, `test_restricted_clean.py`, `test_autoupdate.py`의 exclusion pattern 시험. 실기 확인(quickstart Q29)은 하지 않았다.

### R20 addendum (2026-12-24): Path (glob) 기본값을 썸네일 폴더 패턴으로 바꾼다

- **결정(사용자, 2026-12-24).** `exclude_path_globs`의 기본값을 빈 값에서 `thumb*|.thumb*`로 바꾼다. 썸네일 폴더 아래의 그림이 라이브러리에 등록되지 않는다. `thumb*`는 앞의 점과 맞지 않으므로 `.thumbnails` 같은 숨김 폴더에는 `.thumb*`가 필요하다.
- **받아들인 부작용.** 이름이 `thumb`로 시작하는 사용자의 사진 폴더도 깊이와 관계없이 제외되고, 위 T270에 따라 그 아래의 기존 레코드는 정리와 자동 업데이트가 삭제한다. 파일 이름과 Source 루트 자체에는 대조하지 않는다.
- **시험.** `tests/unit/test_exclusions.py::test_default_settings_exclude_thumbnail_folders`, `tests/unit/test_settings_xml.py`의 `DEFAULT_PATH_GLOBS`. 실기 확인은 하지 않았다.

### R12 addendum (2026-12-26): `/v2/` 폴더 아트를 Kodi 폴더 썸네일 순서로 (tasks T275–T278)

- **요청(사용자).** `/v2/folders`의 폴더 항목 `thumb`을 Kodi의 폴더 썸네일 생성·적용 순서에 맞춘다(계약 §8).
- **Kodi 소스(21.3-Omega).**
  - 순서는 `CPictureThumbLoader::ProcessFoldersAndArchives`: `folder.jpg` → 직접 그림 4장 이상이면
    `image://picturefolder@<폴더>` → 1–3장이면 라벨순 첫 장 → 없으면 기본 폴더 아이콘. 사진 창의
    `pictures.generatethumbs`가 켜져 있을 때만 돌고, 플러그인 항목에는 모음을 만들지 않는다.
  - `CPictureFolderImageFileLoader`는 `folder.jpg`를 우선하지 않고, 1–3장도 타일로 만들고, 폴더를 직접 읽어 무작위 4장을
    고른다. 특수 로더의 그림은 해시를 다시 확인하지 않아(`ShouldCheckForChanges`) 한 번 만든 모음은 바뀌지 않는다.
  - Estuary의 IconWall, Shift, InfoWall, Wall 보기와 목록 옆 그림은 `poster`를 `thumb`보다 먼저 쓴다.
  - 20.5에는 `picturefolder` 로더가 없다.
- **결정(사용자, 2026-12-26).** 위 순서를 애드온이 나눠 적용하고 `thumb`·`poster`에 같이 넣는다. 4번째로 지금의 대표
  사진을 둔다(연·월 폴더가 모두 기본 아이콘이 되지 않게). Source 루트에도 적용한다. Kodi 20은 모음 대신 대표 사진(자체
  모음 생성은 PIL이 필요하고 확인할 환경이 없어 만들지 않는다, R1). 모음에 제외한 그림이 섞이는 것은 감수한다. 4장 판정은
  라이브러리의 사진 수다. 비디오 아트는 넣지 않는다(21.3 Kodi가 `thumb`을 스스로 만든다).
- **`folder.jpg`.** 기본 `exclude_file_globs`에 있어 레코드가 없으므로 스캔이 `folder_art`에 기록한다(조회 때 파일을 보지
  않는다). 이름은 대소문자를 무시한다(SMB에서는 Kodi도 `Folder.jpg`를 찾는다).
- **실기 확인(2026-12-26, Kodi 21.3, 새 프로필과 만든 그림).** 통과:
  - `/v2/folders`에서 `folder.jpg`(그림 5장이 있어도), `Folder.JPG`, 4장 모음, 1–3장의 첫 사진, 하위 폴더만 있는 폴더의
    대표 사진이 순서대로 나오고 `thumb`=`poster`, `fanart`=대표 사진. Wall 보기에서 모음이 4장 타일로 보인다.
  - `Textures.GetTextures`가 준 모음 URL이 애드온이 만든 글자와 같다.
  - 그림을 더하고 갱신 스캔을 하면 모음 캐시가 지워지고, 목록을 벗어난 뒤 또는 Kodi를 다시 띄운 뒤 열면 새 그림이 든
    모음을 만든다. 스캔 동안 그 목록이 화면에 있으면 벗어날 때까지 옛 그림이 남는다(텍스처가 메모리에 있다).
  - `/v2/` 사진 항목에는 `picturelib.added_at`이 없고 `/v1/`에는 있다. `/v1/` 폴더 항목은 대표 사진 그대로다.
  - `pictures.generatethumbs`를 끄면 모든 폴더가 대표 사진이다. 로그에 애드온 경고가 없다.
- **남은 것(고치지 않음).**
  - `tools/perf/measure.py`는 `v1/` 경로만 분류해 애드온 화면의 `/v2/` 조회를 `-`로 적는다.
  - 폴더의 그림 레코드가 변경을 볼 스캔보다 먼저 모두 지워지면 그 폴더의 모음 캐시가 남을 수 있다.
  - 사라진 폴더의 `folder_art` 행은 지우지 않는다(조회에 쓰이지 않는다).

### R20 addendum (2026-12-26): File (glob) 기본값에 `*-thumb.*`를 더한다 (tasks T279)

- **결정(사용자, 2026-12-26).** 기본값을 `folder.jpg|landscape.*|thumb.*|*-thumb.*|poster*|fanart*`로 바꾼다. Kodi가 영상의
  썸네일로 쓰는 `<이름>-thumb.jpg`·`.png`(`CFileItem::GetLocalArt`)가 사진으로 등록되지 않게 한다. `<이름>.tbn`은 그림
  확장자가 아니라 원래 등록되지 않는다.
- **받아들인 부작용.** 이름이 `-thumb`로 끝나는 사용자의 사진도 제외되고, T270에 따라 이미 등록된 레코드는 다음 정리와 자동
  업데이트가 삭제한다(앨범 구성원에서도 빠진다. 파일은 지우지 않는다). 설정 값을 직접 바꾼 사용자에게는 새 기본값이 적용되지
  않는다.

## 미해결 항목

| 항목 | 상태 | 처리 |
|---|---|---|
| 성능 목표 | **확정·통과**(로컬 지표 2026-12-04 다시 잼) | PRD §9.3, R19 addendum |
| 잠긴 Source 노출 여부 | **해결(2026-12-04, 2026-12-05 보완)**: 판별 가능, 잠긴 동안과 공유 꺼짐은 외부에 내지 않음(T246, T248–T251, 실기 통과) | PRD §9.4, R5 addendum |
| NFS·SFTP·WebDAV 표기, multipath | multipath **통과**(2026-12-04); NFS·SFTP·WebDAV 미확인(서버 없음) | Tier 2(R6) |
| `Files.GetSources` 추가 항목 | 원인 미상 | `sources.xml`을 쓰므로 영향 없음(R4) |
| `library://pictures` 노드 제공 | **보류(2026-12-08, 사용자)**: 사진 창에서는 동작하고 JSON-RPC로는 열 수 없음(Kodi 허용 목록) | R12 addendum |
| 역지오코딩 정확도 | **통과(2026-11-24)**: 국가 98.2%, 도시 91.2%(접미사 표기를 같은 도시로 셈) | R10 addendum, tasks T065·T196. 남은 빗나감은 알려진 한계 |
