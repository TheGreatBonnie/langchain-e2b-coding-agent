---
name: test-driven-development
description: Use when implementing any feature or bugfix - write the failing test first, watch it fail, then write minimal code to pass.
---

# Test-Driven Development

## Core principle

Write the test first. Watch it fail. Write minimal code to pass.

**Iron Law: NO PRODUCTION CODE WITHOUT A FAILING TEST FIRST**

If you wrote code before the test, delete it and start over from the test.

## Red-Green-Refactor in the sandbox

### RED — write one failing test

- One behavior, clear name, asserts real behavior (not mock behavior)
- For bugfixes: the test must reproduce the bug
- Name the production change that would make this test fail — if you can't, the test is wrong

### Verify RED — run it and watch it fail

- Run the single test via `execute` (e.g. `pytest path/test_x.py::test_y -q`)
- Confirm it fails for the expected reason (missing feature/behavior), not a typo or import error
- If it passes immediately, you are testing existing behavior — fix the test

### GREEN — minimal code

- Simplest change that makes the test pass; no extra features, no speculative generality
- Run the test again via `execute`: it passes
- Run the related suite: nothing else broke

### REFACTOR — only when green

- Remove duplication, improve names, simplify — while keeping every test green after each small step
- Re-run the suite after refactoring

## Good tests

- Minimal: one thing per test ("and" in the name usually means split it)
- Clear names describing the behavior and failure it catches
- Real code paths; mocks only at true system boundaries

## Red flags — STOP, you are rationalizing

- "I'll add tests after" — tests written after pass immediately and prove nothing
- "Verified by reading/tracing" — reading is not evidence; run it
- "Too simple to test" — simple things break silently
- "Manual check is enough" — manual checks are not repeatable evidence
- Test passes on first run — wrong test or already-implemented behavior

## When stuck

- Test hard = design unclear: simplify the interface until the test is writable
- Don't know how to test: write the wished-for API assertion first, then design to it
