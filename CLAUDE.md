# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

> Adopted from
> [multica-ai/andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills)
> on 2026-11-28 to govern validation, testing, and functional-verification
> work on this repository.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

## Project-specific addenda

For this repository (**Indian Stock Research Assistant**), these principles translate as:

- **Think Before Coding** — before adding a new stage (Prompt 2 search/Q&A, Prompt 3 API/UI/Docker), state which of the spec's acceptance checks the change targets. Do not silently expand scope beyond the active prompt.
- **Simplicity First** — no new framework (LangChain, LangGraph, FastAPI, Chroma, Docker) until the prompt stage that introduces it. One-off code lives in one file.
- **Surgical Changes** — `src/ingest.py`, `src/extract.py`, `src/validate.py`, `src/ratios.py`, `src/store.py`, `src/cli.py`, `src/llm.py` and `src/models.py` are stable module boundaries; rename only with a reason.
- **Goal-Driven Execution** — for every change that affects the pipeline:
  1. Name the stage prompt's acceptance check it targets.
  2. Write or extend a test (mocking `src.llm`; no real LLM in tests).
  3. Run `PYTHONPATH=. pytest` — all green before the change is considered done.
  4. Run `python -m src.cli run-all` on the empty raw dir — must not crash.
