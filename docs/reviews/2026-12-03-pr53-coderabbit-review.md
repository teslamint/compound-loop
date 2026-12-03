# Review: CodeRabbit on PR #53 (verify-re-review)

- PR: https://github.com/teslamint/compound-loop/pull/53
- Reviewer: CodeRabbit (GitHub app), review submitted 2026-12-03T16:01:02Z, state COMMENTED, 12 Minor findings
- Reviewed head: b93b251
- Triage by: the orchestrating session (Claude Opus 5.5, omp)
- Fixes: commit 5d1d3ce; recorded in docs/deviations/2026-12-03-verify-re-review-coderabbit-005.md

## Triage

| # | Finding | Verdict | Reason |
|---|---|---|---|
| 1 | Plan U0 baseline rerun runs fixtures in the current dir, not the detached worktree | Valid, historical | The baseline of record was actually produced in the detached worktree (Log line at 02:54:17Z: "detached worktree /tmp/vrr-base-main"). The plan text as written is wrong. Plans are not edited after approval; record in the PR, no code change. |
| 2 | Addendum 004 says an existing temporary always blocks; a startup leftover regular file is removed | Valid | Doc wording. Fix the addendum text. |
| 3 | Parent-directory fsync failure after os.replace reports progress-invalid as if nothing changed; retry returns unchanged without syncing | Valid | Code at review_event_core.py ~1206-1217. Fix: after replace, a sync failure raises a distinct detail saying the ledger was replaced but durability is unconfirmed; the `unchanged` path fsyncs the directory before returning. |
| 4 | Uniqueness scan reads whole owned files | Valid, perf | Read only the first line. Cheap. |
| 5 | CR check applies to the whole file, spec limits grammar to frontmatter | Rejected as a change; recorded as a deviation | CodeRabbit reads the spec correctly: "The command reads only the YAML frontmatter" (spec line 204) and the spec has no line-ending rule for the body. The implementation keeps rejecting CR anywhere in the file because the command appends a Log line to the body (a CRLF body would get mixed endings) and the U1a review pinned whole-file rejection (vrr_crlf_ledger_rejected). Addendum 005 records this as a deliberate deviation from the spec. |
| 6 | Spec S5 names disposition-conflict for both cases | Valid, doc | Spec is approved; record in PR. Implementation and Check 9 already distinguish (finding-fixed-terminal for another event). Test table lines 323-324 already separate the two cases. |
| 7 | Blocking tests do not assert exit code 1 | Valid | Assert exit 1 in the vrr run helper. |
| 8 | Success comparison uses read_text, hiding CRLF changes | Valid | Use read_bytes().decode. |
| 9 | vrr_tmp_symlink_planted passes if the hook value is dropped | Valid | Assert the write-stage detail (Errno 17 / File exists), not just progress-invalid. |
| 10 | vrr_fingerprint_charset seals an object, so the type check catches it | Valid | Seal a string with a forbidden char and assert the charset detail. |
| 11 | Timestamp regex accepts anything | Valid | Check YYYY-MM-DDTHH:MM:SSZ. |
| 12 | Unreadable owned file skipped in uniqueness scan | Valid | OSError on read blocks with review-event-integrity naming the path; decode/JSON errors still skip. |

SonarCloud (not a required check; required is reject-fixture-identity only): duplicated literal, cognitive complexity 16>15, regex style. Fix the duplicated literal; leave complexity and regex style unless cheap.

## Findings (CodeRabbit text, unedited apart from HTML stripped)

### 1. 기준선 검사를 detached worktree에서 실행하세요.

docs/plans/2026-12-03-001-feat-verify-re-review-operation-plan.md, lines 88 · 🎯 Functional Correctness · ⚡ Quick win

/tmp/vrr-base-851db6b.out이 없으면 이 절차는 851db6b worktree를 만듭니다. 그러나 bash scripts/test-python-compatibility.sh fixtures는 현재 작업 디렉터리에서 실행합니다. 현재 PR에서 발생한 실패가 기준선에 들어가면 U3의 comm -13이 그 실패를 새 회귀로 검출하지 못합니다.
/tmp/vrr-base-main으로 이동하는 서브셸에서 스크립트를 실행하고, PYTHON_SUPPORT_FILE도 그 worktree의 스키마를 가리키게 하세요. 그 후 정해진 출력 파일에 결과를 저장하세요.

### 2. 기존 임시 파일 복구와 쓰기 시점의 충돌을 구분하세요.

docs/deviations/2026-12-03-verify-re-review-final-review-symlink-004.md, lines 38–40 · 🎯 Functional Correctness · ⚡ Quick win

중단된 실행이 일반 임시 파일을 남기면 _cleared_temporary가 그 파일을 제거하고 검증을 계속합니다. 현재 문구는 파일이 이미 존재하면 항상 progress-invalid로 차단한다고 설명합니다. 이 문구로 인해 운영자가 정상적인 재실행 대신 임시 파일을 수동으로 지울 수 있습니다.
초기 정리에서는 일반 파일을 제거하고 링크나 다른 유형을 거부한다고 명시하세요. 초기 정리 이후 경로가 다시 점유되면 O_EXCL이 쓰기를 차단한다고 별도로 설명하세요.

### 3. 교체 후 동기화 실패를 미반영 실패와 구분하세요.

skills/implementing/scripts/review_event_core.py, lines 1215–1217 · 🗄️ Data Integrity & Integration · 🏗️ Heavy lift

os.replace가 성공한 뒤 부모 디렉터리의 fsync가 실패하면, CLI는 progress-invalid를 반환하지만 fixed 행, 집계, Log는 이미 바뀌었습니다. 같은 이벤트를 재호출하면 행이 일치하므로 unchanged를 반환하고 디렉터리 동기화를 재시도하지 않습니다. 따라서 처음에는 변경이 없었던 것처럼 실패하고, 다음에는 내구성을 확인하지 않고 성공할 수 있습니다.
교체 전 실패는 기존처럼 처리하세요. 교체 후 실패는 ledger가 이미 바뀌었고 내구성이 확인되지 않았음을 호출자에게 알리세요. 이 상태에서 재시도를 성공으로 반환하려면 먼저 디렉터리를 동기화하세요. 관련 학습의 “If the directory handle was obtained and the subsequent os.fsync() call raises, treat this as a real failure”를 적용했습니다.








Source: Learnings

### 4. 고유성 검사에서 각 소유 파일의 첫 줄만 읽으세요.

skills/implementing/scripts/review_event_core.py, lines 1351 · 🚀 Performance & Scalability · ⚡ Quick win

Check 6은 헤더의 schema와 event_id만 사용합니다. 그러나 read_bytes().split(...)은 체인 밖의 아티팩트 본문까지 읽고 복사합니다. 큰 보고서가 누적되면 unchanged를 반환하는 재실행도 모든 본문을 읽습니다. 파일을 바이너리 모드로 열어 readline()만 호출하면 같은 중복 판정을 유지하면서 본문 I/O와 할당을 제거할 수 있습니다.

### 5. CR 검사를 frontmatter에만 적용하세요.

skills/implementing/scripts/review_event_core.py, lines 231 · 🎯 Functional Correctness · ⚡ Quick win

구분자와 frontmatter가 모두 LF여도, 닫는 --- 뒤의 본문 한 줄이 CRLF이면 progress-invalid로 종료합니다. 명세의 문법 제한은 frontmatter에 적용됩니다. 본문의 줄 끝 때문에 정상 검토 체인을 검증하지 못하면 운영자가 무관한 본문을 수정해야 합니다. 닫는 구분자까지 CR을 검사하고, 이후 본문은 원래 바이트를 유지하세요.

### 6. S5에서 기존 fixed 행의 진단을 구분하세요.

docs/specs/2026-12-03-verify-re-review-operation-design.md, lines 84–87 · 🎯 Functional Correctness · ⚡ Quick win

resolved_by가 현재 이벤트와 같지만 rationale이 다르면 명령은 disposition-conflict를 반환합니다. 반면 행이 체인 밖의 unit:U2:2를 가리키면 Check 9와 구현은 finding-fixed-terminal을 반환합니다. S5는 두 사례 모두 disposition-conflict라고 설명합니다. 운영자가 충돌 원인을 구분할 수 있도록 두 진단을 각각 명시하세요.

### 7. 차단 테스트에서 종료 코드 1을 확인하세요.

scripts/test-run-artifact-integrity.sh, lines 1823 · 🎯 Functional Correctness · ⚡ Quick win

명세는 차단 시 종료 코드 1을 요구합니다. run_cli는 모든 0이 아닌 종료 코드를 Blocked로 변환합니다. 따라서 event-unknown 진단과 원장 바이트가 그대로라면, CLI가 2를 반환해도 이 단언은 통과합니다. verify-re-review의 실패 결과에서 정확한 종료 코드를 확인하세요. (raw.githubusercontent.com)

### 8. 성공 후 원장을 개행 정규화 없이 비교하세요.

scripts/test-run-artifact-integrity.sh, lines 1957 · 🗄️ Data Integrity & Integration · ⚡ Quick win

CLI가 수정 대상이 아닌 줄의 LF를 CRLF로 바꿔도 read_text()가 CRLF를 LF로 바꾸므로 테스트는 통과합니다. 후속 검증은 CR이 있는 원장을 거부합니다. 명령 실행 전후에 read_bytes().decode("utf-8")를 사용하면 기존 비교를 유지하면서 개행 변경도 검출할 수 있습니다. (docs.python.org)

### 9. 심볼릭 링크 설치 실패와 쓰기 거부를 구분하세요.

scripts/test-run-artifact-integrity.sh, lines 2250 · 🎯 Functional Correctness · ⚡ Quick win

plant-tmp-symlink가 허용된 후크 값에서 빠지면 CLI는 링크를 설치하기 전에 progress-invalid를 반환합니다. 원장과 대상 파일도 그대로이므로 테스트는 통과합니다. 임시 경로가 이미 점유되어 쓰기 단계에서 거부됐음을 나타내는 진단을 확인하세요. 그래야 보호하려는 경로에 도달하지 않은 실행을 성공으로 처리하지 않습니다. (raw.githubusercontent.com)

### 10. 문자 집합 검사는 금지 문자가 있는 문자열로 검증하세요.

scripts/test-run-artifact-integrity.sh, lines 2486–2487 · 🎯 Functional Correctness · ⚡ Quick win

이 사례는 문자열 대신 객체를 봉인합니다. 문자 집합 정규식 검사만 제거해도 문자열 타입 검사가 객체를 같은 review-event-integrity 진단으로 거부하므로 테스트는 통과합니다. 원장에는 파싱 가능한 fingerprint를 두고, 봉인 결과에는 fp: a처럼 금지 문자가 있는 문자열을 넣으세요. 문자 집합 오류의 상세 진단까지 확인하면 이후 인벤토리 불일치로 테스트가 통과하는 것도 막을 수 있습니다. (raw.githubusercontent.com)

### 11. Log 타임스탬프의 UTC 형식을 검증하세요.

scripts/test-run-artifact-integrity.sh, lines 1883 · 🎯 Functional Correctness · ⚡ Quick win

updated와 Log에 모두 invalid를 기록해도 테스트는 통과합니다. \S+가 두 값을 받아들이고, 기대 원장에도 실제 출력에서 가져온 값이 들어가기 때문입니다. 두 값이 같은지 확인하기 전에 명세의 YYYY-MM-DDTHH:MM:SSZ 형식을 검증하세요. (raw.githubusercontent.com)

### 12. 읽을 수 없는 소유 파일을 건너뛰면 중복 결과 검사를 통과할 수 있습니다.

skills/implementing/scripts/review_event_core.py, lines 1353–1354 · 🗄️ Data Integrity & Integration · ⚡ Quick win

owned_path.read_bytes()가 OSError를 던지면 현재 분기는 파일을 건너뜁니다. 같은 event_id의 두 번째 래퍼가 소유 목록에 있고 그 파일만 읽을 수 없으면, 검사는 중복을 찾지 못합니다. 그러면 fixed 행이 기록될 수 있으며, 명세가 요구하는 review-event-conflict 차단이 일어나지 않습니다.
JSON 파싱 실패와 디코딩 실패는 래퍼가 아닌 파일로 보고 건너뛰는 것이 맞습니다. 읽기 자체가 실패한 경우에만 review-event-integrity로 차단하세요. 차단 진단에는 파일 상대 경로를 포함하세요. 같은 변경을 skills/release-loop/scripts/review_event_core.py에도 적용하세요.

제안 수정         try:
             first = owned_path.read_bytes().split(b"\n", 1)[0]
-            header = json.loads(first)
-        except (OSError, UnicodeError, json.JSONDecodeError):
+        except OSError as exc:
+            raise ReviewBlocked("review-event-integrity", f"{relative}: {exc}") from exc
+        try:
+            header = json.loads(first)
+        except (UnicodeError, json.JSONDecodeError):
             continue

