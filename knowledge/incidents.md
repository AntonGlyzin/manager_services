# Incidents

Historical incidents, their symptoms, root cause and resolution. Searchable by
the on-call agent to reuse past fixes.

## INC-1001 auth brute force

Symptoms: a burst of `failed login for user=...: bad password` warnings from
many distinct users, followed by `invalid JWT signature` errors.
Root cause: an external credential-stuffing attack against the login endpoint.
Resolution: rate-limited the login endpoint and rotated the JWT signing key.

## INC-1002 payments gateway timeout

Symptoms: `payment gateway timeout on gw-1 for order ...` errors and orders
stuck in `payment pending`.
Root cause: the external payment gateway had a regional outage.
Resolution: enabled the backup gateway and replayed pending payments.

## INC-1003 reports worker OOM restart

Symptoms: `report worker out of memory` CRITICAL followed by a pm2 restart of
`svc_reports`; the restart counter climbs.
Root cause: a large report loaded the whole result set into memory.
Resolution: streamed the report and capped the row count.

## INC-1004 notifications SMTP outage

Symptoms: `smtp connection refused on smtp-1` errors and a growing `smtp retry`
queue; users stopped receiving email.
Root cause: the mail relay was down after an OS patch.
Resolution: failed over to the secondary relay and drained the queue.

## INC-1005 orders database timeout

Symptoms: `order ... failed: db timeout on db-2` errors during checkout.
Root cause: a long-running report query saturated the primary database.
Resolution: moved heavy reporting queries to a read replica.
