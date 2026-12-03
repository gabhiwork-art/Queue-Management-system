# App review fixes

## Fixed

- Staff camp lists, registration lists, queue pages/actions, walk-ins, slips, and staff APIs enforce camp assignments. Direct URLs and forged form camp IDs cannot bypass the resource's actual assignment. Removing an assignment takes effect on the next request. Only admins can create camps; staff cannot access the creation page or submit camp creation requests.

- Walk-in slips now show the private lookup token and label UTC check-in times.
- My Queue automatically refreshes results every five seconds while visible.
- Empty token submissions no longer silently display the previous lookup.
- Estimated waits include patients already called or in consultation.
- Actual consultation start timestamps are recorded, including generic status updates and station transfers. New service histories use consultation duration; recalls no longer shorten those durations. Legacy history retains its call-time fallback.
- Check-in rejects inactive or cross-camp stations.
- Camp edits cannot remove booked time slots or lower capacity below existing bookings.
- Malformed, nonexistent, or non-staff assignment IDs are rejected without a server error.
- Deleted staff sessions lose access on their next request; role changes also take effect.
- Admin accounts cannot be deleted through the staff-delete route.
- Staff creation validates email format and field lengths.
- Newly generated lookup tokens are checked against existing tokens.
- Database sessions roll back when handling server errors.
- Demo data preserves existing per-phone tokens and includes consultation start timestamps.
- Documentation now describes station-sequence ties accurately.

## Migration

```bash
.myvenv/bin/python -m flask --app run.py db upgrade
```

Adds nullable `consultation_started_at` columns to registrations and station visits. Existing records remain intact.

## Verification

Run the complete suite:

```bash
.myvenv/bin/python -m pytest -q
```

Regression coverage includes recall/service timing, busy-counter ETA, station validation, booked schedule edits, malformed assignments, token lookup/collisions, walk-in slips, deleted sessions, and demo seed consistency.

## Current behavior to keep in mind

- Counter count is an ETA configuration, not a set of individually assigned or occupancy-enforced desks.
- Staff pages reload after their own actions; another staff member's actions require a refresh.
- ETA remains approximate and does not subtract elapsed consultation time.
- Slot times control booking capacity; they do not automatically check patients in.
- Historical visits without consultation timestamps cannot be retroactively corrected.

This review and automated suite do not establish that every possible browser, deployment, or concurrency issue has been eliminated.
