---
name: systematic-debugging
description: Use when any bug, test failure, or unexpected behavior occurs - find root cause with evidence before proposing fixes.
---

# Systematic Debugging

## Core principle

ALWAYS find the root cause before attempting fixes. Symptom fixes waste time and mask real problems.

**Iron Law: NO FIXES WITHOUT REPRODUCTION EVIDENCE FIRST**

## Phase 1: Reproduce and gather evidence

- Reproduce the failure with the smallest exact command or input you can
- Record the command, its exit code, and the full relevant output (not a summary)
- Read the actual error text and stack trace before theorizing
- Narrow it: minimal input that still fails

## Phase 2: Isolate

- Identify the component/function the evidence points to — read it before changing it
- Check what changed most recently around that area
- Change ONE variable at a time when probing

## Phase 3: Hypothesize and test

- State a single specific hypothesis: "X causes Y because Z"
- Design the smallest experiment that confirms or refutes it (a command via `execute`, a focused test, temporary print)
- If the evidence refutes it, form a new hypothesis from the new evidence — do not stack guesses

## Phase 4: Fix at root cause and verify

- Fix the cause, not the symptom
- Re-run the minimal reproduction: it must now pass
- Run the related test suite; add a regression test that would have caught this bug
- Re-read your change end-to-end before reporting

## Report format

Return: minimal reproduction (command + exit code), evidence gathered, root cause,
suggested fix location. You diagnose — the main agent applies fixes.

## Red flags — STOP and return to Phase 1

- "Quick fix now, understand later"
- Changing several things at once
- Editing code you have not read
- Three failed fix attempts: stop guessing, escalate with the evidence summary instead of a fourth shotgun change
- Claiming a cause without a command or output that proves it
