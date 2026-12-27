# Runbook

Rules and procedures the on-call agent follows. The agent only recommends
actions; a human confirms anything destructive.

## Severity levels

- SEV-1 — full outage or data loss; page the on-call immediately.
- SEV-2 — degraded service or a growing error rate; respond within 30 minutes.
- SEV-3 — minor or cosmetic issue; handle in business hours.

## Escalation policy

Page the primary on-call first. If unacknowledged for 10 minutes, escalate to
the secondary. SEV-1 also notifies the engineering manager.

## Response: auth brute force

Check `failed login` volume per user; if it is spread across many users, block
the source IPs and rotate the JWT signing key. Do not lock individual accounts.

## Response: payment gateway timeout

Confirm the gateway status, then switch traffic to the backup gateway and
replay payments stuck in `payment pending`. Never mark payments as failed while
the gateway is unreachable.

## Response: worker OOM restart

If the pm2 restart counter for a worker keeps climbing, capture a heap profile
before restarting, then reduce the batch size or enable streaming.

## Response: SMTP outage

Fail over to the secondary mail relay, keep the retry queue, and only then
investigate the primary relay. Warn users about delayed email.
