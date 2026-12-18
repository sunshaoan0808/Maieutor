# 3-Minute Interactive Challenge — Shared Contract (MVP)

Repo: `/root/Maieutor`. UI is Chinese-first; use English strings when `getLocale() === 'en-US'`.

## Product slice

A chapter-based **5-question interactive challenge** that takes about 3 minutes. One question per screen, immediate feedback, one retry with a hint, then explanation + source quote. At the end: score, mastery delta, and wrong questions are written into the existing wrong-question book and review schedule. Reuses the existing `ChapterQuizAttempt` table and the existing wrong-question / review / mastery machinery. No database migration.

Question order is fixed:

| index | type | payload (sent to frontend) | answer format sent by frontend |
|---|---|---|---|
| 0 | `single_choice` | `{"options": [4 distinct strings]}` | option index as a string, e.g. `"2"` |
| 1 | `fill_blank` | `{"sentence": "text with ____ blank"}` | raw text, e.g. `"梯度下降"` |
| 2 | `ordering` | `{"items": [3-5 distinct strings in SHUFFLED display order]}` | JSON array string of **display indexes** in the user's chosen order, e.g. `"[2,0,3,1]"` |
| 3 | `matching` | `{"left": [3-4 distinct strings], "right": [3-4 distinct strings in SHUFFLED display order]}` | JSON object string mapping left index -> right display index, e.g. `'{"0":2,"1":0,"2":3,"3":1}'` |
| 4 | `spot_error` | `{"sentences": [4-5 distinct strings]}` with exactly one wrong sentence | sentence index as a string, e.g. `"3"` |

## HTTP API (all under existing `/api/quiz` router prefix)

### 1. Start or resume a challenge

`POST /api/quiz/chapters/{chapter_id}/challenge`

Request body:
```json
{"attempt_id": "client-generated-uuid", "study_session_id": null}
```

- If `attempt_id` is new: create a `ChapterQuizAttempt` row with `source_json["mode"] = "challenge"`, generate the 5 questions, save them, and return `ChallengeAttempt` with `status: "ready"`.
- If the row already exists for this user: verify `mode == "challenge"` and chapter/session match (else 409) and return its serialized state. If it is `generation_failed`, regenerate using the same row. If it is `generating`, return its current state.
- If generation fails after allowed retries: persist a `generation_failed` attempt and return HTTP 503 with the same `ChallengeAttempt` JSON shape (`error_code: "generation_unavailable"`). Frontend handles this as a normal "retry later" state.
- `attempt_id` must be a UUID string; `study_session_id` optional int.

### 2. Read a challenge state

`GET /api/quiz/challenges/{challenge_id}`

`challenge_id` is the integer DB row id. Must belong to the current user; else 404. If the row is not `mode == "challenge"`, return 404.

### 3. Answer one question

`POST /api/quiz/challenges/{challenge_id}/answer`

Request body:
```json
{"index": 0, "answer": "2"}
```

Response 200:
```json
{"feedback": { ...ChallengeResult... }, "attempt": { ...ChallengeAttempt... }}
```

Semantics:

- Only questions in `state: "unanswered"` or `state: "retry"` can be answered.
- First wrong answer: no final grade yet. Save attempt 1, return `feedback` with `completed: false, retry_allowed: true, hint: "..."`; do NOT return explanation/reference answer/source quote yet. Question state becomes `"retry"`.
- Second answer on that question:
  - wrong again -> question completed with `correct: false, score: 0`, include `explanation`, `reference_answer`, `source_quote`; error final.
  - correct on second try -> completed with `correct: true, score: 60`; include explanation/reference/source quote.
- First-try correct -> completed with `correct: true, score: 100`; include explanation/reference/source quote.
- Idempotency: a repeated identical answer on a retry-pending question returns the existing hint response without consuming the retry; a repeated identical answer on a completed question returns the current result without re-grading; a different answer on a completed question returns 409.
- Invalid answer format for the question type -> 422; do not change saved state.
- When all 5 questions are completed, finalize in the same request: compute summary, persist wrong questions/review/evidence/mastery, set status `"completed"`, and return the updated full attempt.
- Before finalization `status` is `"ready"`.

## JSON shapes

### ChallengeAttempt

```json
{
  "id": 12,
  "attempt_id": "uuid",
  "chapter_id": 59,
  "chapter_title": "章节标题",
  "study_session_id": null,
  "status": "ready",
  "error_code": null,
  "questions": [
    {
      "index": 0,
      "type": "single_choice",
      "prompt": "题干",
      "payload": {"options": ["A", "B", "C", "D"]},
      "state": "unanswered",
      "attempts": 0
    },
    {
      "index": 1,
      "type": "fill_blank",
      "prompt": "题干",
      "payload": {"sentence": "____ 是……"},
      "state": "unanswered",
      "attempts": 0
    },
    {
      "index": 2,
      "type": "ordering",
      "prompt": "题干",
      "payload": {"items": ["步骤B", "步骤A", "步骤C"]},
      "state": "unanswered",
      "attempts": 0
    },
    {
      "index": 3,
      "type": "matching",
      "prompt": "题干",
      "payload": {"left": ["L0", "L1", "L2"], "right": ["R2", "R0", "R1"]},
      "state": "unanswered",
      "attempts": 0
    },
    {
      "index": 4,
      "type": "spot_error",
      "prompt": "题干",
      "payload": {"sentences": ["句0", "句1", "句2", "句3"]},
      "state": "unanswered",
      "attempts": 0
    }
  ],
  "results": [
    {
      "index": 0,
      "attempts": 1,
      "completed": false,
      "correct": null,
      "score": null,
      "hint": "提示",
      "user_answer": null,
      "reference_answer": null,
      "explanation": null,
      "source_quote": null,
      "concept_id": null,
      "wrong_question_id": null
    }
  ],
  "progress": {"answered": 0, "total": 5},
  "summary": null
}
```

- `questions` are always present when `status` is `ready` or `completed`; empty when `status` is `generating` or `generation_failed`.
- `payload` contains only display data. **Never leak** `correct_index`, `accepted_answers`, `steps`, `pairs`, `wrong_index`, `correct_order`, `correct_map`, `explanation`, `hint` (unless in a retry result), or `source_quote` in `questions`.
- `results` contains one entry per attempted question, sorted by index. `state` on questions is derived: no result -> `"unanswered"`; result `completed: false` -> `"retry"`; result `completed: true` -> `"completed"`. `attempts` on question = result attempts (0 if none).
- `results[].wrong_question_id` is filled on finalization for incorrect completed questions; `null` otherwise.
- `progress.answered` = number of results with `completed: true`.
- `summary` is non-null only when `status === "completed"`.

### ChallengeResult (also the `feedback` object)

```json
{
  "index": 0,
  "attempts": 2,
  "completed": true,
  "correct": true,
  "score": 60,
  "hint": "提示",
  "user_answer": "2",
  "reference_answer": "正确选项文本",
  "explanation": "解析",
  "source_quote": "原文摘录",
  "concept_id": 5,
  "wrong_question_id": null
}
```

For retry-pending results: `completed: false`, `correct: null`, `score: null`, `hint` non-empty, `user_answer/reference_answer/explanation/source_quote/concept_id/wrong_question_id` null.

### Summary (only when completed)

```json
{
  "score": 84.0,
  "correct_count": 4,
  "total": 5,
  "mastery_before": 55.0,
  "mastery_after": 61.0,
  "mastery_reason": "mastery.reason",
  "mastery": {"...": "same ChapterMasteryRead shape as existing chapter_quiz serialize"},
  "next_review_at": "2026-12-17T06:00:00+08:00",
  "wrong_question_ids": {"2": 123}
}
```

- `score` = average of 5 question scores, rounded to 1 decimal (`100` first-try correct, `60` second-try correct, `0` final wrong; unanswered should not happen on finalization; if it does, treat as 0/bug).
- `correct_count` = count of completed results with `correct: true` (a 60-score level still counts).
- Mastery comparison: only set `mastery_before` / `mastery_after` when both estimates are non-null and `model_version` matches; else both null. `mastery` is always the after-state.
- `next_review_at` mirrors existing chapter quiz serialization (`None` if no schedule).
- `wrong_question_ids` maps string question index -> newly created `Question.id` for final incorrect items.
- Persist the summary in `grade_json["summary"]` so GET returns it.

### Answer format details / grading

- `single_choice`: parse integer option index; valid if 0..len(options)-1; compare to generated `correct_index`. Reference answer = that option's text.
- `fill_blank`: trim/collapse whitespace, casefold; compare against generated `accepted_answers` (1-3 acceptable strings). Reference answer = `accepted_answers[0]`.
- `ordering`: parse JSON array of ints; must be a permutation of 0..n-1; compare to server `correct_order`. Reference answer = `" → ".join(correct_steps)`.
- `matching`: parse JSON object with all left indexes as keys and a permutation of all right indexes as values; compare to server `correct_map`. Reference answer = readable `"left → right"` pairs joined with `"; "`.
- `spot_error`: parse integer sentence index; compare to generated `wrong_index`. Reference answer = that wrong sentence.
- Shuffle `ordering` and `matching.right` deterministically (seeded from attempt_id + question index) and ensure the displayed order is not already the correct order (rotate or swap if needed). Server stores the hidden mappings; display payload only carries shuffled items.

## AI generation & validation

Create `backend/app/services/chapter_challenge_ai.py` with Pydantic models for the raw generated payload and a provider prompt. It must:

- Generate exactly 5 questions in the fixed order above (one of each type), in the user's language (`language_instruction(await user_locale(db, uid))`).
- For each question: `prompt`, `hint`, `explanation`, `source_quote`, optional `concept_id` (must be from chapter concepts), and type-specific fields: `options` + `correct_index`; `sentence` containing `____` + `accepted_answers`; `steps` (correct order); `pairs` (correct pairs); `sentences` + `wrong_index`.
- Every `source_quote` must be an exact substring of the supplied chapter content after collapsing whitespace (case-insensitive for ASCII). Do not accept paraphrases.
- If `focus_concepts` are passed (weak concepts from `quiz_followup` or similar), at least one question must target one of them; if `avoid_questions` are passed, avoid repeating the same prompt text.
- Use `AIProviderFactory.create_provider` and the existing prompt style/wrapping helpers in `chapter_quiz_ai.py` (read it first). Validate generated output strictly: unique types/order, non-empty, lengths, options distinct, indexes in range, `sentence` has `____`, steps 3-5 distinct, 3-4 unique matching pairs, 4-5 sentences with exactly one wrong, quote grounded, concept ids valid. On parse/validation failure you may retry the provider **at most once**; if still invalid raise a clear error that the service turns into `generation_failed` (503).
- Keep prompt wording strict about outputting valid JSON only; no markdown fences. Reuse `parse_json` if helpful.

## Reuse existing machinery (backend service)

Create `backend/app/services/chapter_challenge_service.py`; reuse existing tables/helpers, no migration:

- `ChapterQuizAttempt` (`source_json["mode"] = "challenge"`, `attempt_id` UUID column unique per user, `questions_json`, `answers_json`, `grade_json`, `status`, `error_code`, `attempts`, lease/owner fields). Follow `chapter_quiz_service.py` patterns for leases, idempotency, ownership, and retryable provider errors.
- `Question` / `WrongQuestion` / `ReviewSchedule` on finalization for final-incorrect items only. Set `Question.question_type` to the challenge type (`single_choice`/`fill_blank`/`ordering`/`matching`/`spot_error` — all fit existing String(20)); use the readable `reference_answer` as answer, `explanation`, prompt as content; `options` for single-choice options if useful. Reuse the same wrong-question scheduling fields (`WrongQuestion`, `ReviewSchedule`, next review at 06:00 CST next day; call auto-tag helper like `add_wrong_answers` does if available).
- Learning event + evidence: call `record_learning_event` with `source="chapter_quiz"`, dedupe key derived from challenge attempt id (e.g. `chapter-challenge:{attempt_id}`), and `record_evidence` per attempted concept (aggregate per-concept average score/100; `source_type="chapter_quiz"`, rubric version `chapter-challenge-v1`, reliability 0.6, payload includes `mode: "challenge"`). Use existing mastery functions to compute before/after and `next_review_at` the same way as legacy quiz finalization. Keep legacy behavior unchanged.
- **Legacy compatibility:** existing `GET /api/quiz/chapters/{chapter_id}/latest` must ignore challenge attempts (otherwise legacy 本课自测 tries to serialize a challenge row and may break). Filter in Python after fetching recent rows if needed (e.g. limit 50 ordered by id desc and pick first row whose `source_json.get("mode") != "challenge"`). Also challenge functions must reject legacy rows (`mode != challenge`). Do not alter legacy start/grade semantics otherwise.

## Existing code anchors

- `backend/app/routers/chapter_quiz.py` — existing routes; add challenge routes here (no `main.py` edit needed).
- `backend/app/services/chapter_quiz_service.py` — lifecycle, serializers, wrong-question persistence, mastery/evidence patterns; import helpers where useful.
- `backend/app/services/chapter_quiz_ai.py` — provider setup, prompt style, `parse_json` usage.
- `backend/tests/test_chapter_quiz.py` — fixtures and mock-provider test patterns.
- `backend/app/models/chapter_quiz.py` — no schema change needed; confirm status/field lengths.
