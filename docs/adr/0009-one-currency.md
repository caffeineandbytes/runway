# 0009. Support one currency, and store it everywhere

**Status:** Accepted · **Date:** 2026-12-09

## Context

All current accounts are in US dollars, but adding a currency to existing records later is expensive.

## Decision

The app handles only USD. Every amount is stored as whole cents with a currency code, and mixing currencies raises an error.

## Alternatives considered

- **Full support for several currencies:** Ready for future accounts. It adds exchange rates to every total and projection, with no current use.
- **Amounts with no currency stored:** Slightly less data. Adding a second currency later would mean changing every existing record.

## Consequences

- No exchange-rate logic is needed now.
- A second currency would need exchange rates in the projection engine, but no change to stored amounts.
