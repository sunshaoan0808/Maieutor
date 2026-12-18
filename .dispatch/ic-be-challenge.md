# Task brief — Backend: 3-minute interactive challenge

Read `/root/Maieutor/.dispatch/ic-contract.md` first. It is the authoritative API, JSON shape, answer format, generation-validation and compatibility contract shared with the frontend slice.

## Goal

Implement the backend for a chapter-based **5-question interactive challenge** (single_choice, fill_blank, ordering, matching, spot_error), with immediate per-answer feedback, one hint/retry, deterministic objective grading, and final results written into the existing wrong-question book + review schedule + mastery/evidence. Reuse `ChapterQuizAttempt` with `source_json["mode"] = "challenge"`; **no database migration**.

## Allowed files (do not edit anything else)

- Create `backend/app/services/chapter_challenge_ai.py`
- Create `backend/app/services/chapter_challenge_service.py`
- Modify `backend/app/routers/chapter_quiz.py`
- Create `backend/tests/test_chapter_challenge.py`

Do not modify models, migrations, `main.py`, existing service files, frontend files, `.env*`, or database files. Do not run `docker`. Do not run `git commit`/`push`/`reset`/`checkout`/`stash`; git read-only commands are fine. No new dependencies.

## Implementation requirements

1. **Generation (`chapter_challenge_ai.py`)** — Pydantic schema + prompt + provider call; exactly 5 questions in fixed order; strict validation as in contract (4 distinct options, `____` fill blank with 1-3 accepted answers, 3-5 ordering steps, 3-4 matching pairs with unique left/right, 4-5 spot-error sentences, source_quote exact substring of chapter content after whitespace normalization, concept ids valid, focus_concepts coverage when supplied, avoid repeating `avoid_questions`). Read `chapter_quiz_ai.py` and mirror its provider/prompt/locale/parse patterns. At most one extra provider call on parse/validation failure; then raise a clear error.
2. **Service (`chapter_challenge_service.py`)** — start/resume (idempotent by `attempt_id`), GET, answer, deterministic grading, state machine, serialization exactly matching contract, 503 generation_failed attempt persistence, lease/owner behavior modeled after `chapter_quiz_service.py`, finalization at 5/5. Hide all answer/explanation/hint/source data from `questions` payloads. Store hidden server data in `questions_json`; store per-question retry/completed records in `answers_json`; store summary in `grade_json["summary"]`. Use deterministic shuffle for ordering (`steps` -> display items / `correct_order`) and matching (`pairs` -> left / shuffled right / `correct_map`), ensuring display order is not trivially correct. Handle idempotent repeated answers as specified.
3. **Finalization** — only final-incorrect completed items create wrong questions; write `Question` (type set to the challenge type, content=prompt, answer=reference_answer, explanation, options for single_choice), `WrongQuestion`, `ReviewSchedule` next review at 06:00 CST next day; reuse `_next_review_at` or equivalent and call auto-tag helper if available. Record one learning event (dedupe `chapter-challenge:{attempt_id}`, `source="chapter_quiz"`, payload includes mode/score) and per-concept evidence with average score/100, rubric `chapter-challenge-v1`, reliability 0.6, source_type `chapter_quiz`. Compute mastery before/after using existing mastery function and include `summary.mastery`, `mastery_before/after` (only comparable when model_version same and non-null), `mastery_reason`, `next_review_at`, `wrong_question_ids`. Follow existing chapter-quiz finalization semantics where applicable.
4. **Routes (`chapter_quiz.py`)** — add exactly:
   - `POST /api/quiz/chapters/{chapter_id}/challenge`
   - `GET /api/quiz/challenges/{challenge_id}`
   - `POST /api/quiz/challenges/{challenge_id}/answer`
   Request/response shape and status codes per contract. Add helper request models in this router if needed. Start returns 503 with the persisted attempt JSON on generation failure.
5. **Legacy compatibility** — `GET /api/quiz/chapters/{chapter_id}/latest` must skip rows where `source_json.get("mode") == "challenge"` (fetch recent rows and filter in Python; do not break existing tests). Challenge routes must reject legacy attempts and wrong-owner/chapter access (404/409 per contract). Do not change legacy start/submit/latest response semantics for normal quiz rows.
6. **Tests (`backend/tests/test_chapter_challenge.py`)** — use existing chapter-quiz test fixtures/mocks (read `backend/tests/test_chapter_quiz.py`). Use a fake provider returning valid structured JSON; cover:
   - start/resume idempotency, 5 types/order, answer fields hidden, deterministic shuffled payloads, no answer leakage;
   - one question flow: first wrong -> hint + retry state, idempotent repeat, second wrong -> explanation + completed 0; first-try correct 100; second-try correct 60; invalid answer format 422;
   - full 5-question completion: summary score/correct_count/mastery/next_review, wrong Question + WrongQuestion + ReviewSchedule for final-wrong items only, event/evidence recorded; all-correct case has no wrong question;
   - generation failure -> 503 + persisted generation_failed attempt; invalid generated output rejected; focus/avoid validation;
   - ownership 404 and legacy latest skips challenge rows.
   Keep tests deterministic and fast (unit tests, no network).

## Verification (must actually run; report exact output)

From `/root/Maieutor/backend`:
```
/root/.venvs/maieutor-m1/bin/python -m pytest -q tests/test_chapter_challenge.py tests/test_chapter_quiz.py
```
(`/root/.venvs/maieutor-m1/bin/python` is the project venv; verify exact path before use.) Report: files changed, test command, passed/failed counts, any unresolved issue. Do not claim green without showing counts. No commits.
