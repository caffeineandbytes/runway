# 0008. Store plans as changes to a baseline

**Status:** Accepted · **Date:** 2026-12-09

## Context

Plans exist to be compared. Full copies of the schedule would drift apart whenever something common to all of them changed.

## Decision

A plan is an ordered list of changes applied to the baseline schedule. Projection is a pure function of the accounts, schedule, and dates, with no database or clock access.

## Alternatives considered

- **A full copy of the schedule for each plan:** Simpler to build and to read. Every shared change, such as a rent increase, would have to be repeated in each plan.

## Consequences

- A baseline change reaches every plan.
- A saved projection can be reproduced exactly.
- A plan can refer to an item that was later removed, so conflicts have to be shown.
