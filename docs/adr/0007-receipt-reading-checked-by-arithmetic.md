# 0007. Check receipt reading with arithmetic

**Status:** Accepted · **Date:** 2026-12-09

## Context

A language model can return well-formed data with wrong amounts, and its own confidence is not a reliable signal.

## Decision

Receipts are read by the Claude API behind a `ReceiptExtractor` interface. A receipt counts as correct only if its lines, tax, tip, and discounts add up to the total. Anything else goes to manual review. The raw response is kept separately from the approved result.

## Alternatives considered

- **Trusting the model's stated confidence:** Less code and fewer reviews. A model can be confident and wrong, and nothing would catch it.
- **A dedicated receipt-scanning service:** Built for this job. It would still need the arithmetic check. The interface keeps this option open.

## Consequences

- Errors that change the total are caught before they reach the ledger.
- Errors that cancel out, or a wrong item name, can still pass, so accuracy is measured against a private test set.
- Receipt images leave the home server.
- The provider can be replaced without touching the rest of the app.
