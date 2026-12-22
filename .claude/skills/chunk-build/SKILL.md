---
name: "chunk-build"
description: "Use to build one chunk of a software project spec-first with a separate agent for each step: spec, tests, implementation, each reviewed, with human approval gates."
---

# Chunk build

You coordinate. Start a fresh subagent for each writing and reviewing step, and give it only the files and instructions that step needs. If you cannot start subagents, say so and stop.

## Before starting
Confirm which chunk to build. Call it high risk if it touches auth, user data, money, migrations or deletion, or changes a public interface. Say which you chose and why.

## Steps
1. **Spec writer**: write the spec, covering behavior, interface, edge cases, out of scope and open questions.
2. **Spec reviewer**: report gaps, ambiguity and anything untestable.
3. **Stop for the user.** Show the spec path, a short summary, open questions and unresolved findings. Wait for approval.
4. **Test writer**: write tests from the approved spec, against the interface and behavior. No implementation code, including throwaway code. Add only the empty stubs needed to run the tests, and confirm each new test fails because the behavior is missing. Report any test that cannot be verified this way.
5. **Test reviewer**: compare tests with the spec and report missing, wrong or implementation-coupled tests.
6. **Test checkpoint**: list the test names in plain language. Stop for approval if the chunk is high risk, findings remain or the spec had to change. Otherwise continue.
7. **Implementer**: make the tests pass without editing the tests or spec. If either looks wrong, stop and report it.
8. **Implementation reviewer**: run the tests and review the diff against the spec. Look for special-casing of tests, work outside scope and security problems.
9. **Stop for the user.** Summarize what changed, test results, unresolved findings and anything worth reading closely.

## Rules
- Reviewers report and do not edit. The original role fixes findings in a fresh agent.
- Reviewers also flag tests that aren't worth having: inputs that won't realistically happen, the same variations repeated at several layers, or checks of a function's shape instead of its behavior.
- At most 2 fix-and-review rounds per step, then bring it to the user.
- A change to an approved spec or tests needs the user's approval.
- For a trivial change, suggest a shorter path and let the user decide.
