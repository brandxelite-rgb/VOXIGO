# Database and workflow QA

Verified locally using synthetic data. No live providers or customer records
were used.

- Upgrading a database from the base schema leaves existing workspace and lead
  records intact. Reinitializing the expanded release schema does not reset the
  notification cursor or duplicate a notice.
- A temporary SQLite online backup reopened with the expected lead, schedule,
  and notification records. Its `integrity_check` was `ok`, with no violations
  reported by `foreign_key_check`.
- Incoming events now revalidate the active workspace, agent, channel binding,
  and audience in the same write transaction that records the event. A stale
  lookup cannot create a lead after rebinding, suspending, restricting, or
  disabling that destination. The owner-only demo remains separate.
- Two concurrent job claims produce one active claim. An expired claim cannot
  commit even if no replacement has claimed the job yet. Suspending the
  workspace or disabling the agent invalidates running leases; eligible work
  may be claimed afresh when reactivated. Results remain tenant-scoped.
- Expired memory records cannot be edited back into visibility, and a subsequent
  write purges expired records for that agent so they do not prevent new notes.
  Permanent notes are not purged.
- When a successful classification or skill result exceeds history capacity,
  it is retained as a parseable JSON preview explicitly marked truncated.

Run:

```shell
python -m unittest discover -s tests -p 'test_qa_database.py' -v
```

This is a local SQLite lifecycle and concurrency check, not proof of production
load tolerance, multi-host coordination, external backup restoration, legal
data-retention compliance, or exactly-once delivery to third parties. Lease
invalidation fences result commits; it cannot retract an external action that
already occurred. Expired note contents may still exist in older backups.
