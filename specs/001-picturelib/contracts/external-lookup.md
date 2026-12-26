# External Lookup Contract v1

**Status**: Approved(2026-11-09, PRD §11.1; 2026-11-26 공개 전 개정, 아래 §6) | **Version**: 2.0.0 | **Date**: 2026-11-09, 2026-12-07 추가(1.1.0, 아래 §6), 2026-12-14 추가(1.2.0, 아래 §6), 2026-12-16 추가(1.3.0, 아래 §6), 2026-12-25 수정(1.3.1, 아래 §6), 2026-12-26 `/v2/`(2.0.0, 아래 §8)

스킨과 다른 애드온이 PictureLib 사진·앨범을 Kodi 표준 디렉토리 목록으로 가져오는 공개 계약이다(PRD §7.10, 헌법 원칙 II).
이 문서에 없는 경로, 속성, DB 구조는 계약이 아니다.

## 1. 기본 규칙

- 기본 주소: `plugin://script.picturelib/v1/`
- 가변 값은 모두 쿼리 매개변수로 넘기며 URL 인코딩한다(UTF-8 퍼센트 인코딩).
- 응답은 Kodi 디렉토리(`xbmcplugin`)다. 콘텐츠 유형은 `images`다.
- **정렬 방법**(2026-12-25): 사진 항목이 하나라도 있는 `/v1/` 목록은 `addSortMethod`를 다음 순서로 부른다: `UNSORTED`(Kodi 이름
  "기본", 목록의 순서), `LABEL`(이름), `FULLPATH`(경로), `SIZE`(크기), `DATE`(날짜). 모두 `labelMask="%L"`이다(Kodi의 기본값
  `%T`는 라벨을 바꾼다). 폴더만 있는 목록과 `/internal/` 목록은 부르지 않는다. `addSortMethod`는 응답의 항목 순서를 바꾸지 않는다.
  `SORT_METHOD_DATE_TAKEN`은 Kodi 21.3의 `CPluginDirectory::AddSortMethod`가 무시하므로 쓰지 않는다.
- 모든 사진 목록은 최종 단계 유효성 검사(PRD §7.9)를 거친다. 접근할 수 없는 항목은 빠지고 DB는 바뀌지 않는다.
- **제한된 Source**(PRD §9.4: 공유 허용이 꺼졌거나 지금 잠겨 있는 Picture Source)는 없는 것처럼 다룬다. Source 경로는
  Kodi처럼 ASCII 대소문자 구분 없이 맞춘다. 가장 안쪽(경로가 가장 긴) Source(같은 길이가 여럿이면 그중 하나라도)가 제한된
  파일과 폴더는 바깥 Source를 통해서도 어떤 목록, 폴더 항목, `picturelib.count`, `thumb`, 앨범
  포스터에도 나오지 않는다. 제한된 Source 안에 따로 등록한 열린 Source는 루트 폴더 목록에 나오고, 그 파일은 그 Source의
  경로로 돌려준다. 잠금을 풀면 다음 요청부터 보인다.
- 잠금이 설정됐거나 공유 허용이 꺼진 Picture Source가 하나라도 있으면 목록을 `cacheToDisc=False`로 끝낸다(Kodi 사진 창이
  저장해 둔 목록을 애드온 없이 다시 보여 주지 않게). 그 밖에는 Kodi의 목록 저장을 그대로 둔다.
- 폴더 항목(앨범 노드, 앨범, 폴더, last 폴더, 연도, 도시)은 DB 기준으로 만들며 유효성 검사로 숨기지 않는다. Source에 접근할 수
  없어도 폴더 항목은 보이고, 열면 사진이 빠진 목록(빈 목록일 수 있음)이 된다. `picturelib.count`도 DB 기준이다.
  대표 사진(`thumb`)은 확인하지 않는다. 앨범 포스터만 PRD §7.5대로 접근 가능 여부를 확인한다(2026-11-10 명확화,
  의미 변경 없음).
- `/internal/`로 시작하는 경로(예: 슬라이드쇼 재생 목록)는 계약이 아니며 예고 없이 바뀐다.
- 플러그인 루트 `plugin://script.picturelib/`(경로 없음, 쿼리가 있어도 같다)는 계약이 아니며 목록을 돌려주지 않는다. Kodi의 사진 >
  애드온 > PictureLib이 이 주소를 열면 애드온은 디렉토리를 `succeeded=False`로 먼저 끝내고 그다음 설정 화면을 연다(2026-11-11 결정,
  research R19). 소비자는 루트에 의존하지 말고 `/v1/...`을 쓴다. 예외: 라이브러리 DB를 열 수 없으면(§3) 이유를 알림으로 한 번
  알리고 디렉토리를 `succeeded=False`로 끝내며 설정 화면은 열지 않는다(2026-12-08 사용자 결정).
- `/v1/`(진입점 폴더 목록)은 스킨과 다른 애드온이 쓰라고 제공하며, 애드온 자신의 화면은 사용자를 이 목록으로 보내지 않는다.

### 공통 매개변수

| 매개변수 | 대상 | 의미 |
|---|---|---|
| `limit` | 사진 목록 | 1–10000. 생략하면 10000. 유효성 검사를 통과한 항목에 적용한다 |
| `offset` | 사진 목록 | 0 이상. 생략하면 0. 같은 라이브러리 상태에서 페이지가 겹치지 않는다(무작위 정렬 제외) |
| `reload` | 모든 경로 | 무시한다. 스킨이 위젯을 다시 읽게 할 때 붙인다(§5) |
| `media` | `/v1/folders?path=` | `image` 또는 `video`(선택, 2026-12-07). 하위 폴더 항목은 늘 나오고 사진 항목은 그 유형만 나오며, 폴더 항목의 `count`도 그 유형으로 센다. 하위 폴더 항목의 주소에 같은 값이 붙어 내려가는 목록도 같은 유형만 낸다. 생략하거나 모르는 값이면 둘 다 낸다 |

폴더와 사진이 섞인 목록(`/v1/folders?path=`)에서는 `limit`·`offset`을 사진 항목에만 적용하고, 폴더 항목은 첫 페이지
(`offset=0`)에만 모두 보인다. 알 수 없는 매개변수는 무시한다.

## 2. 경로

| 경로 | 매개변수 | 결과 | 정렬 |
|---|---|---|---|
| `/v1/` | — | 아래 다섯 진입점 폴더 | 고정 순서 |
| `/v1/albums` | — | 앨범 노드 폴더 7개(PRD §7.6.1, 장소가 숨겨지면 6개), 이어서 사용자 앨범의 앨범 폴더 전부(2026-12-26) | 노드는 고정 순서: All albums, System albums, User albums, Recently added albums, Random albums, Albums by years, Albums by places. 사용자 앨범은 이름 자연 정렬 |
| `/v1/albums` | `id=system.all-albums` | 시스템 항목 전부, 이어서 사용자 앨범의 앨범 폴더 | 시스템 항목(아래 `system.system-albums`와 같은 순서), 사용자 앨범은 이름 자연 정렬 |
| `/v1/albums` | `id=system.system-albums` | 시스템 항목(앨범 폴더와 노드 폴더) | 시스템 앨범(PRD §7.6 표 순서) 다음 Recently added albums, Random albums, Albums by years, Albums by places |
| `/v1/albums` | `id=system.user-albums` | 사용자 앨범 폴더 | 이름 자연 정렬 |
| `/v1/albums` | `id=system.recently-added-albums` | 사용자 앨범 폴더 | 생성 시각 내림차순, 같으면 이름 자연 정렬. 설정 "최근 추가" 개수까지 |
| `/v1/albums` | `id=system.random-albums` | 사용자 앨범 폴더 | 호출마다 무작위. 설정 "무작위" 개수까지 |
| `/v1/albums` | `id=system.albums-by-years` | 연도 폴더(`/v1/dates`와 같은 목록) | 연도 내림차순 |
| `/v1/albums` | `id=system.albums-by-places` | 도시 폴더(`/v1/places`와 같은 목록). 장소가 숨겨지면 빈 목록 | 표시 이름 자연 정렬(이름이 겹치면 "도시, 국가") |
| `/v1/albums` | `id`(위 노드 ID가 아닌 값) | 그 앨범의 최종 사진 목록. 경로 조건 "are in"인 스마트 앨범은 `/v1/folders?path=`와 같은 구성의 목록(하위 폴더 항목 `picturelib.folder_path` 속성 포함과 바로 안의 사진, `limit`·`offset`은 사진에만 적용; 앨범의 미디어 유형이 Pictures나 Videos면 `media=image`·`media=video`로 `/v1/folders?path=`를 부른 것과 사진의 순서만 다르고 폴더 항목의 주소에도 `media`가 붙는다; 2026-12-07) | 앨범 자체 순서(PRD §7.6–§7.8). "are in"은 폴더 항목이 폴더 탐색 순서로 먼저, 이어서 사진이 앨범 정렬 순서(2026-12-25) |
| `/v1/albums` | `name` | 그 이름의 사용자 앨범(표준·스마트)의 최종 목록. 결과는 그 앨범의 `id=<공개 ID>`와 같다(2026-12-07). `id`가 함께 있으면 `id`가 우선이고 `name`은 무시한다 | 앨범 자체 순서 |
| `/v1/folders` | — | Source 루트 폴더 | 이름 자연 정렬 |
| `/v1/folders` | `path`, 선택 `media` | 하위 폴더, 이어서 그 폴더에 직접 있는 사진(`media`가 있으면 그 유형만) | 각각 자연 정렬 |
| `/v1/lastfolders` | — | 직접 상위 폴더 이름(last)별 폴더. 이름은 비교용 문자열(NFC, 대소문자 무시)이 같으면 하나로 묶는다 | 이름 자연 정렬 |
| `/v1/lastfolders` | `name` | 그 이름의 폴더에 직접 있는 사진 | 경로 자연 정렬 |
| `/v1/dates` | — | 대표 날짜(촬영 시각, 없으면 등록 시각)의 연도 폴더 | 연도 내림차순 |
| `/v1/dates` | `year` | 대표 날짜가 그해인 사진(이미지와 비디오 클립) | 대표 날짜 내림차순, 같으면 경로 자연 정렬 |
| `/v1/places` | — | 도시 폴더. 국가와 도시가 모두 있는 레코드만 | 표시 이름 자연 정렬(이름이 겹치면 "도시, 국가") |
| `/v1/places` | `country`, `city` | 그 (국가, 도시)의 사진(이미지와 비디오 클립) | 대표 날짜 내림차순, 같으면 경로 자연 정렬 |

- Source가 중첩되면(예: `/Photos`와 `/Photos/Trip`) 같은 파일이 Source마다 레코드를 가지지만(PRD §4.1), 이 계약의 모든 목록에는 같은 파일이
  한 번만 나오고 개수도 파일 수다. `/v1/folders`의 루트 목록에는 레코드가 있는 현재 Source가 모두(여기서는 두 Source) 최상위로 나오고, `Photos` 아래에도 `Trip`이 나오며
  `Photos`의 `picturelib.count`에 들어간다. 폴더 탐색은 경로 기준이며 Source로 나누지 않는다(2026-11-12 결정).
- `path`는 [§4](#4-항목)의 폴더 항목이 주는 `picturelib.folder_path` 값이다. 폴더 경로는 자격 증명이 없는 동일성 키이며 형식은
  계약이 아니다. 소비자는 받은 값을 그대로 돌려준다.
- `id`는 앨범이나 앨범 노드의 공개 ID다. 시스템 앨범 ID: `system.all-pictures`, `system.all-videos`, `system.all-media`,
  `system.recently-added`, `system.random`. 앨범 노드 ID(PRD §7.6.1): `system.all-albums`, `system.system-albums`,
  `system.user-albums`, `system.recently-added-albums`, `system.random-albums`, `system.albums-by-years`,
  `system.albums-by-places`. 노드 ID는 폴더 목록을 주고 다른 매개변수(`limit`, `offset`, `year`, `country`, `city`)를 무시한다.
  공개 ID는 바뀌거나 다시 쓰이지 않는다.
- `name`은 사용자 앨범의 이름이다(2026-12-07, 사용자 요청: 시스템 앨범과 앨범 노드는 `id`로, 사용자 앨범은 `name`으로 연다). 앨범 이름 규칙(PRD §7.5)처럼 앞뒤 공백을 떼고 NFC로
  정규화해 대소문자를 무시하고 비교한다. 이름은 그렇게 비교해 고유하므로 많아야 앨범 하나와 맞는다. 시스템 앨범의 표시 이름과 앨범 노드의 이름으로는 찾지 않는다(그것들은 `id`로만
  연다). 앨범의 이름을 바꾸면 그 이름으로 연 경로는 끊기고 공개 ID는 그대로이므로, 이름이 바뀔 수 있는 앨범을 고정 경로로 쓰려면 `id`를 쓴다. 로그에서 `name` 값은 가리지 않는다(실패한 요청은 주소 그대로 남는다; 2026-12-08 사용자 결정). 값은 UTF-8 URL 인코딩이다.
- `year`는 네 자리 연도다.
- 정렬 값이 같으면 경로 자연 정렬로 정한다(spec FR-053).
- 위치 설정이 국가·도시를 숨기면 `/v1/places`는 빈 목록이고, 진입점 목록과 노드 목록(`/v1/albums` 루트, `id=system.system-albums`, `id=system.all-albums`)에서 빠진다(PRD §7.14). `id=system.albums-by-places`도 빈 목록이고 경고는 없다.
- 앨범도 노드도 아닌 `id`, 사용자 앨범과 맞지 않는 `name`, 네 자리가 아닌 `year`(`unknown` 포함), `country`와 `city` 중 하나만 있는 `/v1/places` 요청은 지원하지 않는다(성공한 빈 목록과 경고). `id` 값은 대소문자를 구분한다.
- `list`는 매개변수가 아니다(처음 구현에서는 노드를 `list=`로 열었으나 같은 날 `id=`로 바꿨다). 알 수 없는 매개변수처럼 무시하므로 `/v1/albums?list=all`은 `/v1/albums` 루트와 같다.
- 앨범 노드(PRD §7.6.1)는 앨범이 아니다(DB 행이 없고 다른 앨범의 구성원이 될 수 없다). 그래도 시스템 앨범처럼 공개 ID로 연다. 노드의 목록은 위 표의 `id` 값이다.
- 도시 폴더의 표시 이름은 도시 이름이다. 같은 이름(NFC, 대소문자 무시)의 도시가 서로 다른 국가에 둘 이상 있으면 그 폴더들만 "도시, 국가"로 쓴다.

## 3. 오류와 빈 결과

| 상황 | 응답 |
|---|---|
| 없는 공개 ID, 없는 앨범 이름, 없는 폴더 경로, 범위 밖 `year`, 잘못된 `limit`·`offset`(노드 ID에서는 무시) | 성공한 빈 목록. Kodi 로그에 경고 |
| `/v1/` 아래의 알 수 없는 경로 | 실패(`succeeded=False`) |
| `/v3/` 등 지원하지 않는 버전 | 실패(`succeeded=False`) |
| DB를 열 수 없음(다운그레이드, 손상) | 실패(`succeeded=False`)와 알림 1회 |

## 4. 항목

### 폴더 항목(앨범 노드, 앨범, 폴더, last 폴더, 연도, 도시)

| 필드 | 값 |
|---|---|
| 라벨 | 표시 이름. 시스템 앨범과 앨범 노드는 현지화된 이름, 같은 이름의 다른 국가 도시는 "도시, 국가" |
| 경로 | 해당 `plugin://script.picturelib/v1/...` 경로 |
| 폴더 여부 | 예 |
| 아트 `thumb`, `poster`, `fanart` | 셋 다 같은 경로. 앨범은 포스터(PRD §7.5), 그 밖에는 대표 사진의 경로. 없으면 생략(`fanart`는 2026-12-14 추가). `folder`의 대표 사진은 하위 폴더를 포함해 경로 자연 정렬로 첫 이미지(비디오 제외) |
| 속성 `picturelib.kind` | `node`(앨범 노드), `album`, `folder`, `lastfolder`, `year`, `city` |
| 속성 `picturelib.count` | 등록 사진 수(DB 기준, 유효성 검사 전, 같은 파일은 한 번). `folder`는 하위 폴더 포함, `lastfolder`는 그 이름의 폴더에 직접 있는 사진. 앨범 노드는 그 안의 항목 수(앨범, 연도, 도시 수) |
| 속성 `picturelib.public_id` | 앨범과 앨범 노드. 공개 ID(`/v1/albums?id=`에 넘기는 값) |
| 속성 `picturelib.album_type` | 앨범만. `system`, `standard`, `smart` |
| 속성 `picturelib.folder_path` | 폴더만. `/v1/folders?path=`에 넘길 값 |

### 사진 항목

| 필드 | 값 |
|---|---|
| 라벨 | 파일명 |
| 경로 | 실행 시 접근 경로에서 **자격 증명을 뺀** 경로(PRD §7.2, §9.4). 비밀번호 저장소에 자격 증명이 없는 Source의 항목은 열리지 않을 수 있다 |
| 폴더 여부 | 아니요 |
| 아트 `thumb`, `poster`, `fanart` | 이미지는 셋 다 항목 경로(Kodi가 썸네일을 만든다). 비디오는 아트 없음(`poster`, `fanart`는 2026-12-14 추가) |
| 사진 정보(`InfoTagPicture`) | 이미지만. 해상도(`width,height`), 촬영 시각(있으면). 비디오에는 넣지 않는다(이 태그가 있으면 Kodi가 비디오로 보지 않는다, 2026-12-25) |
| 날짜(`ListItem` 날짜) | 대표 날짜(PRD §7.2). Kodi의 "날짜" 정렬과 위젯의 `sortby="date"`가 쓴다. 폴더 항목에는 없다(2026-12-25) |
| 크기 | 파일 크기(바이트, `ListItem` 크기). 저장된 값이 있을 때만. Kodi 사진 정보창의 "파일 크기"(2026-12-05, T252) |
| 속성 `picturelib.media_type` | `image` 또는 `video` |
| 속성 `picturelib.added_at` | 등록 시각 `YYYY-MM-DD HH:MM:SS` |
| 속성 `picturelib.date` | 대표 날짜(PRD §7.2)의 날짜 `YYYY-MM-DD`: 유효한 촬영 시각, 없으면 유효한 파일 수정 시각과 등록 시각 중 이른 쪽. 항상 있음(2026-12-14 추가) |
| 속성 `picturelib.year` | 대표 날짜의 연도 `YYYY`. 항상 있음. `/v1/dates?year=`의 값과 같다(2026-12-14 추가) |
| 속성 `picturelib.taken_at` | 촬영 시각. 없으면 생략 |
| 속성 `picturelib.last_folder` | 직접 상위 폴더 이름 |
| 속성 `picturelib.folder1`–`picturelib.folder5` | 나열된 레코드의 Source 루트부터 센 1–5번째 폴더 이름(1번째는 Source 루트 폴더). 다섯 속성은 항상 있고, 그 단계가 없으면 빈 문자열이다. 6번째부터는 내보내지 않는다. Source가 중첩되면 같은 파일은 레코드 하나만 나열되므로(§2), 값은 그 레코드가 어느 Source의 것인지에 따라 달라진다(2026-12-16 추가) |
| 속성 `picturelib.country`, `picturelib.city` | 값이 있고 위치 설정(국가/도시 변환 포함)이 켜져 있을 때만 |
| 속성 `picturelib.latitude`, `picturelib.longitude` | 값이 있고 위치 설정이 켜져 있을 때만. 소수 6자리 문자열 |

## 5. 갱신 신호

라이브러리나 앨범을 바꾸는 쓰기 작업이 성공하면 홈 창 속성 `PictureLib.LibraryVersion`의 값이 바뀐다. 스킨은 위젯 경로에
`reload=$INFO[Window(Home).Property(PictureLib.LibraryVersion)]`을 붙인다.

```text
plugin://script.picturelib/v1/albums?id=system.recently-added&limit=20&reload=$INFO[Window(Home).Property(PictureLib.LibraryVersion)]
```

값의 형식은 계약이 아니며, 바뀌었는지만 의미가 있다.

## 6. 호환성 정책

- 공개 ID와 이 문서의 경로·매개변수·속성은 스키마 버전과 관계없이 유지한다.
- 같은 메이저 버전 안에서는 추가만 한다(새 경로, 새 매개변수, 새 속성). 소비자는 모르는 속성을 무시해야 한다.
- 제거나 의미 변경은 `/v2/`로 하며, `/v1/`은 최소 한 번의 릴리스 동안 함께 제공한다(헌법 원칙 II).
- **공개 전 개정(2026-11-26, 사용자 요청)**: 0.1.0을 공개하기 전이라 소비자가 없으므로 `/v1/albums` 루트의 응답(앨범 폴더 → 앨범 노드 폴더), `/v1/dates`(촬영 연도와 "날짜 없음" → 대표 날짜 연도), `/v1/places`(국가 → 도시 → 사진 → 도시 → 사진)를 `/v2/` 없이 바꿨다. 앨범 폴더 목록은 `/v1/albums?id=system.all-albums`로 옮겼다(같은 날 `list=`에서 공개 ID로 바꿨고 `picturelib.node` 속성은 없앴다). 공개 뒤에는 이 절의 정책을 따른다.
- **공개 전 개정(2026-12-04, 사용자 결정)**: 제한된 Source(§1)의 내용을 목록과 개수에서 뺀다(tasks T246).
- **공개 전 개정(2026-12-05, 사용자 결정)**: 제한된 Source 안의 열린 Source는 보이고(T248), 제한이 설정돼 있으면 목록을
  저장하지 않게 한다(T249).
- **공개 전 개정(2026-12-05, 사용자 요청)**: 제한된 Source의 경로를 Kodi처럼 ASCII 대소문자 구분 없이 맞춘다(T251).
- **공개 전 개정(2026-12-05, 사용자 요청)**: 사진 항목에 파일 크기를 더한다(T252, 추가만).
- **추가(2026-12-07, 사용자 요청)**: `/v1/albums`에 선택 매개변수 `name`(사용자 앨범을 이름으로 연다, T265)과 `/v1/folders?path=`에 선택 매개변수 `media`(T261)를 더한다. 추가만이므로 `/v1/`을 유지하고 문서 버전을 1.1.0으로 올린다(2026-12-08 사용자 결정).
- **추가(2026-12-14, 사용자 요청)**: 사진 항목에 속성 `picturelib.date`(대표 날짜 `YYYY-MM-DD`)와 `picturelib.year`(그 연도)를, 이미지 항목에 아트 `poster`·`fanart`를, 폴더 항목에 아트 `fanart`를 더한다(모두 `thumb`와 같은 경로). 추가만이므로 `/v1/`을 유지하고 문서 버전을 1.2.0으로 올린다. `picturelib.added_at`도 지우려 했으나 이 절의 정책대로 `/v1/`에 남긴다(제거는 `/v2/`에서, 2026-12-14 사용자 결정). 같은 날 대표 날짜(PRD §7.2)가 촬영 시각이 없을 때 등록 시각 대신 유효한 파일 수정 시각과 등록 시각 중 이른 쪽을 쓰게 되어 `/v1/dates`의 연도와 대표 날짜 순서도 그에 따른다. 경로와 속성은 그대로이고 날짜의 정확도만 바뀌므로 `/v2/` 없이 1.x 안의 변경으로 본다(2026-12-14 사용자 결정, tasks T269).
- **추가(2026-12-16, 사용자 요청)**: 사진 항목에 속성 `picturelib.folder1`–`picturelib.folder5`(Source 루트부터 센 폴더 단계)를 더한다. 추가만이므로 `/v1/`을 유지하고 문서 버전을 1.3.0으로 올린다.
- **수정(2026-12-25, 버그 수정)**: 비디오 항목에서 사진 정보(`InfoTagPicture`)를 뺀다(tasks T274). 이 태그가 있으면 Kodi(21.3 `CFileItem::IsVideo`)가 비디오 클립을 그림으로 판정해, 기본 아이콘이 `DefaultPicture.png`가 되고 Pictures 창에서 재생하지 않고 슬라이드로 연다. 비디오의 촬영 시각은 `picturelib.taken_at` 속성에 그대로 있다. 경로와 속성이 그대로인 버그 수정이라 `/v1/`을 유지하고 문서 버전을 1.3.1로 올린다.
- **`/v2/`(2026-12-26, 사용자 요청)**: 폴더 항목 아트의 의미가 "대표 사진의 경로"에서 "Kodi 폴더 썸네일 순서로 고른 그림"으로 바뀌므로 `/v2/`를 만들고 `picturelib.added_at`을 `/v2/`에서 뺀다(§8, tasks T275–T278). `/v1/`은 바꾸지 않는다. 문서 버전 2.0.0.
- **추가(2026-12-26, 사용자 요청)**: `/v1/albums`와 `/v2/albums` 루트가 앨범 노드 뒤에 사용자 앨범 폴더를 모두
  이어서 보인다(tasks T280). 경로·매개변수·속성은 그대로이고 항목이 늘 뿐이므로 `/v1/`에도 적용한다(사용자
  결정). 루트에 노드만 있다고 가정한 소비자는 사용자 앨범 항목을 더 받는다. 문서 버전은 2.0.0 그대로다(공개 전).

## 7. 계약 테스트

`tests/contract/test_external_lookup_v1.py`가 다음을 검증한다.

- 각 경로·매개변수 조합의 항목 종류, 정렬, `limit`·`offset`.
- 앨범 노드 7개와 노드 공개 ID 일곱 개의 항목·정렬·개수(`system.recently-added-albums`·`system.random-albums`는 사용자 앨범만, 설정 개수까지), `picturelib.kind`와 `picturelib.public_id`. 노드 ID에서 `limit`·`year` 등이 무시되고 `list=`가 무시됨.
- 연도는 대표 날짜 기준("날짜 없음" 폴더 없음), 도시는 평평한 도시 폴더(국가·"도시 없음" 없음, 같은 이름의 다른 국가 도시는 "도시, 국가").
- §3 표의 오류 응답.
- 사진 항목 경로와 모든 속성에 자격 증명(`//...@`)이 없음.
- 위치 설정이 꺼졌을 때 위치 속성과 `/v1/places`가 숨겨짐.

## 8. v2 (2.0.0, 2026-12-26)

- 기본 주소는 `plugin://script.picturelib/v2/`다. 경로, 매개변수, 오류와 빈 결과, 항목, 갱신 신호, 정렬 방법은 §1–§5의
  `/v1/`과 같고 **아래 두 가지만 다르다**. `/v2/` 목록의 항목 주소는 모두 `/v2/`이고, `/v1/` 목록의 항목 주소는 `/v1/`이다.
- 애드온 자신의 화면이 여는 목록도 `/v2/`다. `/v1/`은 그대로 제공한다(§6).

### 8.1 사진 항목

`picturelib.added_at` 속성이 없다. 나머지는 §4와 같다(비디오에는 아트가 없다).

### 8.2 폴더 항목(`picturelib.kind=folder`)의 아트

`/v2/folders`의 Source 루트와 하위 폴더, 경로 조건 "are in" 앨범 목록의 폴더 항목에 적용한다. `album`, `node`,
`lastfolder`, `year`, `city`는 §4와 같다.

`thumb`과 `poster`는 같은 값이며 다음 순서에서 처음 맞는 것이다.

| 순서 | 조건 | 값 |
|---|---|---|
| 1 | 마지막 스캔이 그 폴더에서 `folder.jpg`를 보았다(이름의 대소문자 무시, 제외 패턴과 무관) | 그 파일의 접근 경로 |
| 2 | 직접 사진이 4장 이상이고 Kodi 21 이상 | Kodi의 4장 모음(`image://picturefolder@…`) |
| 3 | 직접 사진이 1–3장 | 자연 정렬로 첫 직접 사진의 접근 경로 |
| 4 | 대표 사진이 있다(§4: 하위 폴더 포함, 비디오 제외) | 대표 사진의 접근 경로 |
| 5 | 그 밖 | `thumb`, `poster` 생략 |

- `fanart`는 대표 사진의 접근 경로이며 없으면 생략한다.
- Kodi 설정 "Automatically generate thumbnails"(`pictures.generatethumbs`)가 꺼져 있으면 1–3을 건너뛴다.
- "직접 사진"은 그 폴더에 바로 있는 등록된 이미지다(비디오 제외, 같은 파일은 한 번, 유효성 검사 전). `media` 매개변수와
  무관하다.
- 모든 경로에서 자격 증명을 뺀다. 모음 값의 형식은 Kodi의 것이며 계약이 아니다. 소비자는 아트 값을 그대로 그림으로 쓴다.
- 모음은 Kodi가 폴더를 직접 읽어 무작위 4장으로 만든다. 그래서 라이브러리에서 제외한 그림도 들어갈 수 있다. 스캔이 그
  폴더의 그림 파일이 바뀐 것을 알면 캐시를 지워 다시 만들게 한다.

### 8.3 계약 테스트

`tests/contract/test_external_lookup_v2.py`가 §8의 차이를 확인한다. `/v1/` 테스트는 그대로 둔다.
