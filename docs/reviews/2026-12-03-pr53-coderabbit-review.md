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


## Second review (2026-12-04T00:15:28Z, CHANGES_REQUESTED, head d6280ee)

| # | Severity | Finding | Verdict | Reason |
|---|---|---|---|---|
| A | Major | Verifying an older re-review writes fixed for a finding a newer re-review reports again | Fix | Reproduced: fp-a absent at :2, reported at :3; verifying :2 wrote fixed |
| B | Major | Concurrent verify-re-review runs can delete or replace each other's temporary file | Recorded, not fixed | Not reproduced. Spec lines 199-200 make the orchestrator the single ledger writer with best-effort detection and no lock; locking is new scope. Addendum 006 and a ROADMAP row |
| C | Minor | sealed_result() builds _Checker with __new__ and crashes | Fix | Reproduced: AttributeError '_artifact_root' |
| D | Minor | Indented rows after finding_dispositions: [] are ignored | Fix | Reproduced: parsed with 0 dispositions |
| E | Minor | A last path component that is a symlink into reviews/events escapes Check 6 | Fix | Reproduced: reviews/other/dup.md -> ../events/parked.md not blocked |
| F | Minor | Three cases return early as root and print ok: | Fix | Confirmed at test lines 2380, 2392, 2530 |

## Second review findings (CodeRabbit text, HTML stripped)

### Minor 1. sealed_result()에서 _Checker의 생성자를 호출하세요.

skills/implementing/scripts/review_event_core.py, lines 1005 · 🎯 Functional Correctness · ⚡ Quick win

유효한 결과 경로와 해시를 넘겨도 이 헬퍼는 결과를 반환하지 못합니다. __new__()를 직접 호출하면 _artifact_root와 _events_identity가 설정되지 않습니다. 이어서 result_relative()가 _artifact_root를 읽을 때 AttributeError가 발생합니다. verify_re_review()와 같이 _Checker(repo, root, Ledger(""), journal)로 생성하세요. 두 CLI의 주 경로는 이미 생성자를 호출합니다.

### Minor 2. 인라인 빈 disposition 목록 뒤에 들여쓴 행을 거부하세요.

skills/implementing/scripts/review_event_core.py, lines 576–578 · 🗄️ Data Integrity & Integration · ⚡ Quick win

finding_dispositions: [] 바로 아래에 유보 행이 있으면, 파서는 헤더만 소비하고 바깥 루프가 행을 무시합니다. 저장된 유보 집계가 0이면 검증은 이를 통과시킵니다. 새 fixed 행을 추가할 때 쓰기 경로는 []를 블록 헤더로 바꾸지만 기존 유보 행은 남깁니다. 다음 검증은 그 유보 행을 집계하고 counts-not-derived로 차단됩니다.
[] 뒤에 들여쓴 데이터가 있으면 쓰기 전에 progress-invalid로 거부하세요. review_events: []에도 같은 경계 검사를 적용하고, 실제 빈 목록 뒤의 최상위 키는 계속 허용하세요. 두 코어에 함께 적용하세요.

### Minor 3. 권한 검사를 실행하지 않은 케이스를 성공 집계에서 제외하세요.

scripts/test-run-artifact-integrity.sh, lines 2360 · 🎯 Functional Correctness · ⚡ Quick win

root에서 세 케이스는 CLI를 호출하기 전에 return합니다. 따라서 읽기 불가 파일, 검색 불가 디렉터리, 범위 밖 파일에 대한 검사 없이 정상 완료로 처리됩니다. 이미 CaseSkipped를 던지는 별칭 케이스도 ok:로 출력되므로, 문서의 93 ok:만으로는 실제 검사 실행 여부를 구분할 수 없습니다.
세 조기 반환을 CaseSkipped로 바꾸고, 러너가 실행 성공과 환경상 생략을 별도로 집계하게 하세요. 지원하지 않는 환경에서 실패를 발생시킬 필요는 없습니다. 경로 지침의 “Connect every test request to a specific defect or important contract”에 따라, 이 변경은 권한 기반 차단 검사의 실행 여부를 구분하는 데 한정합니다.
Also applies to: 2372-2372, 2510-2510, 10660-10660







Source: Path instructions

### Minor 4. 최종 경로 컴포넌트가 심볼릭 링크이면 이벤트 디렉터리 안의 결과가 중복 검사에서 빠질 수 있습니다.

skills/implementing/scripts/review_event_core.py, lines 712 · 🗄️ Data Integrity & Integration · ⚡ Quick win

소유 경로의 부모는 reviews/events/ 밖에 있지만 마지막 컴포넌트가 그 안의 결과를 가리키면, realpath(target.parent)는 마지막 컴포넌트를 해석하지 않습니다. 그러면 encloses()가 False를 반환하고, 심볼릭 링크 검사 분기가 그 항목을 건너뜁니다. 이후 다른 검사가 이를 막지 않습니다. 리뷰 기록 005의 항목 3도 항목을 "파일시스템이 해석한 경로" 기준으로 판단하도록 요구합니다.
조상 비교에 마지막 컴포넌트까지 해석한 경로를 사용하세요. 이벤트 디렉터리 안을 가리키는 링크는 범위에 들어가고, 기존 owned result is a symbolic link 진단으로 차단됩니다. 링크 대상은 읽지 마세요. 철자 경로와 실제 경로가 모두 범위 밖인 항목은 계속 건너뛰어야 합니다. 이 결함은 두 코어(skills/implementing/scripts/review_event_core.py, skills/release-loop/scripts/review_event_core.py)에 같은 줄로 존재하므로 두 파일에 함께 적용하세요.

제안 수정-    resolved = Path(os.path.realpath(target.parent))
+    resolved = Path(os.path.realpath(target))

### Major (skills/implementing/scripts/review_event_core.py:1057). 동시에 실행된 `verify-re-review` 호출이 서로의 임시 파일을 지우고 교체할 수 있습니다.

같은 원장에 대해 두 호출이 겹치면 한 호출의 `fixed` 처분이 원장에 기록되지 않은 채 성공으로 보고될 수 있습니다. 임시 경로는 모든 호출에서 같은 이름입니다. 호출은 시작할 때 이 경로의 일반 파일을 삭제합니다(1056–1057). 교체 전에는 같은 이름으로 파일을 새로 만듭니다(1272–1276).

다음 순서가 가능합니다.

1. 호출 A가 임시 파일을 쓰고 정규 파일 검사를 통과합니다(1282).
2. 호출 B가 시작 정리에서 A의 임시 파일을 삭제하고, 같은 이름으로 새 파일을 만듭니다.
3. A가 원장 바이트를 비교하고(1287) `os.replace`를 실행합니다(1289). 원장 바이트는 바뀌지 않았으므로 비교가 통과합니다. 이 이름은 B가 만든 파일을 가리키므로 A는 B의 파일을 원장으로 게시합니다.
4. A는 `verified`를 반환합니다. A의 `fixed` 처분은 원장에 없습니다.
5. B는 자신의 파일 디스크립터로 계속 쓰고, 임시 경로가 없어져 차단 오류를 반환합니다.

B가 쓰기 전에 종료하면 빈 파일이 원장으로 게시됩니다. 두 호출 중 하나가 성공을 보고했는데 원장에는 그 결과가 없으므로, 원장 상태와 성공 응답이 일치하지 않습니다.

원장 읽기, 검증, 교체 구간은 하나의 배타적 잠금 안에서 실행되어야 합니다. 시작 정리는 다른 호출이 만든 임시 파일을 삭제하지 않아야 합니다. 교체 직전에는 교체될 임시 파일이 해당 호출이 만든 파일과 같은지 장치와 inode로 확인해야 합니다. 단독 호출에는 이 요구가 적용되지 않습니다.

### Major (skills/implementing/scripts/review_event_core.py:1510). 오래된 재검토를 검증하면 최신 재검토가 다시 보고한 finding이 `fixed`로 기록될 수 있습니다.

`:2`에서 사라졌다가 `:3`에서 다시 보고된 `fp-a`는 disposition 행이 없는 상태에서 `:2` 검증으로 `fixed`가 됩니다. 검증은 `:1`과 `:2`만 비교하고 `:3`을 확인하지 않습니다. 기존 `fixed` 행을 교체하는 경로에는 나중 재검토 보고 확인이 있지만, 새 행을 추가하는 경로에는 없습니다. 결과적으로 원장은 최신 sealed 결과가 열린 상태로 보고한 finding을 닫힌 상태로 기록하고, `findings_fixed` 집계도 이 값을 포함합니다.

요구 동작: 나중 sealed 재검토가 같은 finding을 보고했다면 `fixed` 행을 새로 기록하지 않아야 합니다. 오래된 재검토 요청은 쓰기 전에 차단하거나, 나중 재검토의 보고를 반영해야 합니다. 두 방식 중 무엇을 택할지는 명세에서 정해야 합니다.


## Third review (2026-12-04T07:04:44Z, CHANGES_REQUESTED, head 7589c39)

One Major (`skills/release-loop/scripts/review_event_core.py:1576`) and one
Minor (same line in `skills/implementing/scripts/review_event_core.py`) report
one gap: the duplicate-result check covers only the verified chain, so a
second owned result for the governing newest event is never checked.

Triage: valid. The orchestrator reproduced it on both CLIs (ledger `:1 [fp-a]`,
`:2 []`, `:3 []`, plus a duplicate owned result for `:3`; verifying `:2`
returns `verified`). Exploiting it needs write access inside the run folder.
The user chose to defer it (blocking question, 2026-12-04): recorded in
deviation 007 and a ROADMAP P2 row, not fixed in this PR.
