# Queue and Time Management

This document describes the app's current queue behavior, staff actions, and waiting-time calculations.

## 1. Queue number and queue position

Each registration receives a fixed queue number, such as **A-001**. This number stays the same throughout the visit, including moves between stations.

Queue position is separate from the queue number. Each station's waiting queue is sorted by:

1. **Priority:** Emergency first; then Senior citizen, Pregnant, and Disabled at equal priority; then Normal.
2. **Check-in time:** Earlier check-in first within the same priority.
3. **Registration ID:** Used to break ties.

For example, A-005 can be called before A-001 if A-005 has higher priority or checked in earlier.

Only registrations with **Waiting** status belong to the waiting queue.

## 2. Status changes and staff actions

The usual patient journey is:

```text
Registered → Waiting → Called → In Consultation → Completed
```

| Action | Status change | Queue and timing effect |
| --- | --- | --- |
| Online registration | → Registered | Assigns a queue number and token. Patient is not yet in the waiting queue. |
| Check in | Registered → Waiting | Records check-in time, assigns priority and station, and adds the patient to the waiting queue. |
| Walk-in registration | → Waiting | Registers and checks in immediately at the first station. |
| Call next | Waiting → Called | Selects the next waiting patient at the station, records `called_at`, and moves them to “Now serving.” |
| Recall | Called → Called | Replaces `called_at` with the current time. Does not change the waiting order or queue number. |
| Start consultation | Called → In Consultation | Records the actual consultation start time. |
| Complete | In Consultation → Completed | Records `completed_at`, saves a completed station visit, and removes the patient from “Now serving.” |
| No-show | Waiting/Called → No Show | Removes the patient from the active queue and records the outcome and completion time. |
| Cancel | Any active status → Cancelled | Removes the patient from the active queue and releases their camp and booked-slot capacity. |
| Send to next station | In Consultation → Waiting at next station | Saves the completed station visit, sets check-in time to now, and clears call/completion timestamps. Keeps the queue number and priority. |

If there is no next active station, **Send to next station** completes the registration.

Completed, No Show, and Cancelled are final statuses. The current transition rules do not allow moving them back into the queue.

Completing, cancelling, or marking a patient as a no-show does not automatically call the next patient. Staff must use **Call next**.

### Booking capacity

- Registration consumes camp capacity and, where applicable, slot capacity.
- Cancellation releases that capacity.
- Completion and no-show do not release booking capacity.

## 3. Timestamps and visit history

Operational timestamps are stored as UTC datetimes.

| Field | Meaning |
| --- | --- |
| `checked_in_at` | Time the patient entered the current station's queue. Reset when moving to the next station. |
| `called_at` | Most recent call time. Recall overwrites the previous value. |
| `consultation_started_at` | Actual consultation start time, used for new service-duration measurements. |
| `completed_at` | Time the registration was completed or marked as a no-show. |

Completed station visits are saved in `StationVisit`, including the station, call time, completion time, and outcome.

When moving to another station, the previous station's visit is saved before the patient's current queue timestamps are reset.

Consultation start time is stored separately. There is no per-recall history.

## 4. Estimated waiting time

The app calculates:

```text
ETA minutes = ceil((waiting people ahead + patients being served) × average service minutes ÷ active counters)
```

Here, `ceil` means round up to the next whole minute.

### People ahead

The app finds the patient's position in their station's ordered waiting list:

- First waiting patient: 0 people ahead.
- Second waiting patient: 1 person ahead.
- Third waiting patient: 2 people ahead.

Patients who are already Called or In Consultation are not counted in “people ahead,” but are included separately in the ETA workload.

### Average service duration

The app reads up to the latest **20 completed station visits** at that station.

For each valid visit:

```text
Service duration = completed_at − consultation_started_at
```

Older visits without a consultation start time fall back to `called_at`. Only positive durations are used. No-show visits do not contribute.

- With fewer than three valid durations, the default is **5 minutes**.
- With at least three valid durations, the app uses their arithmetic average.

These defaults are configurable:

| Setting | Default |
| --- | --- |
| `DEFAULT_SERVICE_MINUTES` | 5 |
| `ETA_SAMPLE_SIZE` | 20 |

### Example calculation

With three waiting people ahead, no patients currently being served, a six-minute average, and two active counters:

```text
ETA = ceil(3 × 6 ÷ 2)
    = 9 minutes
```

ETA is recalculated when queue information is requested. It is not a continuously ticking countdown.

### ETA by status

| Status | ETA returned |
| --- | --- |
| Registered | None; patient has not checked in. |
| Waiting | Calculated using waiting people ahead. |
| Called / In Consultation | 0 minutes. |
| Completed / No Show / Cancelled | None; visit is no longer active. |

## 5. Worked example: calling and recalling

Assume one station, one active counter, and the default five-minute average.

| Patient | Queue number | Priority | Check-in time |
| --- | --- | --- | --- |
| Alice | A-001 | Normal | 9:00 |
| Bob | A-002 | Normal | 9:01 |
| Cara | A-003 | Emergency | 9:02 |

### At 9:02: everyone is waiting

Priority puts Cara first:

```text
Cara → Alice → Bob
```

| Patient | Waiting people ahead | ETA |
| --- | --- | --- |
| Cara | 0 | 0 minutes |
| Alice | 1 | 5 minutes |
| Bob | 2 | 10 minutes |

### At 9:03: staff clicks Call next

Cara becomes **Called**, with `called_at = 9:03`.

```text
Now serving: Cara
Waiting: Alice → Bob
```

Alice now has zero waiting people ahead, but Cara is being served, so Alice's calculated ETA is five minutes. Bob has one waiting person ahead plus Cara being served, so his ETA is ten minutes.

The estimate includes occupied service positions. It remains an approximation: it uses average durations rather than predicting each current patient's remaining consultation time.

### At 9:05: staff clicks Recall

Cara remains Called:

```text
called_at: 9:03 → 9:05
```

- Her queue number stays A-003.
- Alice and Bob keep their waiting positions.
- Their ETA does not directly change because of the recall.
- Recall itself does not send an SMS or play an announcement.
- If several patients are under “Now serving,” their display order can change because this list is sorted by `called_at`, earliest first.

### At 9:06: staff starts consultation

Cara becomes **In Consultation**, and `consultation_started_at` is recorded as 9:06.

### At 9:12: staff completes the visit

Cara becomes **Completed**. The recorded service duration is:

```text
9:12 completion − 9:06 consultation start = 6 minutes
```

The time spent waiting to respond to the call is not included in the consultation duration.

This six-minute visit can affect future ETA calculations once at least three valid completed visits are available. Recall no longer distorts newly recorded consultation durations.

Alice remains Waiting until staff clicks **Call next**.

## 6. Moving between stations

Suppose Alice finishes at the screening station at 9:20 and staff sends her to the doctor station:

1. Her screening visit is saved as completed.
2. Her station changes to the next active station.
3. Her status becomes Waiting.
4. Her check-in time becomes 9:20.
5. Her call, consultation-start, and completion timestamps are cleared.
6. Her queue number and priority remain unchanged.
7. Her new position and ETA use the doctor station's waiting queue, service history, and active-counter count.

Within the same priority, patients already waiting at the doctor station are ahead of her.

## 7. Time slots and active counters

### Time slots

Time slots control booking availability and slot capacity. They do not determine waiting-queue order or automatically move a patient into Waiting.

The actual waiting order uses priority and check-in time.

### Active counters

The active-counter count divides the waiting-time estimate.

For example, increasing from one counter to two approximately halves the calculated ETA, subject to rounding.

The current Call next logic does not enforce a maximum number of simultaneously called or in-consultation patients based on the counter count.

## 8. When screens update

Staff actions save changes to the database. Screens obtain the latest state when they request data.

| Screen | Update behavior |
| --- | --- |
| Public display board | Fetches queue data every five seconds. With JavaScript disabled, uses a 15-second page refresh. |
| Staff queue page | Reloads after a staff action. Changes made elsewhere require a refresh. |
| Patient My Queue page | Refreshes the results every five seconds while visible, without interrupting the token form. |

The public display shows Called and In Consultation patients under “Now serving,” and up to five Waiting patients under “Next up.”

## 9. Stations and counters

### What is a station?

A station is a service stage within a camp, with its own waiting queue.

For example:

```text
Screening → Doctor → Pharmacy
```

Each station has:

- **Name:** The service it provides.
- **Sequence:** Its order in the patient journey. When staff click **Send to next station**, the patient moves to the next active station ordered by sequence, then station ID to break ties.
- **Counters:** The number of parallel service positions.
- **Active status:** Whether it accepts patients.

The app provides a default **Main** station.

For example, Screening (sequence 1) → Doctor (sequence 2) → Pharmacy (sequence 3). Sequence controls the stage order; it does not determine who is called first within a station.

### What is a counter?

A counter represents one service position within a station. A Doctor station with two counters represents two doctors serving patients in parallel from one shared queue.

```text
Doctor station — shared waiting queue
    ├── Doctor/counter 1
    └── Doctor/counter 2
```

Currently, the app stores only the counter count. It does not create named counters, assign patients to individual counters, or enforce counter occupancy.

The count is used in ETA calculations:

```text
4 waiting people ahead × 5 minutes ÷ 2 counters
= 10 minutes estimated wait
```

### Creating stations

1. Log in as an **admin**.
2. Open the camp's **Stations** page at `/home/events/<camp_id>/stations`.
3. Enter the **Station name**, **Sequence**, and **Counters**.
4. Click **Add station**.

For camp ID 3, the page is `/home/events/3/stations`.

Example configuration:

| Station | Sequence | Counters |
| --- | --- | --- |
| Screening | 1 | 1 |
| Doctor | 2 | 2 |
| Pharmacy | 3 | 1 |

Rename the existing Main station to Screening if it should be the first stage, rather than adding a duplicate first stage.

The configured-station cards allow admins to edit the name, sequence, counter count, and active status.

### Example patient journey

Alice receives queue number **A-001**:

1. Staff checks her in at Screening: **Waiting**.
2. Screening staff clicks **Call next**: **Called**.
3. Staff clicks **Start consultation**: **In Consultation**.
4. Staff clicks **Send to next station**: the Screening visit is saved, and Alice becomes **Waiting** at Doctor.
5. Doctor staff calls her and starts consultation.
6. Doctor staff sends her to Pharmacy: **Waiting** at Pharmacy.
7. Pharmacy staff calls her, starts consultation, and clicks **Complete** when finished.

Alice keeps A-001 throughout. At each new station, her queue-entry time resets, her priority remains unchanged, and her position and ETA are calculated from that station's queue.

Movement is staff-controlled. **Send to next station** follows the configured sequence of active stations. If no next active station remains, it completes the visit.

## 10. Main implementation locations

| Behavior | Location |
| --- | --- |
| Status transition rules | `app/queue_service.py` — `ALLOWED_TRANSITIONS` |
| Priority and waiting order | `app/queue_service.py` — `PRIORITY_WEIGHTS`, `waiting_query` |
| Registration | `app/queue_service.py` — `create_registration` |
| Status updates and history | `app/queue_service.py` — `transition_status` |
| Call next and recall | `app/queue_service.py` — `call_next`, `recall` |
| Consultation and station transfer | `app/queue_service.py` — `start_consultation`, `send_to_next_station` |
| Waiting position and ETA | `app/queue_service.py` — `people_ahead`, `estimate_wait`, `registration_status` |
| Public display data | `app/queue_service.py` — `display_data`, `public_queue_payload` |
| Staff HTTP actions | `app/__init__.py` |
| Public display refresh | `app/templates/patient/display.html` |
| Patient queue page | `app/templates/patient/my_camps.html` |
| ETA defaults | `config.py` |
