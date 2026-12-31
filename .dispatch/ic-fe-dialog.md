# Task brief — Frontend: interactive challenge dialog + entry card

Read `/root/Maieutor/.dispatch/ic-contract.md` first. It defines the API, JSON shapes, and answer formats. Do not edit any existing files; the controller will wire your entry card into TodayPage and LessonPage.

## Goal

Create the frontend for the chapter-based 3-minute interactive challenge:

1. Typed API client for the 3 challenge endpoints.
2. `InteractiveChallengeDialog` with 5 mobile-first question types, immediate feedback, one hint/retry, and a summary screen.
3. `ChallengeEntryCard` that opens the dialog.

## Allowed files (create only)

- `frontend/src/services/interactiveChallengeApi.ts`
- `frontend/src/features/learning/InteractiveChallengeDialog.tsx`
- `frontend/src/features/learning/InteractiveChallenge.module.css`
- `frontend/src/features/learning/ChallengeEntryCard.tsx`
- `frontend/src/features/learning/ChallengeEntryCard.module.css`
- `frontend/src/features/learning/InteractiveChallengeDialog.test.tsx`
- `frontend/src/features/learning/ChallengeEntryCard.test.tsx`

Do not edit `TodayPage.tsx`, `LessonPage.tsx`, `package.json`, i18n files, `ChapterQuizDialog.tsx`, shared styles, or backend files. Do not run git write commands or docker. Do not add npm dependencies (no drag-and-drop library).

## Read first

- `frontend/src/services/chapterQuizApi.ts` and `frontend/src/services/apiClient.ts` (use `apiFetch` and its error class).
- `frontend/src/features/learning/ChapterQuizDialog.tsx` (Dialog/Button/Notice usage, polling, localStorage, bilingual strings via `getLocale() === 'en-US'`).
- `frontend/src/features/lesson/lesson.module.css` and `frontend/src/features/today/today.module.css` (theme CSS variables).

## API client

Implement and export types from the contract: `ChallengeAttempt`, `ChallengeQuestion`, `ChallengeResult`, `ChallengeSummary`, `ChallengeAnswerResponse`, `ChallengeQuestionType`.

```ts
startInteractiveChallenge(chapterId: number, attemptId: string, studySessionId?: number | null): Promise<ChallengeAttempt>
getInteractiveChallenge(challengeId: number): Promise<ChallengeAttempt>
answerInteractiveChallenge(challengeId: number, index: number, answer: string): Promise<ChallengeAnswerResponse>
```

- Start: `POST /api/quiz/chapters/{chapterId}/challenge` with `{attempt_id, study_session_id: studySessionId ?? null}`. On HTTP 503, parse the response body as `ChallengeAttempt` and return it (status `generation_failed`); if parsing fails, rethrow.
- Get: `GET /api/quiz/challenges/{challengeId}`.
- Answer: `POST /api/quiz/challenges/{challengeId}/answer` with `{index, answer}`.

## Dialog

Export props exactly:

```ts
export interface InteractiveChallengeDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  chapterId: number
  chapterTitle?: string | null
  studySessionId?: number | null
}
```

Named export `InteractiveChallengeDialog`.

### Loading and persistence

- On open, read a per-chapter/current-user localStorage entry `{attemptId, challengeId}`. Look at `ChapterQuizDialog.tsx` for user-scoped storage; if a user id is not readily available, chapter-scoped storage is acceptable.
- If stored `challengeId` exists, call `getInteractiveChallenge`. If it returns 404 or status `completed`, start a fresh attempt with a new UUID. If it is `ready`, `generating`, or `generation_failed`, resume it.
- If no stored attempt, start a new attempt using a new `uuid` (e.g. `crypto.randomUUID()`) and store the attempt id/challenge id.
- Show a loading panel "正在准备 5 道互动题…" / "Preparing 5 interactive questions…".
- If the returned attempt has `status: "generating"`, poll `getInteractiveChallenge` every 2 seconds; stop polling when the attempt reaches `ready`/`generation_failed` or the dialog closes/unmounts.
- If `status: "generation_failed"`, show an error card and a "再试一次 / Try again" button that calls `startInteractiveChallenge` again with the same attempt UUID.
- On close, stop polling/timers; never auto-submit.

### Header and question flow

- Header: "3 分钟挑战 / 3-Minute Challenge", chapter title if available, progress `answered / total` or `currentIndex + 1 / 5`, and a small "约 3 分钟" badge. Do not add a countdown timer.
- Show exactly one question at a time, using `attempt.questions[currentIndex]`:
  1. `single_choice`: four option buttons; one selected; submit disabled until selected; send the selected option index as a string (e.g. `"2"`).
  2. `fill_blank`: show `payload.sentence` with the `____` clearly marked, plus a text input; send the raw string.
  3. `ordering`: show `payload.items` in its given (already shuffled) order. Tapping an item appends it to the chosen sequence and shows a number badge; tapping a selected item removes it. Provide a "重置 / Reset" control. Submit when all items are selected. Send `JSON.stringify(selectedDisplayIndexes)`.
  4. `matching`: show two columns: `payload.left` and `payload.right` (the right side is already shuffled). Tap a left item, then a right item to pair them; display pairing numbers/colors; tapping a paired item can clear/reassign. Submit when all pairs are set. Send `JSON.stringify({ "0": rightIndex, "1": rightIndex, ... })` with string keys for every left index.
  5. `spot_error`: render `payload.sentences` as selectable sentence buttons/paragraphs; select one; send its index as a string.
- Submit calls `answerInteractiveChallenge`. Disable while pending. On error, show an inline `Notice` with retry guidance; do not lose the current answer.

### Feedback and retry

- If the returned result has `completed: false`: show the hint in a highlighted box, reset that question's input/selection, and allow one retry. Do not advance yet.
- If `completed: true`: show correct/incorrect badge, explanation, reference answer (when present), and source quote in a blockquote (when present). Show a primary "下一题 / Next" button to advance. On the final question, show the summary after this feedback.
- If resuming a partially answered attempt (`results` exist), start at the first question whose `state !== "completed"`. For earlier completed questions, do not re-answer them. If all five are completed, show the summary.
- If a question is in `state: "retry"` on resume, show its hint and allow the retry.
- Keep one clear primary action per screen. Buttons must be real `<button>` elements (not clickable divs), with `aria-pressed` or accessible names where helpful. The layout must fit 390px wide screens.

### Summary

- Show score, "答对 X / 5", mastery before → after only when both numbers are non-null (use `MasteryDelta` if convenient; otherwise a simple text/arrow), and the count of wrong questions from `Object.keys(summary.wrong_question_ids ?? {}).length`.
- Primary button "再来一轮 / Try another round" starts a fresh attempt with a new UUID and clears storage; secondary "完成 / Done" closes the dialog (`onOpenChange(false)`).

### Theme

Use existing `Dialog`, `Button`, `Notice` (and input primitives if present) from `../../ui`; inspect their props first. Use your own CSS module. It must be readable on a light-themed Android phone (the user's primary test device) and in dark theme. Give buttons explicit background and text colors; do not rely on inherited transparent text or default-dark panels.

## Entry card

Export props exactly:

```ts
export interface ChallengeEntryCardProps {
  chapterId: number | null | undefined
  chapterTitle?: string | null
  studySessionId?: number | null
  variant?: 'today' | 'lesson'
}
```

- Return `null` when `!chapterId`.
- Render a compact card: eyebrow "3 分钟挑战 / 3-MINUTE CHALLENGE", title "读完不如做会 / Read less, do more", body "5 道互动题 · 选择 / 填空 / 排序 / 配对 / 挑错，约 3 分钟" (English counterpart), and a primary button "开始挑战 / Start challenge". Use `variant` only for minor sizing/frame differences. Keep it clean and consistent with the Today/Lesson cards.
- Own an `open` state and lazily load the dialog:
  `const Dialog = lazy(() => import('./InteractiveChallengeDialog').then(m => ({ default: m.InteractiveChallengeDialog })))`
  wrapped in `<Suspense fallback={null}>`, rendering the dialog only when open. This keeps the dialog out of the initial page chunk.
- Use your own CSS module with explicit surface/text colors that work in light and dark themes at 390px.

## Tests (vitest + testing-library)

Mock `interactiveChallengeApi`; use fixtures matching the contract. Cover:
- Dialog loading → first question; wrong first answer shows hint and allows retry; second correct answer shows feedback; advancing reaches summary.
- Each question type sends the exact answer string format required by the contract.
- Completion summary shows score/correct count and "再来一轮" starts a new attempt.
- Generation failure shows the retry button and retries with the same attempt UUID.
- Entry card renders the button, opens the lazily loaded dialog, forwards props, and returns null when `chapterId` is missing.

## Verification (must actually run; report exact output)

From `/root/Maieutor/frontend`:

```bash
npx tsc --noEmit
npm run lint
npx vitest run src/features/learning/InteractiveChallengeDialog.test.tsx src/features/learning/ChallengeEntryCard.test.tsx
```

Report the files created, the commands run, and exact pass/fail counts. Do not claim green without output. Do not run commits.
