# Deploys

Deployment history per service: what changed and when. Useful for correlating
an incident with a recent release.

## auth-service 2.4.0

Released 2026-12-20. Switched JWT signing from HS256 to RS256 and added login
rate limiting. Rolled back once due to key-rotation config, then re-released.

## payments-service 1.9.2

Released 2026-12-22. Added a backup payment gateway and a retry policy for
gateway timeouts.

## reports-service 3.1.0

Released 2026-12-23. Switched report generation to streaming and capped the
maximum row count to fix the out-of-memory crash.
