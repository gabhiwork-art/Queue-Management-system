# Queue demo data

Load into the database configured by `DATABASE_URL` (the normal local database by default):

```bash
.myvenv/bin/python seed_demo.py
```

Run migrations first if setting up a new database. The script adds four camps prefixed **QUEUE DEMO -** without changing existing camps. Creation is transactional. Reruns skip existing demo camps rather than resetting staff actions. Account passwords are set only on creation.

## Logins

- Admin: `queue.demo.admin@example.com`
- Staff: `queue.demo.staff@example.com`
- Password for both new accounts: `QueueDemo123!`

Both accounts are assigned to all demo camps. All records are synthetic. The script prints camp URLs, patient queue numbers, and tokens for `/my-camps`.

## Scenarios to try

### Full journey

- **Online pending:** check in a Registered patient; also use their phone `9910000001` to try duplicate registration in this camp.
- **Priority:** Emergency comes before Senior, Pregnant, and Disabled; these three have identical check-in times and are ordered by registration ID. Normal earlier comes before Normal later.
- **Recall me:** recall a Called patient and observe the call-time change; start consultation or mark no-show.
- **Transfer me:** send an In Consultation patient from Screening to Doctor.
- **Doctor serving:** send to Pharmacy; the inactive lab is skipped.
- **Finish at pharmacy:** complete directly, or send onward to complete because there is no next active station.
- **Transferred patient:** already waiting at Doctor with completed Screening history.
- **No-show example / Cancelled example:** inspect final states; invalid transitions back to Waiting must be rejected.
- **Walk-in no phone:** inspect a checked-in walk-in and print its slip.
- **History 1–3:** completed Screening durations of 4, 6, and 8 minutes. The transferred patient's six-minute visit keeps the average at six minutes.
- **Screening ETA:** default configuration gives six minutes per waiting person ahead with one counter.
- **Doctor ETA:** no completed Doctor history means the default five-minute average. Two counters, two waiting people ahead, and one in consultation give the third waiting patient an ETA of `ceil((2 + 1) × 5 / 2) = 8` minutes.
- **Counter change:** edit Doctor from two counters to one; the third patient's updated ETA is fifteen minutes.
- **Station controls:** try deactivating an occupied station (rejected); activate the empty lab to include it in the journey.
- **Display:** open the public board alongside staff controls and observe updates after calls, recalls, transfers, and completions.

### Slot booking

Camp timing is 9–11 AM, with 30-minute slots and two bookings per slot:

| Slot start | Initial bookings | Expected result |
| --- | --- | --- |
| 9:00 AM | 2 | Full, disabled for public booking |
| 9:30 AM | 1 | One remaining place |
| 10:00 AM | 0 active, 1 cancelled | Two remaining places |
| 10:30 AM | 0 | Two remaining places |

- Book an available slot and confirm the redirect, visible token, and Registered status.
- Cancel a booking in the first slot and refresh registration to see its capacity released.
- Submit a missing/invalid slot to verify validation.
- **Shared phone booking** and **Online pending** use the same phone and token across camps. Token lookup should show both registrations.
- Lowercase token lookup should work; an unknown token should show an error.

### Full capacity

- Capacity is two, with two active registrations.
- Public registration is disabled.
- A normal staff walk-in should fail for capacity.
- An admin can use the walk-in capacity override.
- Cancel an existing registration before testing the override to observe a newly available place.

### Empty queue

- Call next should report no waiting patients.
- Public display should show an empty queue.
- There is no slot configuration, so public registration has no slot selector.
- Register a new patient, check in, and follow the complete lifecycle from scratch.
- The last active station cannot be deactivated.

## Coverage boundaries

This dataset supplies manual examples for every status, all priorities, station transfers, recall, counters, booking limits, and both ETA modes. Values change as you perform actions.

Concurrency, invalid input, authorization, and race-condition checks require requests/tests rather than stored rows. Run the existing automated suite for those checks:

```bash
.myvenv/bin/python -m pytest -q
```
