# 0005. Serve one user from a private home server

**Status:** Accepted · **Date:** 2026-12-09

## Context

The app holds sensitive data for one person, who uses it from a phone, a laptop, and a desktop.

## Decision

One always-on home server holds the only copy of the live data. Devices reach it in a browser over a private VPN. Nothing is exposed to the public internet.

## Alternatives considered

- **Public hosting:** Reachable from any device without a VPN. It exposes financial data to the whole internet and raises the security work needed before first use.
- **A copy on each device, kept in sync:** Works offline. Resolving conflicting edits to a ledger is a large project of its own.
- **Native phone app:** Better camera and offline support. It adds a second codebase.

## Consequences

- No syncing between devices.
- The app needs the server to be on and the device to be online.
- Adding users would require permissions throughout chunks 3 to 5.
- Public hosting would require the security work in chunk 22 first.
