# Final audit, 2026-12-22 (commit 255980d)

Method: live tests on the running app (desktop 1280, phone 375, light and dark), 18 everyday questions, load and
security probes, dependency audits, and two independent read-only code reviews. "R" = reproduced, "C" = confirmed in code.
**Status: all high and medium items are fixed** (same day, S-2026-12-22h; tests in `tests/test_audit_regressions.py`,
`tests/test_dates_and_amendments.py`). Low items: fixed except the two listed under "Left as is".

## High
| # | Area | Problem | Where | |
|---|---|---|---|---|
| 1 | Feature | Amendment comparison never shows the new wording ("After" stops at "inserted in lieu thereof:"); the Section 3 row shows Section 6's text | `src/temporal/amendment_engine.py`, `/api/amendments/doc_02` | R |
| 2 | Reliability | After an outage, one 400/401/403 or cancelled trial call leaves the circuit breaker stuck: the provider is never tried again until restart | `src/rag/nvidia_provider.py`, `src/rag/resilience.py` | R |
| 3 | Security | Answer-cache key joins document ids with commas and ids are not validated: a crafted id list can store a wrong answer for another visitor's question | `src/api/server.py` `_query_cache_key` | R |
| 4 | UX | A second reformat (Table, then Summary) loses the original question and answers about something else | `frontend/src/App.jsx` `previous_query` | R |
| 5 | UX | Greetings, thanks, "What can you do?", "How many contracts are loaded?" and off-topic questions get "I could not verify an answer against the contract text" | routing / executor | R |

## Medium
| # | Area | Problem | |
|---|---|---|---|
| 6 | Security | With `CONTRACTLENS_ANON_ROLE=admin` (the local launch setting) any website can clear the corpus with a plain POST; restore undoes it | R |
| 7 | Security | Upload bodies are read in full before the admin check (disk filling) | R by reviewer |
| 8 | Security | Withheld answers and raw provider error text are still inside the API response (trace, `llm_error`) | R by reviewer |
| 9 | Security | Vite 8.3.0 has known critical dev-server issues, source-map-js one high; dev only, server listens on localhost only; shipped packages have none | R |
| 10 | Performance | Quadratic party regex: 6,000 characters 1.35 s, 24,000 about 29 s (runs on upload and startup) | R |
| 11 | Performance | Saving answers re-writes the whole file on the event loop (about 1 s now, 2 s at the cap); each answer is about 0.5 MB with its trace | R by reviewer |
| 12 | Performance | An upload blocks all new questions until it finishes | R by reviewer |
| 13 | Answers | CSV repair pushes extra commas into the last column: `$2,000,000` becomes `$2` and `"000, 000, 7"` | R |
| 14 | Answers | Comparison ignores a single selected contract, and "X with other contracts" compares all | R by reviewer |
| 15 | Answers | Misspelled contract names ("guidhouse") are not matched; "What about Guidehouse?" drops the topic; "Which contracts renew automatically?" says nine without naming them; a false premise (New York law for Sun) is not corrected | R |
| 16 | UX | Phones: Compare versions is hidden and the theme button is cut off | R |
| 17 | UX | A failed contract load spins forever with no retry | C |
| 18 | UX | Questions containing "change", "diff" or "amend" can attach an unrelated amendment card | C |
| 19 | UX | API down looks like an empty workspace; "Retrying automatically" is not true for most errors | C |
| 20 | UX | A finished answer moves the Documents viewer away from what is being read; a failed Compare keeps the previous diff | C |
| 21 | Data | Local document ids can be reused after deletes, so old citations can open the wrong contract; a deleted upload's text stays in `answers.json` | C / R by reviewer |
| 22 | Accessibility | Answers are not announced to screen readers; source panel and contract picker lack focus handling and Escape; reduced motion only partly honoured | C |
| 23 | Accessibility | Low contrast: faint text 2.8-3.2:1, white on the gradient button 1.8-3.7:1 (4.5 needed) | computed by reviewer |

## Low
Unbounded `document_ids`; softened claims without a citation; time budget is per read, not total; "reading" shown raw in the
status line; landing copy ("every answer carries citations", OCR, "dated milestones") promises slightly too much; stop and
new-chat races; chat history stays in the browser after a contract is removed; `server.py` is 1,336 lines.

## Left as is
- `src/api/server.py` is still one long file (no effect on users).
- Other browsers keep their own saved chat after a contract is removed; only the browser that removes it cleans up.

## Sound
CI green on both pushed commits; 533 backend and 16 frontend tests; build OK; no vulnerable shipped packages; no secrets in
git history; admin endpoints protected by default; path traversal, malformed input and fake PDFs rejected; no cross-site
scripting or SSRF path found; security headers present; busy limit works (8 at once: 4 answered in 7-8 s, 4 told to retry);
pages load in under 50 ms; light mode, Documents and Portfolio work; prompt-injection attempt gave nothing away.
