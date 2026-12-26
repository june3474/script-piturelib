# Data Model: PictureLib 0.1.0

**Feature**: [spec.md](spec.md) | **Research**: [research.md](research.md) | **Date**: 2026-11-09

논리 데이터 모델, SQLite 물리 스키마(버전 1), 검증 규칙, 상태 전이를 정의한다. 물리 스키마는 외부 계약이 아니다
(헌법 원칙 II). 외부에 공개하는 것은 [contracts/](contracts/)뿐이다.

## 1. 엔터티 관계

```mermaid
erDiagram
    PICTURE ||--o{ ALBUM_MEMBER : "picture member"
    ALBUM ||--o{ ALBUM_MEMBER : "has members"
    ALBUM ||--o{ ALBUM_MEMBER : "is member album"
    PICTURE |o--o{ ALBUM : "poster"
    ALBUM ||--o| SMART_ALBUM : "definition"
    SMART_ALBUM ||--o{ SMART_CATEGORY : "categories"
    SMART_CATEGORY ||--o{ SMART_CONDITION : "conditions"
    ALBUM ||--o{ SMART_CONDITION : "referenced by album condition"
```

DB에 저장하지 않는 엔터티:

| 엔터티 | 출처 |
|---|---|
| Picture Source | 실행 시 `sources.xml`에서 읽는다(research R4). 사진 레코드는 소속 Source 루트를 문자열로만 가진다 |
| 사진 폴더 | `picture.parent_key`와 동일성 키에서 파생한다(PRD §4.3) |
| 대표 레코드 | 같은 `identity_key`의 레코드가 여럿일 때 사용자에게 보이는 한 행. 열로 저장하지 않고 조회 때 현재 Source 루트 집합으로 고른다(§4, PRD §7.2) |
| 시스템 앨범 정의 | 코드에 버전과 함께 둔다. DB에는 앨범 행과 정의 버전만 둔다 |
| 설정 | Kodi 애드온 설정(`settings.xml`). glob 패턴도 여기에 있다 |

## 2. 공통 규칙

- **시각**: 시간대 없는 현지 시각 문자열 `YYYY-MM-DD HH:MM:SS`(research R8). 날짜 비교는 앞 10자리로 한다.
- **비교용 문자열**(`*_cmp`): NFC 정규화 후 `str.casefold()`. 스마트 앨범 문자열 비교와 이름 고유성에 쓴다(PRD §7.8).
- **정렬 키**(`*_sort`): 자연 정렬 키(research R7, spec FR-053).
- **동일성 키**: research R6의 정규화 결과. 자격 증명이 없다.
- 모든 연결은 `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=5000`.
- 스키마 버전은 `PRAGMA user_version`에 둔다. 이 문서는 버전 7이다(버전 7: `smart_album.sort_field`에 `rep_date` 추가, 2026-12-25. 버전 6: `picture.rep_date`를 트리거가 채우는 저장 열로 바꿈, T269. 버전 5: `album_member` 색인 2개, 2026-12-08. 버전 4: `smart_category`에 `path` 범주, 2026-12-07. 버전 3: `picture.file_size` 추가, 2026-12-05. 버전 2: `smart_condition.joiner` 추가, 2026-12-01. 단계 `STEPS[1]`이 `ALTER TABLE ... ADD COLUMN`으로 더하고 기존 행은 `and`가 된다).

## 3. 표

### picture

등록된 사진 하나(이미지 또는 비디오 클립)의 한 Source 소속 정보. 같은 파일이 여러 Source 아래에 있으면(중첩 Source) Source마다 한 행이다. PRD §4.1, §7.2.

| 열 | 형식 | 제약 | 설명 |
|---|---|---|---|
| `id` | INTEGER | PK | 내부 기본 키 |
| `identity_key` | TEXT | NOT NULL | 동일성 키(정규화한 전체 경로). 같은 파일의 레코드는 Source마다 있어 값이 같을 수 있다 |
| `source_root` | TEXT | NOT NULL | 소속 Source 루트의 동일성 키. 현재 Source 목록에 없으면 유효성 검사와 대표 레코드 선택이 무시하고 정리·자동 업데이트가 삭제한다(PRD §7.4.1) |
| `rel_path` | TEXT | NOT NULL | 루트 기준 상대 경로, 디스크 표기, `/` 구분 |
| `parent_key` | TEXT | NOT NULL | 직접 상위 폴더의 동일성 키(같은 파일의 레코드는 모두 같다) |
| `file_name` | TEXT | NOT NULL | 파일명(디스크 표기) |
| `extension` | TEXT | NOT NULL | 소문자, 점 포함(`.jpg`) |
| `media_type` | TEXT | NOT NULL, `IN ('image','video')` | 미디어 유형 |
| `added_at` | TEXT | NOT NULL | 등록 시각 |
| `file_mtime` | TEXT | NULL | 파일 수정 시각. Kodi가 현지 시각으로 돌려주는 나열 값을 UTC `YYYY-MM-DDTHH:MM:SSZ`로 바꿔 비교·저장한다(research R5, T194; 시간대 설정을 바꿔도 같은 값) |
| `file_size` | INTEGER | NULL, ≥ 0 | 폴더 목록이 돌려준 파일 크기(바이트). 목록 항목의 크기로 준다. 버전 3에서 추가(2026-12-05, T252) |
| `folder1`…`folder5` | TEXT | NULL | 1st–5th 폴더 이름 |
| `last_folder` | TEXT | NOT NULL | 직접 상위 폴더 이름 |
| `folder1_cmp`…`folder5_cmp`, `last_folder_cmp` | TEXT | 위와 같음 | 비교용 |
| `path_sort` | TEXT | NOT NULL | 동일성 키의 자연 정렬 키 |
| `name_sort` | TEXT | NOT NULL | 파일명의 자연 정렬 키(+ 경로로 동점 처리) |
| `taken_at` | TEXT | NULL | 촬영 시각(이미지 EXIF, 비디오 `creation_time`) |
| `rep_date` | TEXT | NULL(쓰기마다 트리거가 채움) | 대표 날짜(PRD §7.2): 유효한 `taken_at`, 없으면 유효한 `file_mtime`(현지 시각으로 바꿈)과 `added_at` 중 이른 쪽. 유효는 1990-01-01 00:00:00 이상이고 `added_at` + 1일 미만, `file_mtime`은 UTC 형식일 때만. 삽입과 `taken_at`·`file_mtime`·`added_at` 갱신 뒤 트리거 `picture_rep_date_insert`·`picture_rep_date_update`가 그때의 시간대로 계산한다. 버전 5까지는 생성 열 `COALESCE(taken_at, added_at)`이었고 버전 6에서 저장 열이 되었다(2026-12-14, T269) |
| `orientation` | INTEGER | NULL, 1–8 | EXIF 방향 |
| `width`, `height` | INTEGER | NULL, > 0 | 크기 |
| `latitude`, `longitude` | REAL | NULL, 범위 검사 | 위·경도 |
| `country`, `city` | TEXT | NULL | 표시용 국가·도시 |
| `country_cmp`, `city_cmp` | TEXT | NULL | 비교용 |
| `location_state` | INTEGER | NOT NULL, `IN (0,1,2)` | 위치 처리 상태: 0 위치 끔, 1 위·경도만, 2 위·경도와 국가·도시 |

`UNIQUE (source_root, identity_key)`. 인덱스: `identity_key`, `source_root`, `parent_key`, `path_sort`, `(media_type, rep_date)`, `added_at`, `taken_at`,
`folder1_cmp`…`folder5_cmp`, `last_folder_cmp`, `(country_cmp, city_cmp)`.

폴더 아래 사진은 `identity_key`의 범위 조건(`>= F || '/'` AND `< F || '0'`, `'0'`은 `'/'` 다음 문자)으로 찾는다. 폴더 탐색은 경로 기준이며
Source로 나누지 않는다. 같은 파일의 레코드가 여럿이면 §4의 대표 레코드만 쓴다. `folder1`…`folder5`와 `rel_path`는 레코드의 소속 Source 루트부터
센다(PRD §4.3).

### album

PRD §4.4, §7.5.

| 열 | 형식 | 제약 | 설명 |
|---|---|---|---|
| `id` | INTEGER | PK | 내부 기본 키 |
| `public_id` | TEXT | NOT NULL, UNIQUE | `system.<소문자·숫자·하이픈>` 또는 소문자 UUID |
| `type` | TEXT | NOT NULL, `IN ('system','standard','smart')` | 유형 |
| `name` | TEXT | 시스템이면 NULL, 아니면 NOT NULL | 사용자 앨범 이름(정규화 후 값) |
| `name_key` | TEXT | 부분 UNIQUE(`WHERE name_key IS NOT NULL`) | 이름 비교 키 |
| `created_at`, `modified_at` | TEXT | NOT NULL | 생성·수정 시각 |
| `poster_picture_id` | INTEGER | NULL, FK `picture(id)` ON DELETE SET NULL | 포스터 지정 |
| `system_def_version` | INTEGER | 시스템이면 NOT NULL | 설치된 시스템 정의 버전 |

검사: `CHECK ((type = 'system') = (name IS NULL))`, `CHECK ((name IS NULL) = (name_key IS NULL))`(사용자 앨범의 `name_key`
필수, specs-review L-03). 시스템 앨범의 표시 이름은 `strings.po`에서 가져온다.

### album_member

표준 앨범의 순서 있는 구성원. PRD §7.7, §8.

| 열 | 형식 | 제약 | 설명 |
|---|---|---|---|
| `album_id` | INTEGER | NOT NULL, FK `album(id)` ON DELETE CASCADE | 표준 앨범 |
| `position` | INTEGER | NOT NULL | 저장한 순서(앨범 관리자가 보여 준 순서; 빼고 다시 넣은 구성원은 맨 뒤 번호를 받는다, T198). 삭제 후 빈 번호를 허용하고 다시 매기지 않는다 |
| `picture_id` | INTEGER | NULL, FK `picture(id)` ON DELETE CASCADE | 사진 구성원(레코드 하나. 그 레코드가 삭제되면 같은 파일의 다른 레코드가 있어도 구성원은 삭제된다, PRD §7.4.1) |
| `folder_path` | TEXT | NULL | 폴더 구성원(폴더의 동일성 키) |
| `member_album_id` | INTEGER | NULL, FK `album(id)` ON DELETE CASCADE | 앨범 구성원 |

- PK `(album_id, position)`. `UNIQUE (album_id, picture_id)`, `UNIQUE (album_id, folder_path)`,
  `UNIQUE (album_id, member_album_id)`.
- 색인 `(picture_id)`, `(folder_path)`(버전 5, T267): 레코드를 지울 때의 연쇄 삭제와 빈 폴더 구성원 정리가 표 전체를
  읽지 않게 한다.
- `CHECK`: `picture_id`, `folder_path`, `member_album_id` 중 정확히 하나만 NOT NULL.
- 트리거: `album_id`는 `standard` 앨범이어야 한다. `member_album_id`는 `standard`·`smart` 앨범이고 `album_id`와 달라야
  한다. 간접 순환은 애플리케이션이 검사한다(§5).

### smart_album, smart_category, smart_condition

스마트 앨범 정의. 형식과 의미는 [contracts/smart-album-query.md](contracts/smart-album-query.md).

`smart_album`

| 열 | 형식 | 제약 |
|---|---|---|
| `album_id` | INTEGER | PK, FK `album(id)` ON DELETE CASCADE, `smart` 앨범만(트리거) |
| `sort_field` | TEXT | NOT NULL, `IN ('file_name','path','rep_date','added_at','taken_at','random')`, 기본 `taken_at` |
| `sort_dir` | TEXT | `random`이면 NULL, 아니면 `IN ('asc','desc')`, 기본 `asc` |
| `limit_count` | INTEGER | NULL 또는 1–10000 |

`smart_category`

| 열 | 형식 | 제약 |
|---|---|---|
| `album_id` | INTEGER | FK `smart_album(album_id)` ON DELETE CASCADE |
| `category` | TEXT | `IN ('media','date','place','folder','album','path')` |
| `position` | INTEGER | 범주별 고정값(`media` 0, `date` 1, `place` 2, `folder` 3, `album` 4, `path` 5). `CHECK`로 범주와 값의 대응을 강제. `path`를 맨 뒤에 둬서 기존 행의 값은 그대로다 |
| `joiner` | TEXT | `IN ('and','or')`. `media`는 항상 `and`(도메인 검증, 2026-12-01) |
| `open_parens`, `close_parens` | INTEGER | `CHECK`는 0–4. 도메인 검증은 0–3을 요구하고 `media`는 0이다(2026-12-01, 계약 smart-album-query §1). `CHECK`는 마이그레이션을 피하려고 그대로 둔다 |

PK `(album_id, category)`.

`smart_condition`

| 열 | 형식 | 제약 |
|---|---|---|
| `id` | INTEGER | PK |
| `album_id`, `category` | | FK `smart_category(album_id, category)` ON DELETE CASCADE |
| `seq` | INTEGER | 범주 안 순서 |
| `field` | TEXT | 계약의 필드 이름 |
| `op` | TEXT | 계약의 연산자 이름 |
| `value` | TEXT | NULL 또는 JSON 스칼라(문자열, 날짜 문자열, 정수). `path` 범주는 폴더의 동일성 키 경로 문자열(자격 증명 없음) |
| `ref_album_id` | INTEGER | `album` 범주만 NOT NULL, FK `album(id)` ON DELETE CASCADE |
| `joiner` | TEXT | NOT NULL DEFAULT `and`, `IN ('and','or')`. 그 조건을 같은 범주의 앞 조건들과 결합하는 연산자. 범주의 첫 조건의 값은 무시한다. 스키마 버전 2에서 더했다(2026-12-01, 아래 §7) |

참조 앨범이 삭제되면 조건 행이 FK로 함께 삭제된다(PRD §8). 이어서 §6.3의 괄호 정리를 같은 트랜잭션에서 한다.

### exclusion_path

"앞으로도 추가하지 않음"으로 만든 제외 경로. PRD §7.3.3.

| 열 | 형식 | 제약 |
|---|---|---|
| `identity_key` | TEXT | PK |
| `kind` | TEXT | `IN ('file','folder')` |
| `added_at` | TEXT | NOT NULL |

### folder_art

스캔이 나열한 폴더마다 본 그림 파일의 사실. 외부 조회 v2의 폴더 아트(external-lookup §8)와 4장 모음 캐시 갱신에 쓴다.
파일 목록에서 얻는 파생 데이터이므로 내보내기에 넣지 않으며, 행이 없는 폴더는 `folder.jpg`가 없는 것으로 본다.

| 열 | 형식 | 제약 |
|---|---|---|
| `folder_key` | TEXT | PK, 폴더의 동일성 키(자격 증명 없음) |
| `folder_jpg` | TEXT | NULL 또는 `folder.jpg`의 실제 파일 이름 |
| `images` | TEXT | NOT NULL. 폴더에 바로 있는 그림 파일(제외 패턴과 무관)의 이름·수정 시각·크기의 SHA-1 |

### write_job

쓰기 작업 대기열(research R3). PRD §7.1.

| 열 | 형식 | 제약 |
|---|---|---|
| `id` | INTEGER | PK(요청 순서) |
| `kind` | TEXT | `scan`, `add`(컨텍스트 메뉴로 사진 추가), `remove`, `clean`, `auto_update`, `album_edit`, `album_delete`, `import`, `exclusion_edit`(제외 경로 해제). 마이그레이션은 대기열을 쓰지 않는다(§7) |
| `label` | TEXT | 사용자에게 보이는 작업 설명(현지화된 문자열) |
| `session` | TEXT | NOT NULL, Kodi 세션 ID |
| `status` | TEXT | `IN ('queued','running','succeeded','failed','cancelled','discarded')` |
| `requested_at`, `started_at`, `finished_at` | TEXT | 시각. 실행 중 생존 신호는 DB가 아니라 홈 창 속성 `PictureLib.Job.<id>.Alive`에 둔다(research R3) |
| `error` | TEXT | 실패 이유(자격 증명 가림) |

인덱스: `(status, id)`. 끝난 행은 최근 100개만 남긴다.

상태 전이(research R3): `queued → running → succeeded|failed|cancelled`. 확인자가 `queued → discarded`(다른 세션의 행, 또는 같은
세션이라도 대기자의 마지막 하트비트·`requested_at`이 30초보다 오래된 행)와 `running → failed`(하트비트가 없거나 30초보다 오래됨), `running → discarded`(다른 세션)로 바꾼다. 끝난 행은 바꾸지 않는다.

## 4. 읽기 모델

| 모델 | 물리 구현 | 내용 |
|---|---|---|
| `picture_view` | SQL VIEW | `picture`의 공개 가능한 열. 위치 설정이 꺼져 있으면 조회 계층이 위치 열을 NULL로 바꾼다(PRD §7.14). 목록에는 대표 레코드만 나온다(아래) |
| `folder_view` | 저장소 함수 | 폴더 경로, 표시 이름, 상위 폴더, 등록 사진 수(하위 폴더 포함, 파일 수), 대표 사진(하위 폴더 포함 경로 자연 정렬 첫 이미지), 최근 사진(`added_at` 최대) |
| `album_view` | 저장소 함수 | 앨범 공통 속성, 표시 이름, 포스터(지정 또는 최종 목록 첫 사진), 결과 사진 수(DB 기준, PRD §7.5) |

**대표 레코드**(PRD §7.2): 같은 `identity_key`의 레코드가 둘 이상이면 사용자에게 보이는 목록과 사진 수는 `source_root`가 현재 Source 목록에 있는 레코드 중
`id`가 가장 작은 것 하나만 쓴다. 저장소 함수가 현재 Source 루트 집합을 받아 SQL에서 한 파일을 한 행으로 줄이며(페이지 나누기와 정렬 전에),
구현 방식(`GROUP BY identity_key`, 표시용 열 등)은 성능 PoC 1단계 측정으로 정한다. 스마트 앨범은 조건을 모든 레코드에 평가한 뒤 파일 단위로 줄인다
(어느 하나라도 맞으면 포함). SQL로는 대표 레코드가 `identity_key IN (조건에 맞는 현재 Source 레코드의 identity_key)`를 만족하는지 본다.
상관 `EXISTS`는 쓰지 않는다(제곱으로 느려진다, [research R17 addendum 2026-11-28](research.md)).

## 5. 검증 규칙

| 대상 | 규칙 | 출처 |
|---|---|---|
| 앨범 이름 | 앞뒤 공백 제거 → NFC → 비어 있지 않음 → 표시 폭 ≤ 40(East Asian Width W·F = 2, 결합 문자 = 0, 나머지 1) → `name_key` 고유 | PRD §7.5 |
| 공개 ID | 시스템 `^system\.[a-z0-9-]+$`, 사용자 소문자 UUID | PRD §7.5 |
| 표준 앨범 구성원 | 등록된 사진·폴더(그 아래 등록 사진이 있음)·사용자 앨범만. 시스템 앨범 불가 | PRD §7.7 |
| 앨범 순환 | `album_member.member_album_id`와 `smart_condition.ref_album_id`를 합친 그래프에서 저장 후 상태로 DFS. 순환이면 저장 거부 | PRD §7.5 |
| 스마트 정의 | [contracts/smart-album-query.md](contracts/smart-album-query.md)의 필드·연산자·값 형식, 괄호 짝 | PRD §7.8 |
| 위·경도 | 위도 −90–90, 경도 −180–180, (0,0)은 값 없음으로 본다 | 구현 판단 |
| 사진 레코드 고유성 | `(source_root, identity_key)`가 고유. 같은 파일은 소속 Source마다 레코드 하나 | PRD §4.1 |
| 편집 저장 | 편집 시작 뒤 삭제된 대상을 가리키는 구성원·조건은 빼고 저장, 뺀 건수 보고 | spec FR-054 |

**DB 제약과 애플리케이션 검증의 경계**(specs-review L-03): §3의 `CHECK`, 트리거, FK, UNIQUE는 DB가 강제한다. 위 표의
나머지는 저장소 계층(`storage/`)이 쓰기 전에 검사한다. 특히 다음은 DB가 강제하지 않는다.

- 스마트 앨범마다 범주 행이 정확히 5개 있는지(행 단위 `CHECK`로는 표현할 수 없다)
- 이름 표시 폭, 공개 ID 형식, 간접 순환, 스마트 정의의 값 형식

DB를 열 때는 이 규칙을 다시 검사하지 않는다. 저장소 테스트는 손상 DB(범주 4개, 형식이 틀린 공개 ID)를 읽어도 예외 없이
해당 앨범을 건너뛰고 경고를 남기는지 확인한다.

## 6. 상태 전이

### 6.1 사진 레코드

```mermaid
stateDiagram-v2
    [*] --> Registered: 스캔·추가(제외 규칙 통과)
    Registered --> Registered: 다시 처리(수정 시각 또는 위치 처리 상태 변경)
    Registered --> [*]: 제거·정리·자동 업데이트 삭제
```

- 소속 Source(`source_root`)가 현재 Source 목록에 없게 되면(Source 등록 삭제) 그 레코드는 정리·자동 업데이트가 삭제한다. 같은 파일의 다른 Source
  소속 레코드는 영향을 받지 않는다(PRD §7.4.1). 삭제 전에는 유효성 검사와 대표 레코드 선택이 그 레코드를 무시한다.

- 다시 처리할 때 `location_state`를 현재 설정으로 맞춘다. 0이면 위치 열을 모두 비우고, 1이면 국가·도시를 비운다
  (PRD §7.14 표). 상태 1인 레코드를 2로 바꿀 때(국가/도시 변환만 켠 경우)는 파일 수정 시각과 `rel_path`가 그대로면 파일을 읽지 않고
  저장된 위/경도로 국가·도시를 채운다([research R10 addendum 2026-11-28](research.md)).
- 수정 시각과 위치 처리 상태가 그대로여도 저장한 `file_size`가 나열한 크기와 다르면(버전 3 전의 레코드는 비어 있음) 파일을 읽지
  않고 크기만 저장한다. 갱신으로 센다. 국가·도시만 채우거나 `rel_path`만 바꾸는 쓰기도 크기를 함께 저장한다(2026-12-05, T252).
- 삭제하면 같은 트랜잭션에서 FK가 사진 구성원을 지우고, 애플리케이션이 등록 사진이 남지 않은 폴더 구성원을 지운다.
  포스터는 FK가 NULL로 바꾼다. "빈 앨범 자동 삭제"가 켜져 있으면 빈 앨범(구성원이 없는 표준 앨범, 조건이 없는 스마트 앨범;
  결과 사진 수와 상관없다, PRD §7.5)을 연쇄 삭제한다(PRD §7.4.1). 앨범 삭제(`delete_albums`)도 같은 규칙이다(T189). 관리자 저장은
  앨범을 삭제하지 않는다(2026-12-07. 그 전에는 결과 사진 수가 0인 앨범을 지웠다, T186).

### 6.2 쓰기 작업

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: 가장 오래된 대기이고 실행 중 작업 없음
    queued --> cancelled: 사용자가 대기 창에서 취소
    queued --> discarded: 세션 ID가 현재와 다름(Kodi 재시작)
    running --> succeeded
    running --> failed: 예외 또는 홈 창 하트비트 30초 초과(쓰기 잠금을 얻은 뒤 다시 확인)
    running --> discarded: 세션 ID가 현재와 다름
```

### 6.3 스마트 앨범 괄호 정리

조건 행이 지워져(참조 앨범 삭제, 편집 저장 시 제외) 범주가 비면 다음을 같은 트랜잭션에서 한다.

1. 빈 범주의 `open_parens`, `close_parens`를 0으로 만든다(`media`의 괄호도 0이다. 미디어는 결합식에 참여하지 않으므로 아래 짝 맺기에서 빠진다).
2. 조건 있는 범주를 위에서부터 훑어, 대응하는 여는 괄호가 없는 닫는 괄호를 지운다.
3. 끝까지 남은 여는 괄호는 아래쪽 범주부터 지운다. 여는 괄호는 뒤따르는 가장 가까운 닫는 괄호와 짝을 맺고(`(A (B) C`에서 둘째 괄호끼리),
   짝이 없는 여는 괄호를 모두 지운다. 그래서 지우는 순서는 결과에 영향이 없고, 남은 개수만큼 아래쪽 범주의 괄호를 지우는 뜻이 아니다
   (사용자 결정 2026-11-28: `(X AND (Y) AND Z)`에서 Z가 비면 `X AND (Y)`).

예: `A AND (B OR C)`에서 C의 범주가 비면 `A AND B`가 된다. 이 규칙은 PRD에 없는 구현 판단이며, 편집 화면은 다음에 열 때
정리된 결과를 보여준다.

## 7. 마이그레이션

- 버전 N → N+1 함수를 순서대로 실행한다. 실행 전 백업(research R16), 하나의 트랜잭션, 성공 후 `user_version` 갱신.
- 동시에 여러 실행자가 열어도 research R16의 부트스트랩 절차(`BEGIN IMMEDIATE` 후 `user_version` 재확인)로 한 실행자만
  마이그레이션한다. 쓰기 대기열(`write_job`)은 쓰지 않는다.
- `user_version`이 설치된 애드온이 아는 최신보다 크면 DB를 열지 않고 알린다(PRD §7.1).
- 버전 2는 `smart_condition.joiner`를, 버전 3(2026-12-05, T252)은 `picture.file_size`를 더하고 `picture_view`를 다시 만든다.
- 버전 4(2026-12-07, 경로 조건, T260)는 `smart_category`의 `category` CHECK와 `position` CHECK에 `path`(5)를 더한다. SQLite는 CHECK를 바꿀 수 없으므로 `smart_category`와 `smart_condition`을 새로 만들어 행을 옮기는 단계다(`PRAGMA foreign_keys`는 트랜잭션 안에서 바꿀 수 없으므로 외래 키는 켠 채로, 행을 임시 표로 옮겨 놓고 자식 표, 부모 표 순으로 지운 뒤 다시 만들어 되돌려 넣는다. 하나의 트랜잭션에서 한다). 기존 스마트 앨범은 조건 없는 `path` 범주를 얻는다.
  기존 행의 크기는 NULL이며 다음 스캔이 폴더 목록의 크기로 채운다(파일은 읽지 않음).
- 버전 5(2026-12-08, T267)는 `album_member`에 `picture_id` 색인과 `folder_path` 색인을 더한다. 데이터는 바뀌지 않는다.
- 버전 6(2026-12-14, T269)은 대표 날짜를 저장 열로 바꾼다. SQLite는 생성 열에서 `datetime(..., 'localtime')`을 거부하므로("non-deterministic use of datetime() in a generated column") 생성 열을 저장 열로 바꿔야 하고, 3.31에는 `DROP COLUMN`이 없으므로 `picture`를 새로 만들어 행을 옮기는 단계다. 외래 키는 켠 채라(`PRAGMA foreign_keys`는 트랜잭션 안에서 바꿀 수 없다) `picture`를 지우면 `album_member`가 연쇄 삭제되고 `album.poster_picture_id`가 NULL이 되므로, 두 표의 내용을 임시 표에 옮겨 두고 `album_member`를 먼저 지운 뒤 `picture`를 다시 만들어(내부 키 `id` 그대로, `rep_date`는 새 규칙으로 채워) 색인·트리거·`picture_view`·`album_member`와 그 색인·트리거를 되살리고 포스터와 구성원을 되돌려 넣는다(버전 4와 같은 방식). 하나의 트랜잭션이고 실행 전 백업이 있다(research R16). 파일은 다시 읽지 않는다.
- 버전 8(2026-12-26, T275)은 `folder_art` 표를 더한다. 기존 데이터는 바뀌지 않으며 다음 스캔이 채운다.
- 버전 1 생성 시 시스템 앨범 5개(PRD §7.6)를 넣는다. 시스템 정의 버전이 오르면 해당 행의 `system_def_version`을
  갱신한다. 공개 ID는 바꾸거나 재사용하지 않는다.
