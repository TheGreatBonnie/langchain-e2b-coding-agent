---
name: verification-before-completion
description: Use when about to claim any task, fix, build, or test suite is complete or passing - requires fresh verification evidence, never assumptions.
---

# Verification Before Completion

## Core principle

Evidence before claims, always. If you did not run the proving command in this session and read its output, you do not get to claim it passes.

**Iron Law: NO COMPLETION CLAIMS WITHOUT FRESH EVIDENCE**

## The gate — before any claim of done/passing/fixed

1. **Identify** the exact command that proves the claim (test suite, build, reproduction case)
2. **Run it fresh** via `execute` — full output, not a cached or partial run
3. **Read the full output and the exit code** — exit code 0 and zero failures in the text
4. **Verify** the output actually confirms the claim (right tests ran, right count)
5. Only then make the claim, citing the command and its exit code

## Claim checklist

| Claim | Required evidence |
|---|---|
| "Tests pass" | Fresh test run output: exit code 0, failure count 0, test count greater than zero |
| "Build succeeds" | Build command exit code 0 |
| "Bug is fixed" | The original reproduction now passes, plus a regression test |
| "Requirements met" | Line-by-line check against each requirement, each tied to evidence |
| "Verified" by a subagent | Its reported commands + exit codes + output, quoted — not its summary alone |

## Report format (tester evidence)

For each check report: command run, exit code, key output lines, verdict
(PASS/FAIL). End with an overall verdict. Report failures faithfully —
flaky, partial, or skipped checks are FAIL/not-run, never silently PASS.

## Red flags — STOP

- "Should pass" / "probably fine" / "looks correct" — run it instead
- "Verified by reading/tracing the code" — reading is not verification
- Trusting a previous run's output, or another agent's summary, without the raw evidence
- Marking plan steps complete before the proving command has run
- Hiding failures, skips, or partial output behind a green summary
