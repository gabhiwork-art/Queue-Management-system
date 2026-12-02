# TASK: Turn "Doc Camps" from a registration tracker into a real queue management system

## Context
This is an existing Flask 3.1 app (Python 3.13, Flask-SQLAlchemy 2, SQLite, Jinja2, Bootstrap 5 via CDN, vanilla JS). Read the README and all files in `app/` (`__init__.py` holds the routes, `models.py` holds the models) before changing anything.

Current behavior: visitors register for a camp with name, email and a 10-digit phone number and get a random 8-char hex token. Staff set a status of Registered/Attended/Cancelled. There is NO real queue: no order, no "who's next", no wait time.

Existing roles: public visitor, `staff`, `admin`. Keep all existing routes and access rules working. Do not add new restrictions on what staff/admin can already do.

## Ground rules
1. Work in the phases below, ONE AT A TIME. After each phase: run the app, run tests, summarize what changed, then continue.
2. Before coding, give me a short plan (files to touch, schema changes). Do not ask me questions unless something is truly blocked; state your assumptions instead.
3. The schema will change many times, so add **Flask-Migrate** first and use migrations for every change. Write a data migration for existing rows (see Phase 1).
4. Every state-changing action must be a POST route. Reuse the existing role-check pattern in the codebase.
5. Queue operations must be race-safe. Two staff pressing "Call Next" at once must never call the same person, and two simultaneous registrations must never get the same queue number or the same phone in one camp. Use DB constraints plus conditional updates (for example `UPDATE ... WHERE id=:id AND status='Waiting'` and check `rowcount`), and make it work on SQLite and PostgreSQL.
6. PRIVACY: public pages (display board, public APIs) show queue numbers only. Never show names, phones or emails there.
7. Put queue logic in a service module (`app/queue_service.py`), not inside route functions, so it can be unit tested. Write pytest tests for all core logic (details at the end).
8. Keep the UI simple Bootstrap 5, mobile-friendly, with flash messages for errors. Reuse the existing templates and base layout.

## Final data model (design this up front, implement it in phases)

Registration (existing table, extended):
- queue_number: int, sequential per camp, unique together with camp_id
- priority_label: str (Normal, Senior citizen, Pregnant, Disabled, Emergency), default Normal
- status: one of the lifecycle values below
- station_id: nullable FK, the station the person is currently queued at
- checked_in_at, called_at, completed_at: nullable DateTime (UTC), for the CURRENT station visit
- is_walk_in: bool, default False
- slot_start: nullable DateTime (Phase 3)
- phone: unique together with camp_id (UniqueConstraint). Phone is nullable ONLY for staff walk-ins; public registration still requires 10 digits.

Status lifecycle (define as constants plus an allowed-transitions map in one place, and reject invalid transitions):
  Registered -> Waiting (checked in) -> Called -> In Consultation -> Completed
  Also: Called -> No-show, Waiting -> No-show, any non-final -> Cancelled.
  Recall: Called -> Called (resets called_at, shows on the board again).

Camp (extended): queue_prefix (default "A"), capacity (nullable = unlimited), start_time, end_time, slot_minutes, slot_capacity (all nullable).

Station (new): id, camp_id, name (e.g. "Registration", "Doctor 1", "Lab", "Pharmacy"), sequence (order in the patient's journey), active_counters (int, default 1), is_active.

StationVisit (new, history for ETA and analytics): id, registration_id, station_id, called_at, completed_at, outcome (Completed/No-show).

Priority weights (used for ordering): Normal=0, Senior citizen=1, Pregnant=1, Disabled=1, Emergency=2.
Queue ordering key everywhere: `priority weight DESC, checked_in_at ASC, id ASC`.

---

## PHASE 1: Queue lifecycle + queue numbers  (points 1, 2)
- Install and initialize Flask-Migrate. Create migrations for the new columns.
- Data migration for old rows: `Attended` -> `Completed`; `Registered` and `Cancelled` stay. Backfill queue_number per camp ordered by registration id.
- Assign queue_number atomically at registration (max+1 per camp, retry on unique-constraint conflict). Display format: `{camp.queue_prefix}-{number:03d}`, e.g. `A-017`. Add a Jinja filter `queue_label`.
- Keep the hex token ONLY as the private lookup key for `/my-camps` (existing behavior, including reuse of one token per phone).
- Show the queue number prominently after registration and in /my-camps.
- Update the staff Registrations page: new status dropdown, and a "Check-in" button (Registered -> Waiting that sets checked_in_at).
- Update the statuses on the existing status-update route to use the transitions map and set the right timestamp for each transition.
Acceptance: register two people in the same camp -> A-001, A-002; check-in sets the timestamp; an invalid transition is rejected with a flash message.

## PHASE 2: Staff queue console + Now Serving board + patient status + ETA  (points 3, 4, 5, 6, 8)
Priority (point 8): add a priority dropdown to the staff check-in action and the walk-in form (Phase 3). Ordering follows the queue ordering key above.

Staff console, route `GET /staff/camps/<id>/queue`:
- Sections: "Not yet checked in" (with Check-in buttons), "Waiting" (ordered by the queue key, with priority badges), and "Now serving" per station.
- Buttons (all POST): **Call Next**, **Recall**, **Start Consultation**, **Complete**, **No-show**, **Cancel**.
- Call Next: picks the first Waiting person by the queue key, sets Called + called_at atomically. If none are waiting, show a flash message.
- Complete and No-show write a StationVisit row.
Link this page from the camps list for staff/admin.

Public Now Serving board, route `GET /camps/<id>/display` (no login):
- Big-font layout for a TV: "Now serving: A-014" (one block per station once stations exist), "Next up: A-015, A-016, A-017".
- Queue numbers only. Auto-refresh via the JSON API from Phase 4 (use a basic meta refresh or JS polling until then).

Patient status (extend `/my-camps`, token lookup):
- For each registration show: queue number, status, people ahead (Waiting with a higher queue key), estimated wait in minutes, and a clear banner when status = Called ("Please go to <station>").

ETA (point 6), in `queue_service.estimate_wait(camp_id, station_id, people_ahead)`:
- avg_service = mean(completed_at - called_at) of the last 20 StationVisits at that station with outcome Completed.
- If fewer than 3 samples, use a default of 5 minutes (configurable in `Config`).
- eta_minutes = ceil(people_ahead * avg_service / max(station.active_counters, 1)).
- Return None for statuses where an ETA makes no sense (Completed, Cancelled, No-show).
Acceptance: unit tests for ordering with mixed priorities, Call Next atomicity, and ETA math.

## PHASE 3: Stations, walk-ins, capacity and slots  (points 7, 11, 12)
Stations (point 7):
- Admin CRUD at `/home/events/<id>/stations` (add, rename, reorder, set active_counters, deactivate). A camp with no stations behaves as a single default queue (auto-create one default station "Main").
- Each station has its own queue, Call Next, console tab and display-board block.
- On Complete at a station that has a next active station (by sequence), offer a "Send to next station" action: write the StationVisit, then set station_id to the next station, status = Waiting, set a new checked_in_at, and clear called_at and completed_at. The queue number stays the same for the whole journey. At the last station, Complete = fully Completed.
- ETA and people-ahead are computed per station.

Walk-in registration by staff (point 11):
- Route `GET/POST /staff/camps/<id>/walk-in`: name (required), phone (optional), priority dropdown. The record is created as is_walk_in=True, status=Waiting, checked_in_at=now, at the first station.
- If a phone is given, enforce the same unique-per-camp rule with a friendly error.
- After saving, show a large queue number page with a print button and a print stylesheet (a small slip with the camp name, queue number, priority and time).

Capacity limits and time slots (point 12):
- Admin can set the camp's capacity, and optionally start_time, end_time, slot_minutes and slot_capacity, on the add-camp form and an edit-camp form.
- Public registration: if slots are configured, show a slot dropdown with remaining spots (full slots disabled). Reject registration when the camp capacity or the slot capacity is full, with a clear message. Count only non-Cancelled registrations. The check and insert must be race-safe (same transaction).
- Walk-ins count toward the camp capacity but ignore slots. If the camp is full, staff see a warning, and admin can override with a confirm checkbox.
- Show "X / capacity registered" on the camps list and the staff console.
Acceptance: the capacity edge case (the last spot taken by two simultaneous requests) is handled and tested.

## PHASE 4: Real-time updates  (point 14)
- JSON endpoints (read-only, GET):
  - `/api/camps/<id>/queue` is public and privacy-safe: per station {name, now_serving: [numbers], next_up: [first 5 numbers], waiting_count}.
  - `/api/registrations/status?token=<token>` returns, for that token, queue_number, status, station, people_ahead, eta_minutes.
  - `/api/camps/<id>/staff-queue` requires staff/admin and returns the data for the