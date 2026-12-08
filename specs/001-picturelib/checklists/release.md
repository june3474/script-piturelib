# Release Checklist: PictureLib 0.1.0 수용 기준 대조 (tasks T147)

**Created**: 2026-12-03 | **기준**: [PRD §10](../../../docs/prd.md) 수용 기준 1–30 | **검증 환경**: 개발 PC의 Kodi 21.3(PRD §9.1)

- T147은 1–28을 말한다. 29, 30(앨범 노드, Phase 8a)은 그 뒤에 PRD에 더해져 함께 대조했다.
- **시험**: 그 조항을 확인하는 대표 자동 시험이다(`tests/` 아래, `파일::함수`). 관련 시험을 모두 적지는 않는다.
  2026-12-03의 전체 게이트는 통과했다(6777 passed).
- **실기**: [quickstart](../quickstart.md)의 Tier 2 시나리오와, 통과를 적은 작업 또는 날짜다. 이 대조에서 다시 실행하지 않았다.
- **판정**: `충족`, 또는 `실기 확인 남음`(아래 "남은 항목"의 번호).

## 라이브러리

| AC | 요지 | 판정 | 시험 | 실기 |
|---|---|---|---|---|
| 1 | Source·하위 폴더 재귀 스캔 | 충족 | `test_scan::test_scan_walks_subfolders_recursively` | Q1(2026-11-23) |
| 2 | 반복 스캔에 중복 없음, 경로 표현 차이, `/Photos2`, 중첩 Source | 충족 | `test_scan::test_nfd_names_trailing_slash_and_upper_case_scheme_give_one_record`, `test_scan::test_photos_does_not_contain_photos2`, `test_scan::test_scanning_the_outer_source_registers_a_nested_file_under_both_sources`, `test_scan::test_rescanning_nested_sources_adds_nothing_and_keeps_every_record`, `test_slideshow::test_file_registered_in_two_nested_sources_plays_once` | Q2(2026-11-24) |
| 3 | 비디오 제외·glob·제외 경로가 스캔과 자동 업데이트에 적용 | 충족 | `test_scan::test_exclude_videos_skips_new_videos_and_keeps_registered_ones`, `test_scan::test_glob_patterns_exclude_by_name_and_by_relative_path`, `test_scan::test_exclusion_paths_exclude_a_file_and_everything_below_a_folder`, `test_autoupdate::test_every_source_is_scanned_with_the_exclusion_rules` | Q1, quickstart §4 "스캔 제외 glob"(T098, 2026-11-24) |
| 4 | 1st–5th·last 폴더 이름 | 충족 | `test_paths::test_folder_levels`, `test_scan::test_folder_levels_and_last_folder_are_stored` | – |
| 5 | 제거·정리·앨범 삭제가 원본을 지우지 않음 | 충족 | `test_originals_untouched::test_remove_with_never_add_deletes_the_records_and_changes_no_file`, `test_originals_untouched::test_clean_deletes_the_record_of_a_deleted_file_and_changes_no_file`, `test_originals_untouched::test_album_save_edit_and_delete_change_no_file` | Q3(2026-11-24) |
| 6 | 정리는 확인 뒤에만 삭제, 결과 알림 | 충족 | `test_clean::test_declined_clean_changes_nothing`, `test_clean::test_accepted_clean_notifies_the_deleted_record_count`, `test_clean::test_confirmation_never_closes_by_itself` | Q17(T131, 2026-11-28) |
| 7 | 접근 불가·빈 루트 보호, 지워진 Source의 레코드 삭제, 중첩 Source | 충족 | `test_clean::test_records_of_an_unreachable_source_are_not_judged`, `test_autoupdate::test_empty_root_records_stay_while_other_invalid_records_go`, `test_autoupdate::test_removed_inner_source_loses_its_records_and_the_outer_records_stay` | Q18, Q19, Q19a(T131, 2026-11-28) |
| 8 | 유효하지 않은 항목은 빠지고, 돌아오면 다시 나타남 | 충족 | `test_validity::test_file_missing_from_a_reachable_folder_is_left_out`, `test_validity::test_file_back_at_its_path_is_included_again`, `test_internal_slideshow::test_picture_of_a_source_gone_from_sources_xml_is_skipped` | Q8(2026-11-24, 로컬로 흉내) |
| 9 | 위치 설정 네 전환 | 충족 | `test_location_toggle::test_read_paths_hide_at_once_what_the_table_hides`, `test_location_toggle::test_next_scan_clears_or_fills_the_columns_as_the_table_says`, `test_location_toggle::test_read_paths_after_the_next_scan_show_what_the_table_says` | Q16a(T123, 2026-12-02) |
| 10 | 자격 증명이 남지 않음, 두 방식의 SMB Source 스캔·재생, 비밀번호 저장소 Source의 외부 항목 열기 | 충족 | `test_no_credentials`(T141), `test_validity::test_password_store_source_is_checked`, `test_validity::test_inline_credential_source_is_listed_with_its_credentials`, `test_internal_slideshow::test_inline_credential_source_keeps_its_credentials_in_the_item_paths`, `test_external_lookup_v1::test_no_item_path_or_property_carries_credentials` | Q4(2026-11-24): 두 방식 스캔과 저장 안 됨 확인. 재생과 외부 항목은 R-1(2026-12-04) |
| 11 | 동시 쓰기의 일관성, 대기·취소 | 충족 | `test_concurrency::test_album_save_waiting_for_a_scan_runs_after_it_with_the_members_in_order`, `test_concurrency::test_album_save_cancelled_while_a_scan_runs_saves_nothing_and_the_scan_completes`, `test_write_lock_at_start`(T242) | Q20(T131, 2026-11-28). T242의 경합 시점은 실기에서 만들 수 없다 |
| 12 | 다운그레이드 DB 거부, 마이그레이션·가져오기 실패 때 백업으로 복원 | 충족 | `test_db::test_newer_database_is_refused_and_left_byte_identical`, `test_migrations::test_failing_migration_rolls_back`, `test_migrations::test_backup_holds_the_data`, `test_import::test_failure_halfway_rolls_the_whole_merge_back_and_keeps_the_backup` | Q24(2026-12-03): 다운그레이드. 백업 복원 절차는 R-2(2026-12-03) |

## 앨범

| AC | 요지 | 판정 | 시험 | 실기 |
|---|---|---|---|---|
| 13 | 시스템 앨범: 현재 상태, 고정 공개 ID, 변경·삭제·구성원 불가 | 충족 | `test_system_albums::test_album_reflects_records_added_and_deleted_since_the_last_call`, `test_standard_albums::test_saving_over_a_system_or_unknown_album_is_refused`, `test_standard_albums::test_system_and_unknown_ids_are_never_deleted`, `test_standard_albums::test_system_album_member_is_refused_and_nothing_is_written` | Q5(2026-11-24), Q9c(T098) |
| 14 | 표준 앨범 생성·수정, 구성원 순서 유지(저장·편집·내보내기·가져오기) | 충족 | `test_standard_albums::test_members_keep_the_order_they_were_added_in`, `test_standard_albums::test_edits_keep_the_order_and_never_renumber_positions`, `test_import::test_new_albums_keep_their_times_and_members_in_order_with_forward_references`, `test_export_format_v1::test_roundtrip_through_an_empty_library_gives_the_same_file` | Q9(T098, 2026-11-23), Q22(2026-12-03) |
| 15 | 스마트 앨범의 모든 조건·결합·정렬·개수 제한, 생성·수정 | 충족 | `test_smart_storage::test_save_and_load_round_trip_all_categories_and_storage_forms`, `test_smart_storage::test_folder_fields_and_string_operators_use_derived_levels`, `test_smart_albums_write::test_edit_keeps_the_public_id_and_replaces_name_and_definition`, `test_smart_albums::test_lookup_lists_a_smart_album_cut_at_its_limit_in_its_order` | Q15a–Q15i(T123, 2026-12-02) |
| 16 | 표준 예제의 평가(괄호, 빈 범주, 불일치, 값 없음, 날짜 경계) | 충족 | `test_smart_album_query_v1::test_standard_example_without_brackets_is_left_associative`, `test_smart_album_query_v1::test_standard_example_single_group_obeys_parentheses`, `test_smart_album_query_v1::test_standard_example_nested_group_obeys_inner_parentheses`, `test_smart_expr::test_build_expr_skips_an_empty_category_between_terms`, `test_smart_expr::test_validate_reports_unbalanced_parentheses_at_the_responsible_category`, `test_smart_storage::test_place_string_operators_normalize_and_obey_no_value_rules`, `test_smart_storage::test_date_fields_use_date_parts_inclusive_bounds_and_today_window` | Q15b, Q15h(T123) |
| 17 | 순환 차단, 중복 제거 | 충족 | `test_standard_albums::test_cycle_through_a_smart_album_condition_is_refused`, `test_smart_albums_write::test_cycle_refusal_names_the_albums_on_it`, `test_standard_albums::test_same_file_through_a_picture_and_a_folder_member_is_listed_once`, `test_system_albums::test_representative_is_the_smallest_id_among_current_sources` | Q10(T098), Q15c(T123) |
| 18 | `New`는 사용자 앨범, 이름 검증, 빈 앨범 저장 안 됨 | 충족 | `test_standard_albums::test_new_album_is_a_standard_album_with_a_new_uuid_public_id`, `test_standard_albums::test_invalid_name_is_refused_and_nothing_is_written`, `test_standard_albums::test_name_equal_after_case_folding_is_a_duplicate`, `test_smart_albums_write::test_definition_without_conditions_is_refused_and_nothing_is_written` | Q11(2026-11-23, 영어 40자. CJK 폭은 시험만) |

## 조회와 슬라이드쇼

| AC | 요지 | 판정 | 시험 | 실기 |
|---|---|---|---|---|
| 19 | `picture_view`·`folder_view`·`album_view` 읽기 모델 | 충족 | `test_read_models::test_picture_row_has_the_picture_view_columns`, `test_read_models::test_folder_view_of_a_subfolder`, `test_read_models::test_user_album_view_uses_the_registered_count_and_poster` | – |
| 20 | 공개 ID로 앨범 결과를 Kodi 목록으로 조회 | 충족 | `test_external_lookup_v1::test_all_albums_node_holds_the_system_items_then_the_user_albums_by_name`, `test_smart_albums::test_lookup_lists_a_smart_album_cut_at_its_limit_in_its_order` | Q5, Q6(2026-11-24), Q15e(T123) |
| 21 | 중복 없는 재귀 슬라이드쇼, 셔플 끔·켬 | 충족 | `test_slideshow::test_folder_plays_its_pictures_in_natural_path_order`, `test_slideshow::test_standard_album_plays_its_members_in_order_with_each_file_once`, `test_slideshow::test_builtin_opens_the_internal_list_with_no_shuffle_option` | Q13a(T111, 2026-11-26) |
| 22 | 비디오 제외와 제외 건수 | 충족 | `test_slideshow::test_videos_are_left_out_and_counted_when_the_setting_is_on`, `test_slideshow::test_video_notice_shows_before_the_slideshow_starts` | Q14(T111, 2026-11-26) |

## 가져오기와 내보내기

| AC | 요지 | 판정 | 시험 | 실기 |
|---|---|---|---|---|
| 23 | 새 DB로 가져와 사용자 앨범 복원 | 충족 | `test_transfer_ui::test_exported_library_with_korean_names_is_restored_by_importing_it_into_an_empty_one`, `test_export_format_v1::test_roundtrip_through_an_empty_library_gives_the_same_file` | Q22(2026-12-03) |
| 24 | 유효·접근 가능한 레코드만 병합, 없는 Source는 건너뛰고 안내 | 충족 | `test_import::test_records_of_a_root_that_is_no_current_source_are_skipped_and_the_root_named_once`, `test_import::test_records_whose_file_is_not_in_its_folder_are_skipped`, `test_import::test_root_that_cannot_be_opened_is_tried_once_and_its_records_skipped` | Q23(2026-12-03) |
| 25 | 사진 파일을 건드리지 않음, 결과 알림 | 충족 | `test_originals_untouched::test_export_writes_its_file_outside_the_sources_and_changes_no_file`, `test_originals_untouched::test_import_into_an_empty_library_adds_the_records_and_changes_no_file`, `test_transfer_ui::test_korean_result_is_laid_out_as_the_user_decided` | Q22(2026-12-03) |
| 26 | 유형 충돌, 파일 안 중복 ID, 순환의 결정적 처리 | 충족 | `test_import::test_album_whose_public_id_has_another_type_here_is_skipped`, `test_import::test_file_breaking_a_rule_is_rejected_saying_why_and_where`, `test_import::test_member_or_condition_closing_a_cycle_is_left_out_in_file_order` | – |

## 비기능

| AC | 요지 | 판정 | 시험 | 실기 |
|---|---|---|---|---|
| 27 | §9.3 지표가 확정한 목표를 충족 | 충족(SMB는 11-15 값) | – | 1단계(T084 로컬, T162 SMB, 2026-11-15), 2단계(T102·T204, 2026-11-25; T217, T205). 릴리스 전 로컬 재측정(R-3, 2026-12-04, research R19 addendum): 로컬 지표 모두 통과 |
| 28 | 주요 작업을 리모컨만으로 | 충족 | `test_ui_standard_manager::test_toggle_keys_select_and_deselect_on_both_panels`, `test_ui_album_list::test_context_menu_select_deselect_toggles_the_focused_album` | Q9와 quickstart §4 "관리 화면 키"(T098, 2026-11-23·24), Q15(T123) |

## 앨범 노드

| AC | 요지 | 판정 | 시험 | 실기 |
|---|---|---|---|---|
| 29 | 노드 7개의 항목·정렬·개수, 공개 ID | 충족 | `test_external_lookup_v1::test_albums_root_lists_the_seven_album_nodes_in_fixed_order`, `test_external_lookup_v1::test_recently_added_albums_node_holds_the_newest_user_albums_up_to_the_count`, `test_external_lookup_v1::test_random_albums_node_holds_user_albums_up_to_the_count`, `test_album_nodes::test_each_node_has_its_public_id` | Q13c(T218, 2026-11-26) |
| 30 | 연도·도시 폴더, 같은 이름의 도시, 장소 숨김 | 충족 | `test_external_lookup_v1::test_dates_lists_the_years_of_the_representative_dates_newest_first`, `test_external_lookup_v1::test_places_lists_city_folders_by_name`, `test_external_lookup_v1::test_city_folder_url_opens_that_city`, `test_external_lookup_v1::test_places_node_is_empty_without_a_warning_while_places_are_hidden` | Q13c(T218) |

## 남은 항목

수용 기준에서 근거가 모자란 것이다. T146(전체 Tier 2)에서 함께 한다.

- [X] R-1 (AC 10) 실제 Kodi에서 **SMB Source의 재귀 슬라이드쇼**를 두 방식(경로에 자격 증명, 비밀번호 저장소) 모두 재생하고,
  비밀번호 저장소 방식 Source의 **외부 목록 항목을 연다**. T111에서 SMB 슬라이드쇼는 확인하지 못했고(tasks T111), Q7은 이것을
  T111로 넘겼다. SMB 비디오 재생도 PoC에서 확인하지 못했다.
  - 2026-12-04 통과(Claude, 시험 프로필, Kodi 21.3. `smb-a` 화면은 사용자가 눈으로 확인). 경로 방식(합성 파일 6개):
    하위 폴더까지 순서대로 재생, SMB 영상 재생. 비밀번호 저장소 방식(2,080파일): 외부 목록 항목이 열리고 재귀
    슬라이드쇼가 재생됨. 두 Source 모두 애드온의 DB·파일·로그에 비밀번호 0건. 기록은 `tier2-final.md`.
- [X] R-2 (AC 12) 실제 Kodi에서 README의 **백업 복원 절차**를 한 번 그대로 따라 해 라이브러리가 백업 시점으로 돌아오는지
  본다.
  - 2026-12-03 통과(Claude, 시험 프로필, Kodi 21.3, 합성 사진 16장): 가져오기가 만든 `-import` 백업 뒤에 앨범 하나를
    지우고 다른 하나를 만들었다(`-wal`이 남은 상태). Kodi를 끄고 백업을 `MyPictures.db`로 복사하고 `-wal`·`-shm`을 지운 뒤
    다시 시작했다. 라이브러리가 백업 시점(레코드 16, 그 앨범)이고 Kodi 목록에 그 앨범과 사진 3장이 보였다.
    `integrity_check`는 ok, 애드온의 warning·error 로그는 0줄이다.
- [X] R-3 (AC 27) 마지막 성능 측정(T205, 2026-11-27) 뒤의 변경(스마트 앨범, 자동 업데이트, 가져오기·내보내기, T242)을 반영해
  §9.3의 로컬 지표를 다시 잰다.
  - 2026-12-04 통과(사용자 결정: 로컬만. Claude, 개발 PC Kodi 21.3, 1단계 3회전과 2단계 9회전): 모든 로컬 지표가 목표 안이다.
    처음 스캔 6.8초(목표 20초), 다시 스캔 0.62초(2초), 중첩 표준 앨범 목록 최악 2.94초(10초). 다시 스캔은 11-14보다 17% 느리고
    중첩 앨범의 첫 응답·전체 완료는 최대 12% 느리지만 목표에서 멀다. SMB는 다시 재지 않았다. 값은 research R19 addendum(2026-12-04).

## 수용 기준 밖에서 남은 것 (T146)

- [X] quickstart §4 "잠긴 Source": 잠금 Source의 사진이 외부 목록에 보이는지 확인하고 PRD §9.4에 반영한다. 2026-12-03에는 코드가
  잠금 설정을 읽지 않았다.
  - 2026-12-04~05 해결: 공유 허용이 꺼졌거나 지금 잠긴 Source를 외부 조회와 재귀 슬라이드쇼에서 없는 것처럼 다루고(T246), 그 안의
    열린 Source는 보이며(T248), 제한이 있으면 목록을 저장하지 않고(T249), Source 경로를 ASCII 대소문자 구분 없이 맞춘다(T250,
    T251). 모두 실기 통과(tasks Phase 12, PRD §9.4, external-lookup §1).
- quickstart §4의 NFS·SFTP·WebDAV는 서버가 없어 미확인으로 둔다(2026-11-24 사용자).
