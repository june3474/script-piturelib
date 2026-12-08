# PictureLib 릴리스 차단 PoC 결과

PRD §11.2의 릴리스 차단 항목 가운데 실기기가 필요한 두 가지(슬라이드쇼, 자격 증명 Source 접근)를 확인한 기록이다. 성능 PoC는 저장소와 스캔 프로토타입이 필요해 아직 하지 않았다.

| 항목 | 내용 |
|---|---|
| 실행일 | 2026-11-09 |
| 환경 | Kodi 21.3(Omega), Linux 데스크톱 |
| 코드 근거 | Kodi 20.5-Nexus·21.3-Omega C++ 소스. 아래에 인용한 부분은 두 버전이 같다 |
| PoC 애드온 | `poc/script.picturelib.poc` (설치와 실행: [poc/README.md](../poc/README.md)) |
| 원본 보고서 | `~/.kodi/userdata/addon_data/script.picturelib.poc/results-*.md` |

## 결론

| 항목 | 판정 | PRD 반영 |
|---|---|---|
| 슬라이드쇼 순서·비디오 | **통과** | §7.12 재생 방식 확정 |
| 자격 증명 Source 접근 | **통과** | §7.2, §9.4, 수용 기준 10. 외부 목록 항목은 비밀번호 저장소를 쓰는 Source에서만 열린다(사용자 결정) |

1. **슬라이드쇼**: 최종 목록을 플러그인 디렉토리로 내보내고, 항목 라벨에 `0001 ` 형식의 번호를 붙여 셔플 없이(`notrandom` 또는 `shuffled: false`) 연다. Kodi 셔플 설정과 관계없이 순서가 지켜지고, PNG와 비디오도 함께 재생된다.
   - **이후 결정(2026-11-09)**: 제품은 `notrandom`을 붙이지 않고 Kodi 셔플 설정을 따른다(PRD §7.12). 번호 라벨은 그대로 필요하다. 셔플이 꺼진 상태에서 옵션 없이 연 순서는 소스(`RunSlideShow`의 셔플 조건)로 판단했고 구현 후 Tier 2에서 확인한다.
2. **비디오 제외**는 PictureLib이 목록을 만들 때 적용한다. Kodi의 `pictures.showvideos`는 플러그인 목록을 거르지 않는다.
3. **JSON-RPC 사진 재생 목록은 쓰지 않는다.** JPEG가 아닌 이미지와 비디오가 조용히 빠진다.
4. **스캔·검사·슬라이드쇼는 `sources.xml`의 루트(자격 증명 포함)에 상대 경로를 붙여 접근한다.** JSON-RPC는 SMB 경로의 자격 증명을 지워서 돌려주므로 Source 루트를 얻는 데 쓰지 않는다. DB에는 자격 증명 없는 식별 키와 상대 경로만 둔다. 이 방식은 두 종류의 SMB Source를 모두 지원한다.
5. **외부 목록의 항목 경로에서는 자격 증명을 뺀다(사용자 결정, 2026-11-09).**
   - 자격 증명 없는 경로는 Kodi 비밀번호 저장소에 그 공유나 같은 서버의 항목이 있을 때만 열린다.
   - 따라서 외부 목록 항목은 비밀번호 저장소를 쓰는 Source에서만 열린다. 이를 PRD §7.2의 제한사항으로 명시했다.
   - 슬라이드쇼 재생 목록은 Kodi에 넘기는 내부 목록이므로 자격 증명이 들어갈 수 있다.

## 슬라이드쇼

테스트 대상은 두 폴더다.

- 로컬 `kodi-test/picutures`: JPEG 7장, PNG 1장, MP4 4개, 하위 폴더 포함.
- SMB `smb` Source: JPEG 2장, PNG 2장, 비디오 없음.

각 테스트는 `slideshow.shuffle`을 켠 상태에서 시작했다(S3 제외). 실제 재생 순서는 JSON-RPC `Playlist.GetItems(playlistid=2)`로 읽었다.

| ID | 확인 내용 | 로컬 | SMB |
|---|---|---|---|
| S1 | 내장 `SlideShow(폴더,recursive,notrandom)`는 셔플 설정을 무시하는가 | 확인. 두 번 실행해 같은 순서, 비디오 4개 포함. 순서는 Kodi 방식이며 경로순이 아니다 | 확인. 4/4 |
| S2 | 번호 라벨 플러그인 목록 + 셔플 없이 열기는 우리 순서를 지키는가 | **확인. 12/12 정확히 일치(PNG·비디오 포함)** | **확인. 4/4 정확히 일치** |
| S3 | 파일명 라벨이면 Kodi가 라벨순으로 다시 정렬하는가 | 확인. 우리 순서가 사라짐 | 확인 |
| S4 | `pictures.showvideos`를 끄면 플러그인 목록의 비디오가 걸러지는가 | **걸러지지 않음**(4/4 재생) | 비디오 없어 건너뜀 |
| S5 | `Playlist.Add(playlistid=2)`가 JPEG 외 항목을 버리는가 | 확인. 12개 중 JPEG 7개만 남음 | 확인. 4개 중 JPEG 2개만 남음 |
| S6 | 슬라이드쇼 안에서 비디오가 재생되고 끝나면 다음 슬라이드로 넘어가는가 | 확인. `Slideshow.IsVideo`가 참, 재생 종료 후 다음 슬라이드 | 비디오 없어 건너뜀 |

**코드 근거**

- `CGUIWindowSlideShow::RunSlideShow`는 기본으로 `SortByLabel`로 정렬하고, `notrandom`이면 `Shuffle()`을 건너뛴다. `SlideShow()` 내장 명령과 `Player.Open`의 경로 열기는 모두 이 함수를 거친다.
- `CGUIWindowSlideShow::AddItems`는 디렉토리를 받은 뒤 라벨순으로 정렬한다. 그래서 번호 라벨이 필요하다.
- `CPlaylistOperations::Add`는 사진 재생 목록에 항목을 넣을 때 `CPictureInfoTag::Load`(`process_jpeg`)를 부르고, 실패한 항목은 알리지 않고 버린다.
- `CGUIWindowSlideShow::PlayVideo`가 비디오 슬라이드를 재생하고, `GUI_MSG_PLAYBACK_ENDED`를 받으면 다음 슬라이드로 넘어간다.

## 자격 증명 Source 접근

마지막 실행(10:43)의 사진 Source 구성이다.

| Source | 경로 형태 | passwords.xml |
|---|---|---|
| `share-1` | `smb://192.0.2.10/share-1/` (자격 증명 없음) | 항목 있음 |
| `smb` | `smb://<CRED>@192.0.2.10/smb/` (경로에 자격 증명) | 항목 없음 |
| `pic-2` | `smb://<CRED>@192.0.2.10/공유-2/` (경로에 자격 증명) | 항목 있음(서버에서 공유를 켠 뒤 추가됨) |

| ID | 확인 내용 | 결과 |
|---|---|---|
| C1a | `Files.GetSources`는 SMB 경로의 자격 증명을 지우는가 | **확인**. 자격 증명을 넣은 SMB Source 2개 모두 지워져서 반환 |
| C1b | SMB 외 프로토콜의 자격 증명은 남기는가 | 해당 Source가 없어 건너뜀(소스상 SMB만 지운다) |
| C1c | 잠긴 Source는 `Files.GetSources`에서 빠지는가 | 잠긴 Source가 없어 건너뜀 |
| C1d | multipath Source는 어떻게 반환되는가 | 해당 Source가 없어 건너뜀 |
| C2 | 자격 증명 없는 Source 루트로 목록을 읽을 수 있는가 | 세 Source 모두 성공. 아래 해석 참고 |
| C3 | 자격 증명을 넣은 루트의 하위 항목 경로에 자격 증명이 남는가 | JSON-RPC 결과에는 남지 않음. 아래 해석 참고 |
| C4 | 자격 증명을 뺀 파일 경로와, `sources.xml` 루트에 다시 붙인 경로로 파일을 읽을 수 있는가 | 둘 다 성공(한글 공유 `공유-2` 안의 파일 포함). 아래 해석 참고 |

**해석**

- **C2, C4가 자격 증명 없이 성공한 것은 같은 서버의 비밀번호 저장소 항목 때문이다.**
  - `CPasswordManager::Load`는 passwords.xml의 각 항목을 공유 단위(`smb://호스트/공유`)와 서버 단위(`smb://호스트/`)로 함께 등록한다.
  - `CPasswordManager::AuthenticateURL`은 공유 단위로 먼저 찾고, 없으면 서버 단위로 찾는다.
  - 그래서 `share-1`의 항목이 같은 서버의 `smb` 공유에도 쓰였다. kodi.log에도 자격 증명 없이 요청한 경로가 자격 증명이 붙은 경로로 열린 기록이 있다.
  - 같은 서버의 항목이 passwords.xml에 없으면 자격 증명 없는 경로는 실패한다. 이 경우는 실측하지 않았고 소스로 판단했다. 같은 서버를 IP 대신 호스트 이름으로 등록하면 실측할 수 있다.
- **C3의 결과는 JSON-RPC가 지운 것이다.** `CFileOperations::GetDirectory`도 SMB 항목의 자격 증명을 지우고 돌려준다. Kodi 내부의 `CDirectory::GetDirectory`는 경로에 명시된 자격 증명을 하위 항목 경로에 그대로 둔다("hide credentials" 분기: 비밀번호 저장소가 자격 증명을 바꾼 경우에만 숨긴다).
- **루트 결합 방식은 비밀번호 저장소와 관계없이 동작한다.** 스캔·검사·슬라이드쇼에 이 방식을 쓰고, 외부 목록에만 자격 증명을 뺀다(결론 4, 5).
  - 슬라이드쇼 SMB 실행에서 `xbmcvfs.listdir`로 `smb` Source 루트(자격 증명 포함)를 읽어 경로를 만들었고, 그 경로로 정상 재생됐다.
  - C4에서도 루트에 다시 붙인 경로로 파일을 읽었다.
- 처음에 `pic-2`가 열리지 않은 것은 서버에서 공유 설정이 꺼져 있었기 때문이다. 공유를 켠 뒤에는 한글 공유 이름도 정상이었다.

**사용자 메모**

- Kodi 21의 "네트워크 위치 추가"에 사용자 이름과 비밀번호를 입력하면, Source 경로에는 자격 증명이 들어가지 않고 비밀번호 저장소에 저장된다.
- 이 기기에서는 Kodi의 SMB 탐색 목록에 공유가 보이지 않았다. 경로를 직접 입력하면 등록된다.

## 남은 확인 사항

| 항목 | 상태 |
|---|---|
| SMB 비디오의 슬라이드쇼 재생 | SMB 테스트 폴더에 비디오가 없어 확인하지 못함. 비릴리스 차단 |
| 중복 제거 후 순서, 사용자 취소 | PictureLib 구현 테스트에서 확인 |
| 셔플 꺼짐 + 옵션 없이 연 슬라이드쇼의 순서 | 2026-11-26 Tier 2 통과(quickstart Q13a): 폴더 1, 2, 10, 3, 앨범은 구성원 순서, 셔플 켬은 섞임, 중단 뒤 재시작 정상, 비디오 제외 정상. Kodi 자체 "Recursive slideshow" 항목은 숨길 수 없어 PictureLib 항목 이름에 "(PictureLib)"를 붙임(research R11 addendum) |
| 잠긴 Source, multipath Source(C1c, C1d) | 해당 Source가 없어 확인하지 못함(PRD §11.2 잠금 Source, 경로 표기 항목) |
| 서버 항목이 passwords.xml에 없을 때의 실패 | 소스로 판단. 필요하면 호스트 이름 Source로 실측 |
| Kodi 20, 다른 운영체제 | 실행하지 않음. 관련 C++ 코드는 20.5와 21.3이 같다 |
| `Files.GetSources` 개수 | `sources.xml`보다 항상 1개 많음(4→5). 소스상 `sources.xml`의 Source만 돌려주므로 원인 미상. PictureLib은 `sources.xml`을 직접 읽으므로 영향 없음 |
