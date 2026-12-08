# Export File Format v1

**Status**: Draft(구현 기준) | **Version**: 1 | **Date**: 2026-11-09, 2026-11-10 보완, 2026-12-03 보완(Phase 11 사전 점검)

라이브러리 내보내기·가져오기 파일 형식이다(PRD §7.13, spec FR-042–FR-045). 사진 파일은 포함하지 않는 DB 레코드 백업이다.

## 1. 파일

- UTF-8 JSON 한 개. 파일명 `picturelib-export-YYYYMMDD-HHMMSS.json`. 저장 폴더는 사용자가 Kodi 폴더 선택 창으로 고른다.
- 같은 이름의 파일이 이미 있으면 `-2`, `-3` … 접미사를 붙인다(덮어쓰지 않는다).
- 같은 폴더의 임시 파일(`.picturelib-export-*.tmp`)에 모두 쓴 뒤 최종 이름으로 바꾼다. 취소나 오류가 나면 임시 파일을
  지우므로 부분 파일이 남지 않는다.
- 전체 내용은 SQLite 읽기 트랜잭션 하나에서 읽는다. 그래서 내보내는 동안 다른 쓰기 작업이 실행돼도 한 시점의 스냅샷이
  된다(WAL).
- 자격 증명이 들어간 경로를 담지 않는다(헌법 원칙 III). 모든 경로는 동일성 키다.
- 내보내기가 끝나면 OK 단추 하나인 대화상자를 띄운다. 결과를 알리는 별도의 알림은 없다(사용자 결정 2026-12-03).
  1. "N 레코드, M 앨범을 내보냈습니다." (항상. 파일에 쓴 사진 레코드 수와 앨범 수)
  2. "손상된 L 앨범은 제외했습니다." (§2의 손상된 앨범이 있을 때만)
  - 영어 문구는 §4 "결과"의 `(s)` 규칙을 따른다: "Exported N record(s), M album(s).", "Excluded L damaged album(s)."
- 파일을 쓸 수 없으면 실패 대화상자(FR-052)에 "내보내기 실패: 선택한 폴더에 파일을 쓸 수 없습니다. 쓰기 권한과 남은 공간을
  확인하세요."(영어 "Export failed: the file could not be written to the selected folder. Check write permission and free
  space.")를 보이고, 원인은 로그에 남긴다(사용자 승인 2026-12-03).

## 2. 구조

```json
{
  "format": "picturelib-export",
  "format_version": 1,
  "schema_version": 5,
  "addon_version": "0.1.0",
  "exported_at": "2026-11-09 21:30:00",
  "pictures": [
    {
      "key": "smb://192.0.2.10/share-1/2024/Seoul/a.jpg",
      "source_root": "smb://192.0.2.10/share-1",
      "rel_path": "2024/Seoul/a.jpg",
      "media_type": "image",
      "added_at": "2026-11-01 10:00:00",
      "file_mtime": "2024-05-03T03:00:00Z",
      "file_size": 2481234,
      "taken_at": "2024-05-03 11:58:21",
      "orientation": 1, "width": 4032, "height": 3024,
      "location_state": 2,
      "latitude": 37.5665, "longitude": 126.978,
      "country": "Korea, Republic of", "city": "Seoul"
    }
  ],
  "albums": [
    {
      "public_id": "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40",
      "type": "standard",
      "name": "가족 여행",
      "created_at": "2026-11-02 09:00:00",
      "modified_at": "2026-11-03 09:00:00",
      "poster": "smb://192.0.2.10/share-1/2024/Seoul/a.jpg",
      "members": [
        {"kind": "picture", "ref": "smb://192.0.2.10/share-1/2024/Seoul/a.jpg"},
        {"kind": "folder", "ref": "smb://192.0.2.10/share-1/2024/Busan"},
        {"kind": "album", "ref": "0b7d3c51-1e1f-4a8e-8d2a-9c4e5f6a7b8c"}
      ]
    },
    {
      "public_id": "0b7d3c51-1e1f-4a8e-8d2a-9c4e5f6a7b8c",
      "type": "smart",
      "name": "2024년 사진",
      "created_at": "2026-11-02 09:10:00",
      "modified_at": "2026-11-02 09:10:00",
      "poster": null,
      "query": {"version": 1, "categories": ["..."], "sort": {"field": "taken_at", "direction": "asc"}, "limit": null}
    }
  ]
}
```

| 필드 | 규칙 |
|---|---|
| 최상위 | `format`, `format_version`, `pictures`, `albums`는 필수. `schema_version`(내보낸 DB의 스키마 버전), `addon_version`, `exported_at`은 참고 정보이며 가져오기 판정에는 `format_version`만 쓴다 |
| `pictures[]` | 경로 유효성과 관계없이 모든 레코드. 같은 파일이 여러 Source의 레코드를 가지면(중첩 Source) 레코드마다 한 항목이며 `key`가 같을 수 있다. 순서는 `key`의 코드포인트 오름차순, 같으면 `source_root`의 코드포인트 오름차순 |
| 사진 필드 | 필수: `key`, `source_root`, `rel_path`, `media_type`, `added_at`, `location_state`. 선택: `file_mtime`, `file_size`(0 이상의 정수, 바이트; 2026-12-05 T252에서 추가, 없는 파일도 가져온다), `taken_at`, `orientation`, `width`, `height`, `latitude`, `longitude`, `country`, `city`. 값이 없는 선택 필드는 쓰지 않는다(가져오기는 `null`도 값 없음으로 본다) |
| `location_state`, 위치 필드 | `location_state`는 0(위치 끔), 1(좌표), 2(좌표와 국가·도시)다(data-model §3). 위치 필드와 함께 **현재 위치 설정과 관계없이 DB에 저장된 값 그대로** 내보낸다. 그래서 위치를 끈 뒤 다시 처리하기 전에 내보내면 파일에 좌표·국가·도시가 들어간다(사용자 결정 2026-12-03) |
| 시각 | `file_mtime`은 DB 저장값인 UTC `YYYY-MM-DDTHH:MM:SSZ`다. 다른 시각(`added_at`, `taken_at`, `created_at`, `modified_at`, `exported_at`)은 현지 시각 `YYYY-MM-DD HH:MM:SS`다 |
| `albums[]` | 사용자 앨범만(`standard`, `smart`). 시스템 앨범은 넣지 않는다. 순서는 앨범 의존 순서와 관계없이 `created_at`
  오름차순, 같으면 `public_id` 오름차순(공개 값만으로 결정적이며, 가져오기의 순환 판정 순서가 된다) |
| 앨범 필드 | 필수: `public_id`, `type`(`standard`, `smart`), `name`, `created_at`, `modified_at`, 표준은 `members`, 스마트는 `query`. 선택: `poster` |
| `members[]` | 표준 앨범 구성원을 추가 순서대로. 항목은 `kind`(`picture`, `folder`, `album`)와 `ref`다. `picture`·`folder`의 `ref`는 동일성 키, `album`은 공개 ID. 같은 `key`의 레코드가 여럿이면 `picture`는 가져올 때 대표 레코드(PRD §7.2)로 풀린다. 한 앨범에 같은 파일의 레코드 둘이 구성원이면(DB는 허용) 앞의 하나만 쓴다 |
| `query` | 스마트 앨범 정의([smart-album-query.md](smart-album-query.md)). `album` 조건 값은 공개 ID |
| `poster` | 포스터 사진의 동일성 키 또는 `null` |
| 손상된 앨범 | 스마트 정의를 읽을 수 없는 앨범(공개 ID 형식이 틀린 앨범을 참조하는 정의 포함)과 공개 ID 형식이 틀린 사용자 앨범은 내보내지 않는다. 공개 ID 형식이 틀린 앨범을 가리키는 표준 앨범 구성원도 쓰지 않는다. 로그 경고와 결과 대화상자의 건수(§1)로 알린다 |

## 3. 가져오기 검증(시작 전)

다음 중 하나라도 해당하면 가져오기를 시작하지 않고 알린다(PRD §7.13).

- JSON이 아니거나 `format`이 다름.
- `format_version`이 현재보다 큼(이전 버전은 변환한다).
- 필수 필드 누락, 형식 위반(시각 형식, `media_type`, `system.`으로 시작하지 않는 앨범 공개 ID가 소문자 UUID가 아님 등).
  `system.*` 공개 ID의 앨범 행은 형식 검증에서 거부하지 않고 병합에서 행 단위로 무시한다(§4, PRD §7.13).
- DB 제약(data-model §3)을 벗어난 값(`location_state`, `orientation`, `width`, `height`, `file_size`, 위·경도 범위, 자료형).
- 경로 값(`source_root`, `key`, `picture`·`folder` 구성원의 `ref`, `poster`)이 동일성 키가 아님(자격 증명이 든 경로 포함),
  또는 `key`가 `identity_key(source_root + "/" + rel_path)`와 다름(`rel_path`는 디스크 표기라 문자열을 그대로 비교하지
  않는다).
- `rel_path`가 Source 루트 아래의 상대 경로가 아님: 비어 있거나, `/`로 나눈 조각 가운데 빈 것, `.`, `..`이 있음(손으로
  만든 파일이 Source 밖의 파일을 등록하지 못하게 한다).
- 앨범 이름이 이름 규칙(data-model §5: 비어 있음, 표시 폭 40 초과)을 어김.
- 파일 안에서 사진 `(source_root, key)` 쌍 또는 앨범 `public_id`가 중복.
- 스마트 앨범 `query`가 v2 형식 위반(괄호 불일치, 경로 조건 값 규칙, `path_in_not_alone` 포함). 파일 전체를 거부한다(2026-12-07: 앨범만 건너뛰는 처리는 없다).

알림 문구(사용자 승인 2026-12-03):

| 상황 | 한국어 | 영어 |
|---|---|---|
| 내보내기 파일이 아니거나 읽을 수 없음 | PictureLib 내보내기 파일이 아니거나 읽을 수 없습니다. | This is not a PictureLib export file, or it cannot be read. |
| 더 새 형식 버전 | 더 새 버전의 PictureLib에서 만든 파일입니다. 애드온을 업데이트한 뒤 다시 시도하세요. | This file was made by a newer version of PictureLib. Update the add-on and try again. |
| 내용이 형식에 맞지 않음 | 파일 내용이 형식에 맞지 않아 가져오지 않았습니다. 로그를 확인하세요. | Nothing was imported: the file content does not match the format. Check the log. |
| 병합 전 백업 실패 | 백업을 만들지 못해 가져오지 않았습니다. | Nothing was imported: the backup could not be made. |

## 4. 병합

- 검증 후 추가·갱신·충돌·건너뜀 예상 건수와 충돌 처리 결과를 보여주고 확인을 받는다. 건너뜀은 이유별로 보이고, 추가할
  Source 루트도 여기서 안내한다. 미리보기는 `import` 쓰기 작업
  안에서 병합을 실행하고 되돌려서 만든다. 그래서 확인 창이 열려 있는 동안 다른 쓰기 작업은 기다린다(정리와 같다).
- 하나의 트랜잭션으로 실행하고(시작할 때 쓰기 잠금을 잡는다. 미리보기도 같다), 확인 뒤 병합 전에 백업을 만든다
  (research R16). 실패하면 되돌린다.
- 가져오기는 사진 파일의 내용을 읽지 않는다. 접근 확인은 폴더 목록으로 한다. Source 루트를 먼저 열어 보고 열리지
  않으면 그 Source의 레코드를 모두 건너뛴다.
- 스캔 제외 규칙(제외 경로, glob, "스캔 시 비디오 클립 제외")은 적용하지 않는다. 제외 규칙은 스캔과 자동 업데이트의
  규칙이다(사용자 결정 2026-12-03).
- 충돌 처리는 PRD §7.13 표를 따른다. 요약:

| 대상 | 처리 |
|---|---|
| 현재 Source 목록에 없는 `source_root`의 레코드 | 파일이 열려도 건너뛰고 추가할 Source 루트를 안내(같은 루트는 한 번만) |
| 접근할 수 없는 레코드 | 건너뜀 |
| 같은 `(source_root, key)`의 기존 레코드 | 기존 ID 재사용. 기존 레코드의 값을 우선하고, 값 없는 필드만 보완 |
| 새 레코드 | 내보낸 `added_at`, `file_mtime`, `file_size` 유지(파일이 바뀌었으면 다음 스캔이 다시 읽는다) |
| 구성원·포스터가 가리키는 사진·폴더 | 병합 결과 DB의 현재 Source 레코드로 푼다(`picture`는 대표 레코드, `folder`는 그 아래 등록 사진이 있어야 함). 그래서 파일의 레코드를 건너뛰었어도 같은 파일의 다른 현재 Source 레코드가 DB에 있으면 연결된다. 없으면 건너뜀. 포스터는 앨범을 저장할 때와 같이 병합 뒤 그 앨범의 결과에 든 것만 지정한다 |
| 같은 공개 ID의 표준 앨범 | 기존 이름·순서 유지, 가져온 구성원을 순서대로 뒤에 추가(중복 제외). 기존 포스터가 없을 때만 포스터 적용. 추가한 것이 있을 때만 수정 시각을 바꾼다 |
| 같은 공개 ID의 스마트 앨범 | 기존 정의 유지, 건너뜀으로 보고 |
| 같은 공개 ID, 다른 유형 | 가져온 앨범 건너뜀 |
| 다른 공개 ID, 같은 이름 | ` (2)`, ` (3)` … 접미사. 표시 폭 40을 넘으면 이름 부분을 잘라 맞춤 |
| 순환을 만드는 구성원·조건 | 병합 결과 전체 그래프 기준, 파일 순서대로 추가하다 순환이 되는 것을 건너뜀 |
| 없는 앨범을 가리키는 구성원·`album` 조건 | 그 구성원·조건 건너뜀(조건의 범주가 비면 괄호 정리). `system.*` ID를 가리키는 구성원도 같다 |
| `system.*` 공개 ID | 무시 |

### 확인 창(사용자 승인 2026-12-03)

미리보기는 예/아니요 창이다. 제목 줄, 1행, 질문 줄은 항상, 나머지 줄은 그 줄의 수 가운데 0보다 큰 것이 있을 때만 보인다.
제목 줄은 bullet level 2, 1–5행은 level 3이다(AGENTS.md "Bullet level notation": level 2는 공백 2칸과 `✓` U+2713,
level 3은 공백 4칸과 `•` U+2022, bullet 뒤 공백 1칸). 질문 줄 앞에는 빈 줄이 하나 있고, 질문 줄에는 bullet이 없다.

| 줄 | bullet | 한국어 | 영어 |
|---|---|---|---|
| 제목 | level 2 | 가져오기 요약 | Import summary |
| 1 | level 3 | 추가: N 레코드, M 앨범 | Add: N record(s), M album(s) |
| 2 | level 3 | 갱신: P 레코드, Q 앨범 | Update: P record(s), Q album(s) |
| 3 | level 3 | 건너뛰는 항목(레코드 K, 앨범 L): 이미 있음 A, 사진 소스 없음 B, 접근 불가 C | Item(s) to skip (record(s): K, album(s): L): A already present, B without a picture source, C inaccessible |
| 4 | level 3 | 이름이 바뀌는 앨범 R, 구성원·조건이 빠지는 앨범 N' | Album(s) to rename: R, album(s) losing member(s) or condition(s): N' |
| 5 | level 3 | 미등록 사진 소스: 경로, 경로 | Unregistered picture source(s): path, path |
| 질문 | 없음 | (빈 줄 뒤) 가져올까요? | (after an empty line) Import? |

여기의 N·M은 새로 추가하는 수, P·Q는 빈 칸을 보완하거나 구성원·포스터를 더하는 수다(아래 "결과"의 N·M은 N+P, M+Q).

3행과 4행은 실물 확인 뒤 사용자가 바꾸었다(2026-12-03). 같은 날 사용자가 bullet 배치, 제목 줄, 빈 줄, 5행의
"미등록 사진 소스"를 정했다.

- 3행: K는 A+B+C, L은 이유와 관계없이 건너뛰는 앨범 수다. 콜론 뒤에는 1 이상인 이유만 보이고, 셋이 모두 0이면 콜론 뒤를
  쓰지 않는다(예: "건너뛰는 항목(레코드 8, 앨범 0): 사진 소스 없음 8"). K나 L이 0보다 클 때만 보인다.
- 4행: N'은 구성원이나 `album` 조건이 하나라도 빠지는 **앨범의 수**다(순환 때문에 빠지는 것 포함, 포스터만 빠지는 앨범은
  제외). 빠지는 구성원·조건의 수는 로그에 있다.

### 위치(사용자 결정 2026-12-03)

저장할 수 있는 위치 상태를 정하고, 그 상태가 허용하는 위치 값만 쓴다(0 없음, 1 위·경도, 2 위·경도와 국가·도시).

| 대상 | 위치 상태 | 저장 |
|---|---|---|
| 새 레코드 | 파일의 `location_state`와 현재 설정의 상태 중 낮은 쪽 | 그 상태로 저장하고, 허용하는 값만 넣음 |
| 기존 레코드 | 레코드의 `location_state`와 현재 설정의 상태 중 낮은 쪽 | 허용하는 빈 칸만 보완하고, 기존 값과 상태는 유지 |

위·경도는 둘이 함께 있을 때만 넣는다(보완도 기존 레코드에 둘 다 없을 때만). (0,0)은 값 없음으로 본다(data-model §5).

저장 상태가 현재 설정과 다른 레코드는 다음 스캔·업데이트가 PRD §7.14 표대로 다시 처리한다.

### 빈 앨범(사용자 결정 2026-12-03)

- 구성원이 모두 건너뛰어진 앨범과 조건이 모두 빠진 스마트 앨범도 만든다. 가져오기는 "빈 앨범 자동 삭제"의 연쇄 삭제를
  실행하지 않는다.
- "새로 만든 빈 앨범"은 이번 가져오기가 새로 만든 앨범 가운데 병합 뒤 빈 앨범인 앨범이다. 빈 앨범은 구성원이 하나도 없는 표준
  앨범과 조건이 하나도 없는 스마트 앨범(미디어 유형 조건은 세지 않는다)이며 결과 사진 수와 상관없다(PRD §7.5, 2026-12-07. 그 전에는
  결과 사진 수가 0인 앨범이었다).

### 결과(사용자 결정 2026-12-03)

- 가져오기가 끝나면 OK 단추 하나인 대화상자를 띄운다. 결과를 알리는 별도의 알림은 없다.
  1. "N 레코드, M 앨범을 가져왔습니다." (항상, bullet level 2)
  2. "이미 있거나 가져올 수 없는 항목(K 레코드, L 앨범)은 건너뛰었습니다.[CR]로그를 확인하세요." (K나 L이 0보다 클 때만,
     level 3)
  3. "빈 앨범 E개가 생성되었습니다: 앨범1 ... 앨범E" (새로 만든 빈 앨범이 있을 때만, 이름은 모두 나열, level 3)
  4. "\"빈 앨범 자동 삭제\"가 켜져 있으면 다음에 사진이나 앨범을 삭제할 때[CR](라이브러리 정리 포함) 함께 지워집니다."
     (3과 같은 때만, 3에 이어지는 줄. 스캔은 레코드를 지우지 않으므로 "갱신할 때"라고 쓰지 않는다)
     영어: "If \"Delete empty albums automatically\" is on, they are deleted the next time pictures or albums
     are deleted[CR](cleaning the library included)."
- 2의 `[CR]` 뒤 줄과 4의 각 줄은 bullet 없이 level 3의 bullet 뒤 글자 위치에서 시작한다. 글꼴 폭에 관계없이 맞도록
  투명한 bullet(`[COLOR 00FFFFFF]• [/COLOR]`)을 앞에 둔다. Kodi가 긴 줄을 스스로 접은 줄은 맞출 수 없다.
- 2나 3이 있을 때는 1 뒤에 빈 줄을 하나 둔다. bullet 배치와 줄바꿈 위치는 사용자 결정(2026-12-03)이다.
- N은 새로 추가하거나 빈 칸을 보완한 사진 레코드 수, M은 새로 추가하거나 구성원·포스터를 더한 앨범 수다.
- K는 파일의 사진 레코드 가운데 N에 들지 않은 수, L은 파일의 앨범 가운데 M에 들지 않은 수다. 이미 있고 더한 것이 없는
  항목(같은 공개 ID의 스마트 앨범 포함), Source 목록에 없거나 접근할 수 없는 레코드, 같은 공개 ID의 다른 유형 앨범,
  `system.*` 앨범 행이 모두 든다.
- 영어 문구는 세는 명사에 단수·복수 모두 `(s)`를 붙인다. 한국어에는 붙이지 않는다: "Imported N record(s), M album(s).",
  "Skipped item(s) that already exist or cannot be imported (K record(s), L album(s)).[CR]Check the log.",
  "Created E empty album(s): ..."
- 로그에 가져오기를 실행했다는 사실, 이유별 건너뜀 건수, 추가할 Source 루트, 빈 앨범이 생겼다는 사실, 빈 앨범 목록을
  남긴다.

## 5. 버전 정책

- 2026-12-07: `format_version`은 2다. 스마트 앨범 `query`가 v2(여섯 번째 범주 `path`)가 되었다([smart-album-query.md](smart-album-query.md)). 가져오기는 v1 파일(`query` v1, 다섯 범주)을 읽어 조건 없는 `path` 범주를 더한다. v2 파일을 이 변경 전 버전은 읽지 못하고 새 형식으로 거부한다. `path` 조건 값은 검사하지 않고 그대로 가져온다(PRD §7.13).
- 하위 호환 변경(선택 필드 추가)은 `format_version`을 올리지 않는다. 가져오기는 모르는 필드를 무시한다. 단, 스마트
  앨범의 `query`는 [smart-album-query.md](smart-album-query.md)의 해석을 그대로 쓰며 모르는 키가 있으면 형식 위반이다
  (조건의 속성을 조용히 버리면 앨범의 뜻이 바뀐다).
- 필드 의미나 필수 여부가 바뀌면 `format_version`을 올리고, 가져오기는 이전 버전을 변환하는 코드를 유지한다.
- `location_state`는 첫 내보내기 구현과 배포 전에 필수 필드로 정했으므로 `format_version`은 1이다(사용자 결정
  2026-12-03).

## 6. 계약 테스트

`tests/contract/test_export_format_v1.py`: 왕복(내보내기 → 빈 DB 가져오기) 결과 동일성, §3 거부 사례, §4 충돌 표의 각 행,
파일 안에 `//...@` 형태의 자격 증명이 없음.
