# Smart Album Query Definition v2

**Status**: Draft(구현 기준) | **Version**: 2 | **Date**: 2026-11-09, 개정 2026-12-07(경로 범주, v2)

스마트 앨범 조회 정의의 구조, 값 형식, 평가 의미를 정한다(PRD §7.8, spec FR-029–FR-031). 이 형식은 내보내기 파일
([export-format.md](export-format.md))에 그대로 들어가고, DB에는 [data-model.md](../data-model.md)의 `smart_*` 표로 나뉘어
저장된다. 사용자 입력은 이 구조화된 값으로만 저장하며 SQL로 실행하지 않는다.

## 1. JSON 구조

```json
{
  "version": 2,
  "categories": [
    {"category": "media",  "join": "and", "open": 0, "close": 0,
     "conditions": [{"field": "media_type", "op": "is", "value": "image"}]},
    {"category": "date",   "join": "and", "open": 1, "close": 0,
     "conditions": [{"field": "taken", "op": "after", "value": "2024-01-01"},
                    {"field": "taken", "op": "before", "value": "2024-12-31"}]},
    {"category": "place",  "join": "or",  "open": 0, "close": 1,
     "conditions": [{"field": "country", "op": "eq", "value": "Korea, Republic of"}]},
    {"category": "folder", "join": "and", "open": 0, "close": 0, "conditions": []},
    {"category": "album",  "join": "and", "open": 0, "close": 0,
     "conditions": [{"field": "album", "op": "not_in", "value": "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40"}]},
    {"category": "path",   "join": "and", "open": 0, "close": 0,
     "conditions": [{"field": "items", "op": "under", "value": "/home/user/Pictures/2024"}]}
  ],
  "sort": {"field": "taken_at", "direction": "asc"},
  "limit": null
}
```

- `categories`는 항상 여섯 개이며 순서는 `media`, `date`, `place`, `folder`, `album`, `path`로 고정이다(v2, 2026-12-07: `path`를 맨 뒤에 더했으므로 기존 범주의 순서는 그대로다). v1 정의(`version` 1, 다섯 개)는 조건 없는 `path` 범주를 더해 읽는다. 쓸 때는 늘 v2다.
- `join`은 그 범주를 앞까지의 결과와 결합하는 연산자다(`and`/`or`). 조건 있는 첫 범주(`date`, `place`, `folder`, `album`, `path` 가운데)의 `join`은 무시한다.
- `open`, `close`는 범주 앞의 여는 괄호, 뒤의 닫는 괄호 개수(0–3)다. 조건 없는 범주는 0이어야 한다. DB의 CHECK는 0–4로 그대로 두고 도메인 검증이 0–3을 요구한다(2026-12-01: 미디어를 뺀 네 범주는 서로 다른 묶음이 5가지뿐이라 괄호 2개까지로 모두 표현되므로 3이면 충분하다).
- `media` 범주는 결합식에 참여하지 않는다: `join`은 `"and"`, `open`과 `close`는 0으로 **고정**이다(2026-12-01). 아니면 `validate()`가 `bad_join`(`join`) 또는 `bad_paren_count`(`open`·`close`)를 낸다. 미디어 조건은 §3 규칙 4대로 나머지 결과에 독립적으로 AND된다.
- `conditions[].join`(선택, 기본 `"and"`)은 그 조건을 **같은 범주의 앞 조건들의 결과**와 결합하는 연산자(`and`/`or`)다(2026-12-01). 범주의 첫 조건의 `join`은 무시한다(저장값은 보존). `join`이 없는 정의(이전 파일)는 모두 `"and"`다. 내보낼 때(`to_json`)는 `"and"`가 아닐 때만 `join`을 쓴다(그래서 `join`을 쓰지 않던 정의는 파일이 그대로다). `media` 조건의 `join`은 `"and"`로 고정이고 아니면 `validate()`가 `bad_join`(`join`, 그 조건의 위치)을 낸다. 버전은 1 그대로다(선택 항목이라 이전 파일을 그대로 읽는다).
- `album` 조건의 `value`는 내보내기 파일에서는 대상 앨범의 공개 ID, DB에서는 `ref_album_id`다.

## 2. 필드와 연산자

| 범주 | `field` | `op` | `value` |
|---|---|---|---|
| `media` | `media_type` | `is` | `"image"` 또는 `"video"`. 조건은 최대 1개. 조건이 없으면 All. 결합식 밖에서 AND된다(§3) |
| `date` | `rep_date`, `taken`, `added` | `before`, `after` | `"YYYY-MM-DD"` |
| | | `within_days` | 정수 1–36500 |
| | | `empty`, `not_empty` | `null` |
| `place` | `country`, `city` | `eq`, `ne`, `contains`, `not_contains`, `starts_with` | 문자열 1–100자(앞뒤 공백 제거 후) |
| | | `empty`, `not_empty` | `null` |
| `folder` | `folder1`–`folder5`, `last_folder` | `place`와 같음 | `place`와 같음. 조건은 최대 6개 |
| `album` | `album` | `in`, `not_in` | 사용자 앨범 참조(시스템 앨범 불가) |
| `path` | `items` | `under`(기본), `in` | 사진 소스 아래 폴더의 동일성 키 경로(NFC, 스킴·호스트 소문자, 후행 구분자 없음, 자격 증명 없음; PRD §7.2). 문자열 1–2000자. 조건은 최대 6개. `in`은 규칙 7 |

`taken`은 촬영 시각, `added`는 등록 시각이다. `rep_date`는 대표 날짜(PRD §7.2): 유효한 촬영 시각이 있으면 촬영 시각, 없으면 유효한 파일 수정 시각과 등록 시각 중 이른 쪽이며(2026-12-14), DB의 `picture.rep_date` 열이다(2026-12-01 사용자 요청). 값이 늘 있으므로 `empty`는 항상 거짓, `not_empty`는 항상 참이다. 필드 목록의 순서(UI의 선택 순서)는 `rep_date`, `taken`, `added`이고, 첫 항목이 새 행의 기본 필드다(UI 이름은 "Date", 한국어 "날짜"; 사용자 2026-12-01). 필드만 늘었으므로 계약 버전은 그대로 v1이다. `rep_date`를 쓰는 정의는 이 필드를 모르는 옛 버전에서 `unknown_field`로 열리지 않는다.

## 3. 결합 규칙

1. `date`, `place`, `folder`, `album`, `path` 가운데 조건 있는 범주만 순서대로 꺼낸다(`media`는 식에 넣지 않는다). 각 범주의 조건은 조건의 `join`(첫 조건 것은 무시)으로 왼쪽부터 결합해(AND와 OR의 우선순위가 같다) 하나의 항 `T`로 만든다. 모두 AND이면 조건 전체를 AND한 항 하나다(`A AND B OR C` = `(A AND B) OR C`).
2. 다음 토큰열을 만든다: 첫 범주는 `"(" * open, T, ")" * close`, 이후 범주는 `join, "(" * open, T, ")" * close`.
3. 검증: 왼쪽부터 셀 때 열린 괄호 수가 음수가 되지 않고, 끝에서 0이어야 한다. 아니면 저장하지 않는다(PRD §7.8).
4. 평가: AND와 OR는 우선순위가 같고 왼쪽부터 결합하며 괄호 안을 먼저 계산한다.
   - `날짜 OR 장소 AND 폴더` = `(날짜 OR 장소) AND 폴더`
   - `날짜 AND (장소 OR (폴더 AND 앨범))`은 장소 `open=1`, 폴더 `open=1`, 앨범 `close=2`
   - 미디어 조건이 있으면 식 전체와 AND로 결합한다: `media AND (식)`. 그래서 `video`, `날짜 OR 장소`는 "날짜나 장소에 맞는 비디오"다(2026-12-01 이전에는 미디어가 첫 범주로 식 안에 있어 `video OR 날짜`처럼 쓸 수 있었다).
5. 날짜·장소·폴더·앨범·경로 범주에 조건이 하나도 없으면(미디어 유형 조건만 있어도) 그 스마트 앨범은 **빈 앨범**이다. 스마트 앨범이 빈 앨범인 경우는 이것뿐이다. 조건이 있으면 결과가 0이어도 빈 앨범이 아니다(PRD §7.5, 2026-12-07). 결과가 라이브러리 전체가 아니라 비어 있고 DB 결과 수는 0이다(사용자 결정 2026-11-29). 식 트리(`build_expr`)는 조건이 전혀 없을 때 `All`을 돌려주지만 스마트 앨범에서 그것은 "전체"를 뜻하지 않는다. 이 정의는 `validate()`를 통과한다(읽을 수 있는 정의이므로 손상으로 보지 않는다). 저장 흐름이 거절한다: `Check`와 `Save`는 `no_conditions` 오류를 낸다([album-manager-ui §4](album-manager-ui.md#4-스마트-앨범-관리자)).
7. **`path`의 `in`**(2026-12-07): `in` 조건은 정의 전체에서 유일한 조건이어야 한다. 같은 범주의 다른 조건이나 다른 범주의 조건이 있으면
   `validate()`가 `path_in_not_alone`을 낸다. `media` 조건은 조건으로 세지 않으며 허용한다(사용자 결정 2026-12-07): 결과의 하위 폴더 항목은 늘 들어가고
   폴더 바로 안의 사진·비디오는 그 유형만 남는다(`media`가 없으면 둘 다). `limit`은 읽을 때 무시하고 `null`로 저장한다. `sort`는 다른 정의처럼
   저장하고 읽는다(사용자 결정 2026-12-25). 결과는 하위 폴더 항목(`/v1/folders?path=`와 같은 순서)에 이어 `sort` 순서의 폴더 바로 안의 사진이며,
   재귀 슬라이드쇼는 모든 깊이의 사진을 `sort` 순서로 낸다. 결과 수는 폴더 항목을 포함한 항목 수다. 다른 앨범의 구성원·`album` 조건·포스터 후보로는 폴더 바로 안의 사진만 쓴다.
   `under`는 폴더와 모든 하위 폴더의 사진을 평평하게 내며 다른 조건과 결합한다.
6. 조건은 사진 레코드마다 평가한다. 같은 파일의 레코드가 둘 이상이면(중첩 Source, PRD §4.1) 어느 하나라도 조건에 맞을 때 그 파일을 한 번만
   결과에 넣는다. `folder1`–`folder5`는 레코드의 소속 Source 루트부터 세므로 Source마다 값이 다를 수 있다(PRD §4.3, §7.8).

## 4. 비교 규칙

| 대상 | 규칙 |
|---|---|
| 문자열 | NFC 정규화 후 `casefold()`로 비교. `contains`·`starts_with`는 부분 문자열 비교이며 와일드카드가 없다 |
| 날짜 | 일 단위. `before`는 그날 이하, `after`는 그날 이상. `within_days N`은 오늘(기기 현지 날짜)을 포함한 최근 N일 |
| 촬영일 | 이미지는 EXIF 현지 시각, 비디오는 Kodi 시간대로 바꾼 현지 시각(PRD §7.2) |
| 대표 날짜 | DB 열 `rep_date`(PRD §7.2, data-model §3)의 날짜 부분을 위 "날짜" 규칙으로 비교한다 |
| 값 없음 | 긍정 연산자(`is`, `eq`, `contains`, `starts_with`, `before`, `after`, `within_days`)는 거짓, 부정 연산자(`ne`, `not_contains`)는 참 |
| 위치 설정 | `country`·`city`는 위치 사용이나 국가/도시 변환 설정과 상관없이 DB에 저장된 값으로 평가한다(2026-12-01 사용자 결정). 설정을 끄고 다음 처리가 값을 지우면 그때부터 모든 사진에서 값 없음이다. 저장된 조건은 그대로 둔다 |
| `album` | 대상 앨범의 현재 최종 결과(유효성 검사 전 DB 기준)에 사진이 있는지. 대상이 `path`의 `in` 앨범이면 그 폴더 바로 안의 사진이다 |
| `path` | 값과 사진 경로를 NFC로 비교하고 대소문자를 구분한다. `under`는 사진의 폴더 경로가 값과 같거나 값 + `/`로 시작할 때, `in`은 같을 때 참이다(폴더 구분자 단위: `/Photos`는 `/Photos2`를 포함하지 않는다). `LIKE`를 쓰지 않는다(`%`·`_` 이스케이프 문제를 피한다). 값은 파일 시스템으로 확인하지 않는다 |

## 5. 정렬과 개수

| `sort.field` | 의미 | `direction` |
|---|---|---|
| `file_name` | 파일명 자연 정렬 | `asc`/`desc` |
| `path` | 전체 경로 자연 정렬 | `asc`/`desc` |
| `rep_date` | 대표 날짜(PRD §7.2; UI "Date", 한국어 "날짜"). 2026-12-25 추가, 계약 버전은 그대로다. 이 값을 모르는 옛 버전은 거부한다 | `asc`/`desc` |
| `added_at` | 등록 시각 | `asc`/`desc` |
| `taken_at` | 촬영 시각(기본값, `asc`) | `asc`/`desc` |
| `random` | 열 때마다 새로 섞음 | `null` |

- 정렬 값이 없는 항목은 방향과 관계없이 뒤로 보낸다. 같으면 경로 자연 정렬 오름차순(spec FR-053).
- `limit`은 `null` 또는 1–10000이다. 정렬 순서대로 유효성 검사(PRD §7.9)를 통과한 항목에 적용한다.

## 6. 참조 앨범 삭제와 괄호 정리

참조 앨범이 삭제되거나(`path` 조건은 가리키는 폴더가 사라져 PRD §7.4.1이 지울 때) 그 조건이 지워지고, 범주가 비면 [data-model.md §6.3](../data-model.md#63-스마트-앨범-괄호-정리)의
규칙으로 괄호를 정리한다.

## 7. 표준 예제(계약 테스트)

`tests/contract/test_smart_album_query_v1.py`는 PRD §10 AC 16의 예제를 고정 데이터로 검증한다.

| 예제 | 정의 요약 | 기대 |
|---|---|---|
| 괄호 없음 | `날짜 OR 장소 AND 폴더` | `(날짜 OR 장소) AND 폴더`와 같은 결과 |
| 단일 그룹 | `날짜 AND (장소 OR 폴더)` | 괄호 우선 |
| 중첩 그룹 | `날짜 AND (장소 OR (폴더 AND 앨범))` | 괄호 우선, 안쪽부터 |
| 미디어는 바깥 AND | `video`, `날짜 OR 장소` | 날짜나 장소에 맞는 비디오만(이미지는 날짜에 맞아도 제외) |
| 미디어 고정 | 미디어의 `join`이 `or`, 또는 `open`·`close`가 0이 아님 | `validate()`가 거절 |
| 조건 없는 범주 | 가운데 범주가 비어 있음 | 그 범주를 건너뛰고 결합 |
| 괄호 불일치 | `close`가 먼저 나옴, 또는 합이 다름. `open`·`close`가 3보다 큼 | 저장 거부 |
| 값 없는 필드 | `country ne "X"`, `country eq "X"` | 값 없는 사진은 앞은 포함, 뒤는 제외 |
| 날짜 경계 | `after D`, `before D`, `within_days 1` | 그날 포함, 오늘만 |
| 경로 `under` | `path under /a` | `/a`와 모든 하위 폴더의 사진. `/a2`의 사진은 제외 |
| 경로 `in` 단독 | `path in /a` | 하위 폴더 항목과 `/a` 바로 안의 사진, 항목 수에 폴더 포함 |
| 경로 `in` 혼합 | `path in /a`와 다른 범주의 조건, 또는 같은 범주의 다른 행 | `validate()`가 `path_in_not_alone` |
| 경로 `in` + 미디어 | `path in /a`와 `media video` | 하위 폴더 항목(늘)과 `/a` 바로 안의 비디오만, 항목 수에 폴더 포함 |
| 빈 정의 | 날짜·장소·폴더·앨범·경로 조건이 하나도 없음(미디어 유형만 있어도) | 빈 앨범: 결과 없음, 수 0. 저장 흐름은 거절 |
