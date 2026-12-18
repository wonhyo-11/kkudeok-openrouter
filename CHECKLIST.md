# CHECKLIST

최종 갱신: 2026-12-19 (KST). 요구사항 원문은 `docs/REQUIREMENTS.md`에 있습니다.

검증 구분: **실제 확인** / **모의 확인**(외부 경계만 모의) / **미검증** / **실패**
테스트 경로: `backend/tests/*.py` (pytest 55개), `android-app/app/src/test/java/kr/kkudeok/app/LogicTest.kt` (JVM 18개: MinutesTest·LocalRulesTest·OutboxTest·ConsentRulesTest·WelfareJsonTest·ServerContractTest)

## 0. 최종 판정 요약

| 항목 | 판정 | 근거 |
|---|---|---|
| APK 빌드 | **실제 확인** | `build-apk.bat` → `gradlew.bat testDebugUnitTest assembleDebug`, BUILD SUCCESSFUL(CameraX 1.5.1), `app-debug.apk` 18,758,812 bytes |
| 기기 설치·실행 | **미검증** | 연결된 기기 1대가 `unauthorized` 상태이고 에뮬레이터가 없음. `build-apk.bat install`이 설치를 거부하는 것을 확인함 |
| 앱 ↔ 센터 왕복(서버 API) | **실제 확인**(HTTP) / 앱 UI 경유는 **미검증** | 실행 중인 uvicorn 서버에 실제 HTTP로 확인: 요양보호사 로그인 → 09:00 시작 → 메모 → 문의 → 센터 로그인 → 회신 저장 → 16:00 시작 태그에서 회신 수신. Android 화면을 통한 왕복은 기기가 없어 확인하지 못함 |
| 실제 OpenRouter 사업 선별 | **미검증** — OpenRouter 실제 추천 미검증 | `KKUDEOK_OPENROUTER_API_KEY` 미설정. 개발용 키는 쓰지 않음. 모의 검증 완료. 재실행: `backend\.venv\Scripts\python tests\live_check.py --yes` |
| 공공데이터 실조회 | **미검증** | `PUBLIC_DATA_API_KEY` 미설정. 페이지 넘김·오류 코드·캐시는 모의로 확인 |
| 녹화 파일 재생(소리·동의·서명 중간 프레임·완료 프레임) | **미검증** | 실기기 필요. OverlayEffect(PREVIEW·VIDEO_CAPTURE) 합성 코드는 구현함. 센터 재생 경로(복호화·no-store)는 모의 바이트로 확인 |
| 실물 NFC | **미검증** | NfcAdapter 리더 모드와 테스트 태그 등록 API는 구현함. 서버 검증 로직은 실제 확인 |
| 전·후면 동시 촬영 | 구현 · 실기기 **미검증** | CameraX 1.5.1 `ConcurrentCamera`+`CompositionSettings`: 같은 UseCaseGroup(Preview·VideoCapture·OverlayEffect)을 전·후면에 묶어 메인+PIP 한 영상으로 녹화하고, 동의 문구·서명 획·완료 표시는 합성 영상 위에 그림. 미지원·연결 실패 시 단일 카메라로 전환, `camera_mode`=dual/single 전송 |
| 백엔드 자동 검사 | **모의 확인** 55/55 통과 | `tests/run_all_checks.py` |
| Android 단위 테스트 | **실제 확인** 18/18 통과 | `testDebugUnitTest` (ServerContractTest: 백엔드 실제 응답을 엄격 디코딩 — `center_id` 문자열 등) |

## 1. 요구사항별

| ID | 요구사항 | 화면·API | 상태 | 테스트 | 결과 |
|---|---|---|---|---|---|
| 1-1 | 역할 분리, 공유 백엔드, 기관 미제출 문구 | Android 앱, `/center`, `/api/*` | ✅ | test_flow, test_discovery(센터 연결) | 모의 확인 + 실서버 HTTP 실제 확인 |
| 1-2 | 폴더 격리, Git 제외, `.env.example`, Wrapper 포함 | `.gitignore`(원본 보존 + 추가), `backend/.env.example`, `android-app/gradle/wrapper` | ✅ | 수동 | 참고 이미지·실행기 보존, 상위 폴더 미탐색 |
| 1-3 | 화면 스타일 | `ui/theme`, `center/style.css` | 🟦 | — | 색·모서리·전폭 버튼·글자 배지 적용. 실기기 글꼴 확대 표시는 미검증 |
| 2-1 | 오늘 방문, 시작 태그, 인계 소진 규칙 | `GET /api/app/today`, `POST …/start`, `POST /api/app/tags/register` | ✅ | test_full_day_handover_continuity, test_nfc_test_tag_registration | 중복 시작·잘못된 순서·타인 태그·방식 불일치 차단, 다른 어르신 방문으로는 인계가 소진되지 않음 |
| 2-2 | 필수 질문 6종, 질문별 공유, 이월, 추가 확인, 옛 질문 답 무효 | `PUT …/answers/{rq}`, `POST …/end` | ✅ | test_required_answers_sharing_followup_and_stale, test_full_day | ‘확인 못함’ 이월, 미공유 답 비노출, 미수령 → followup 상담, 옛 버전 답 stale |
| 2-3 | 메모 저장·버전, 별도 작업, 주제 수정, 늦은 응답 무시, 로컬 규칙 | `POST …/memo`, `GET …/analysis`, `PUT …/topics` | ✅ | test_late_ai_response_never_overrides_user_edit, test_memo_versions_and_conflict, test_ai_error_statuses | 원본 보존, 동일 내용 재저장 병합, 버전 충돌 409. 앱의 기기 먼저 저장·미전송 보관함은 단위 테스트(Outbox) |
| 2-4 | 오늘 확인할 복지 지원 ①②③, 원장 대 현장 답, 막힘, 문의, 미루기 | `GET …/welfare`, `PUT …/field-status`, `POST …/deferrals`, `POST /api/app/inquiries` | ✅ | test_renew_d58_and_field_status_blocking, test_full_day, test_inquiry_requires_share_consent | D-58 갱신, 현장 답이 원장을 바꾸지 않음, 충돌 시 신청 차단, 미룬 항목이 다음 시작에 표시됨 |
| 2-5 | 종료 태그, 시간 합계, 상태 4종, 특이사항 180자, 서명 분리, 1회 반영 | `POST …/end`, `POST …/care-record` | ✅ | test_care_record_minutes_signatures_idempotency, MinutesTest | “15분 더 입력하세요.” 안내, 같은 서명 거부, 중복 전송 1회 반영 |
| 3-1 | 설명 녹음(허락 2개, 2분, 강도, 약한 신호, 다시 녹음) | `RecordScreen`(설명 단계) | 🟦 | ConsentRulesTest(앱) | 실기기 마이크 미검증 |
| 3-2 | 동의·서명 단일 영상, 프레임 합성, TTS 0.93배속, 2:30 제한 | `RecordScreen`(OverlayEffect) | 🟦 | — | 코드 구현. 녹화 파일 확인·동시 촬영 합성은 실기기 **미검증** |
| 3-3 | 허락 독립, 묶음 전송, 해시·순서 검증, 멱등, 부분 도착 비노출, 삭제·취소·중단 | `POST /api/app/applications`, `PUT …/parts/{kind}`, `GET …/by-key`, `POST /api/app/cases/{id}/actions`, `POST /api/app/recheck-requests` | ✅ | test_application_bundle_lifecycle_and_expiry, test_application_refusals, test_user_delete_cancel_stop_and_center_complete, test_recheck_without_attachments | 약한 신호·공유 허락 누락·비동의·모의 미리보기·순서 위반·2분 30초 초과·해시 불일치·크기 초과·키 충돌 거부 |
| 4-1 | 권한, 세션, 잠금, CSRF, 증빙 AES-GCM 메모리 30분, 재시작 복구, no-store, 임시 파일 없음 | `auth.py`, `evidence.py`, `applications.py` | ✅ | test_access_control, test_lockout_and_session_expiry, test_no_hardcoded_passwords, test_restart_marks_evidence_lost | 다른 역할·센터·담당 접근 차단, 29분 열람 가능·30분 폐기(열람해도 연장 안 됨), DB 파일에 증빙 바이트 없음, nonce 고유 |
| 4-2 | OpenRouter: 앱 키 하나, 두 모델 분리, 엄격한 스키마, 재검증, 비식별, 모델 확인 | `openrouter.py`, `memo.py`, `pii.py` | ✅(모의) | test_external_payload_has_no_identifiers, test_blocked_pii_stops_external_analysis, test_memo_only_success_is_not_reported_as_ai_comparison | 외부로 보내는 내용에 이름·전화·회원번호·방문 ID·키 없음, strict=true, 모델 없음 시 `model_unavailable` |
| 4-3 | 공공데이터 전수 페이지 수집, 키 1회 인코딩, 0건·부분·한도·인증 구분, 캐시, 식사 요일 | `publicdata.py`, `meals.py` | ✅(모의) | test_public_data_zero_partial_quota_auth, test_cache_reuse_and_invalidation, test_keyword_free… | `serviceKey=TEST%2BKEY%3D%3D`(이중 인코딩 없음), 마지막 페이지까지 읽음, 실패는 캐시하지 않음, 서울 공식 안내는 AI 후보 수에 넣지 않음 |
| 4-4 | 센터 웹: 필터, 상세, 첨부·남은 시간, 검토·재확인, AI 초안, 회신 충돌, 필수 질문, 원장, 가져오기 | `/center`, `/api/center/*` | ✅ | test_reply_version_conflict…, test_ledger_*, test_access_control | API 검사 통과, 실서버에서 `/center` 200·app.js 구문 확인. 브라우저 화면 조작은 미검증 |
| 8-1 | OpenAI 직접 연동(기본) + OpenRouter 유지, 공급자별 인증·파라미터, 4개 경로 적용, strict 스키마 | `openrouter.py`(AIClient), `config.py` | ✅(모의) | test_openai_default_request_shape_and_switch_to_openrouter | Responses API `text.format` json_schema strict, `store:false`, temperature 미전송, 모델별 reasoning effort(gpt-5.4-mini·gpt-6.1-terra 공식 문서 기준). 실행 중 전환 후 OpenRouter로 요청 |
| 8-2 | 모델 변경·저장·복원, 미지원 모델 임의 교체 금지 | `runtime.py`, `/api/admin/settings` | ✅(모의) | test_model_change_persists_and_unknown_model_is_not_swapped | 같은 DB로 재시작하면 복원됨, 없는 모델은 `model_unavailable`로 표시하고 요청하지 않음 |
| 8-3 | 키 DPAPI 사용자 범위 암호화, 응답·로그·DB 평문 없음, 삭제 | `secretstore.py`, `/api/admin/keys/*` | ✅ | test_keys_dpapi_encrypted_never_returned_or_logged | **실제 확인**(Windows DPAPI, 모의 키): DB 파일·blob·응답·로그에 평문 없음, 재시작 후 복호화됨 |
| 8-4 | 관리자 전용(센터 직원·요양보호사·비로그인 차단), CSRF·Origin | `auth.admin_user` | ✅ | test_admin_only_access | `center1` 403 admin_only, CSRF 누락·타 출처 403 |
| 8-5 | 무과금·과금 연결 테스트 구분, 사용량·토큰·비용(실제/추정) | `AIClient.test_connection`, `UsageLog` | ✅(모의) | test_connection_tests_free_vs_billed | 무과금 테스트는 생성 요청 0건, OpenAI 비용은 ‘추정’으로만 표시 |
| 8-6 | 인증 오류·한도 초과·타임아웃 | AI·공공데이터 | ✅(모의) | test_ai_error_mapping_auth_quota_timeout, test_public_timeout_is_reported | insufficient_quota→no_credit, 429→rate_limited, 401→key_invalid, 타임아웃 구분, 최근 오류에 표시 |
| 8-7 | 공공자료 서버 공동 캐시, 일일 호출 수·한도, 마지막 정상 조회, 캐시 갱신(실패 시 기존 유지) | `publicdata.py`, `/api/admin/public/refresh` | ✅(모의) | test_public_cache_shared_and_quota_status | 두 번째 조회 HTTP 0건, 서버 한도 도달 시 호출 없이 quota |
| 8-8 | 설정 변경 후 세션·방문·메모·접수 보존, Android `/api/meta` 호환 | — | ✅(모의) | test_settings_change_preserves_sessions_visits_cases | Android 소스 변경 없음 |
| 8-9 | 실제 OpenAI·공공데이터 호출 | — | ⬜ | — | **미검증**: 실제 키 미등록, 유료 호출 안 함 |
| 5-1 | CHECKLIST·SPEC·요구사항 보존 | 루트, `docs/` | ✅ | — | — |
| 5-2 | 빌드, 실행기(한글·공백 경로), README | `run-backend.bat`, `build-apk.bat`, `README.md` | ✅ | 수동 | `_경로 테스트` 연결 폴더에서 `run-backend.bat` 실행 → `/center` 200 확인 후 연결 폴더 제거 |
| 6-1-A | 저장 후 메모 정리와 비교를 별도 작업으로, 무효화, 15분 재사용, 입력 키 | `Service.save_memo` / `ensure_rec_job` | ✅ | test_cache_reuse_and_invalidation | 원장이 바뀌면 새 작업, 같은 입력은 같은 작업 |
| 6-1-B | 오늘 0 + 30일 최대 12건, 비식별, 미확인 보존 | `Service._records`, `rec_context` | ✅ | test_adversarial(과거 기록 번호) | — |
| 6-1-C | 모집단, 사전 제외 이유, 직접 문의한 사업 표시 | `recommend.prefilter` | ✅ | test_keyword_free(제외 사유별 수) | 타 지역·타 구·연령·종료·이용 중 제외 |
| 6-1-D | 남은 사업 전부를 묶음으로 모델에 보냄, 판단 규칙 원문 | `Recommender.run` | ✅ | test_keyword_free(`sent_equals_review`), test_middle_batch_failure_is_partial_not_success | 보낸 사업 집합 = 사전 필터 통과 집합 |
| 6-1-E | 코드·이름·기록·인용·문맥·관련성·중복 검증, 상세 재확인, 조건 판정 | `recommend`, `conditions` | ✅ | test_adversarial_model_outputs_never_become_candidates, test_condition_combinations, test_found_but_all_fail… | 거짓 코드, 다른 이름, 허위 인용, 가족 병력, 해결된 과거, 중복, 거주기간 미상, 상세 누락이 모두 후보에서 걸러짐 |
| 6-1-F | 다섯 분류, 최대 5개, 사업명·코드가 문의까지 이어짐 | `/welfare`, `/inquiries` | ✅ | test_keyword_free, test_renamed_code… | — |
| 6-1-G | 상태 구분, 진단 기록(원문·개인정보 없음) | `GET /api/app/diagnostics/{job}` | ✅ | test_ai_error_statuses, test_no_keys | 401·429·500·시간 초과·잘못된 JSON·키 없음·공공자료 없음 구분 |
| 6-2 | 41개 항목 번호·이름·순서 | `checklist41.ITEMS` | ✅ | test_41_items_exact_names_order_no_gaps_no_dupes | 원문과 1:1 일치 |
| 6-3 | 25개 변화 매핑 | `checklist41.CHANGES` | ✅ | test_25_change_mapping_exact | 원문과 1:1 일치 |
| 6-4 | 먼저·함께·찾아보기·마친 항목, 지역 조건, 주체·시제, 치매 미신청 원장, 처리 상태 | `/welfare`.checklist, `PUT …/checklist/{no}`, `GET /api/app/checklist/search` | ✅ | test_bereavement, test_junggu_move_in, test_first_visit_conflict, test_negative_cases…, test_dementia…, test_states… | 사별 → 11·12·13·14, 중구 전입 → 9개, 첫 방문일 충돌 → 03, 옆집·이사 취소·아들 보청기는 생성하지 않음 |
| 6-5 | 판정 규칙 12종 | `recommend`, `conditions`, `memo` | 🟦 | 위 E·조건 시험 | 규칙 01·02·03·05·06·08·10·12는 코드와 시험으로 확인. 04·07·09·11은 모델 지시와 일반 조건 해석에만 의존하며 별도 시험 없음 |
| 7-1 ① | 검색어 없는 발굴, 바꾼 코드, 목록에 없는 신규 사업 | test_discovery | ✅ | 3개 시험 | **모의 확인** |
| 7-1 ② | A → B → 0건, 보낸 집합 검증, 거짓 응답, 조건 조합 | test_discovery | ✅ | 6개 시험 | **모의 확인** |
| 7-1 ③ | 실제 연동 증거 | `tests/live_check.py` | ⬜ | — | **미검증**: 키 없음. 실제 모델 호출, 유효 후보 발견, 센터 연결 모두 기록 없음 |
| 7-2 | 회귀 검사 | backend tests | ✅ | 46개 | 영상 파일 재생, 권한 거절 UI, 회전·재시작은 실기기가 없어 **미검증** |
| 7-3 | 완료 보고 | README, 이 파일 | ✅ | — | — |

## 2. 실제 연동 기록 (7-1 ③)
- 시각: 해당 없음 · 모델: `anthropic/claude-sonnet-5.5`(설정값) · 실제 요청: **안 함**
- 이유: 앱 전용 `KKUDEOK_OPENROUTER_API_KEY`와 `PUBLIC_DATA_API_KEY`가 모두 설정되지 않음
- 재실행: 키를 `backend\.env`에 넣고 `backend\.venv\Scripts\python tests\live_check.py --yes`를 실행하면 결과가 `docs/live-check-result.json`에 남음

## 3. 미구현·한계
- 전·후면 동시 촬영: PIP 위치·회전은 실기기(SM-S911N) 확인 필요.
- 녹화 합성의 회전·전면 카메라 좌우 반전 보정은 코드만 있고 실기기 확인이 없음.
- 앱이 보내는 동의 시점은 기기 시계를 씀. 서버는 공유 허락 후 30분 유효 여부를 서버 시계로 판단하므로, 기기 시계가 크게 틀리면 `consent_expired`가 날 수 있음.
- `FLAG_SECURE` 때문에 앱 화면 캡처·녹화가 막힘(시연 화면 공유 시 참고).
- 공공데이터 응답 필드명은 공개 명세를 기준으로 너그럽게 해석함. 실제 응답과 일부 다를 수 있어 실조회 확인이 필요함.

## 4. 외부 검증(Android 15) 지적 수정 — 2026-12-19

| 항목 | 구분 | 근거 |
|---|---|---|
| 서버 상태 계약·중복 접수·전자 신청서 대조·동의 시각·재시작 처리 | 모의 확인 | backend pytest 128개 통과 |
| NFC UID 정규화·3개 태그 배정·기존 DB 이전·관리자 변경 | 모의 확인 | backend pytest, 앱 단위 시험 |
| 복지 조건·배달 요일·메모 부정/재발·갱신 재안내 | 모의 확인 | backend pytest |
| 서류·보호자 안내 API, 센터 서류 상태 | 모의 확인 | backend pytest |
| 센터 웹 태그 배정·서류 표 화면 | 모의 확인 | 가짜 DOM 실행만. 실제 브라우저 미확인 |
| APK 빌드, 앱 단위 시험 27개 | 실제 확인 | `testDebugUnitTest assembleDebug` |
| 로그인·시연 태그·메모 후 복지 지원·준비 서류·보호자 안내(허락 전)·설명 화면 | 실제 확인(에뮬레이터) | 이후 바꾼 보관함·동의 관리 표시는 재확인 안 함 |
| 설명 녹음 → 녹화 → 서명 → 전송, **큰/작은 화면 전환 종료 수정** | 미검증 | 에뮬레이터를 다른 작업이 함께 쓰게 되어 중단 |
| 실물 NFC, S23 동시 촬영, 실제 음성, 발열, 카메라 권한 회수·통화 중단 | 미검증 | 실기기 시험 필요 |
