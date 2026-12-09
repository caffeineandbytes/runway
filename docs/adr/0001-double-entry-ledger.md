# 0001. Use a double-entry ledger

**Status:** Accepted · **Date:** 2026-12-09

## Context

Purchases, split receipts, transfers, and card payments all move money. If each has its own record type, the same money can be counted twice.

## Decision

Every transaction has two or more entries that add up to zero. Categories are accounts too. The service and the database both enforce the zero-sum rule.

## Alternatives considered

- **Single-entry, with separate tables for transfers and splits:** Simpler to start with and closer to a bank statement. It needs special handling for each case, and each one is a chance to count money twice.

## Consequences

- Transfers and card payments can't be counted as spending.
- One rule checks the whole ledger.
- Setup takes longer, and the UI has to hide accounting terms.
- The ledger shape is hard to change once real data exists.
