# 0004. Run background jobs on PostgreSQL

**Status:** Accepted · **Date:** 2026-12-09

## Context

Imports, receipt reading, and backups should not block a request. A separate message broker would be one more service to run and back up.

## Decision

Background jobs use Procrastinate, which stores its queue in PostgreSQL.

## Alternatives considered

- **Celery:** More mature, widely used, and supports many more cases. It needs a message broker such as Redis or RabbitMQ, which is another service to run.

## Consequences

- One database to run, monitor, and back up.
- The project is [looking for more maintainers](https://procrastinate.readthedocs.io/), so all use goes through a thin wrapper that keeps it replaceable.
