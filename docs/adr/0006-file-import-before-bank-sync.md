# 0006. Import bank files before adding bank sync

**Status:** Accepted · **Date:** 2026-12-09

## Context

Automatic bank connections depend on third-party services, with their own cost, limits, and access to account data.

## Decision

Transactions come from CSV and OFX files, uploaded or dropped into a watched folder. Bank sync is optional and would feed the same import path.

## Alternatives considered

- **A bank connection service, such as Plaid or SimpleFIN:** Automatic and low effort. It adds a third party with access to account data, plus connections that expire. This remains the likely choice if sync is added.
- **Direct OFX download from the bank:** No third party. [Few US banks still offer it](https://lists.gnucash.org/wiki/OFX).
- **Automating the bank's website:** Works without the bank's support. It means storing the bank password, breaks when the site changes, and may violate the bank's terms.

## Consequences

- No bank credentials or access tokens are stored.
- Someone has to download the files.
- Sync can be added later without changing the ledger.
