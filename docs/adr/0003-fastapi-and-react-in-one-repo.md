# 0003. Build with FastAPI and React in one repo

**Status:** Accepted · **Date:** 2026-12-09

## Context

The app needs an interactive UI and a strict, well-tested server. One person maintains both.

## Decision

The backend is Python with FastAPI. The frontend is React with TypeScript, built with Vite. Both live in this repo, and the frontend's API types are generated from the backend.

## Alternatives considered

- **Django:** Includes sign-in, an admin screen, and a database layer, so a first version would come sooner. It needs an added package for a JSON API, and model hooks can hide steps in a ledger write.
- **TypeScript on the server:** One language for both halves and shared types without a generated client. Exact money math needs more care, because its default number type is floating point.
- **Go:** Fast and simple to deploy. It takes more code for the same features.
- **Next.js:** Frontend and server in one framework. Its main strengths, search ranking and first-load speed, matter little for a private app.
- **Separate repos:** Each half could release on its own. With one maintainer, that mostly means two pull requests for one feature.

## Consequences

- An API change and its screen change ship in one commit.
- Every endpoint is in one explicit list, which makes access checks testable.
- Two languages mean two sets of tools, so `make check` runs both.
- Sign-in and admin screens are not provided by the framework and have to be built.
