# Doc Camps — Digital Queue Management

A Flask web app for running health/medical camps. Public visitors register for a camp and receive a queue number. Staff check people in, call the next person, move patients between stations, and complete visits. A public display board shows queue numbers only.

## At a Glance

```mermaid
flowchart LR
    A["Patient chooses a camp"] --> B["Registers and receives A-001"]
    B --> C["Staff checks patient in"]
    C --> D["Patient waits in priority order"]
    D --> E["Staff calls A-001"]
    E --> F["Consultation"]
    F --> G["Visit completed"]
    E --> H["Public board shows A-001"]
```

**Two identifiers, two purposes:**

| Identifier | Example | Used for |
|---|---|---|
| Queue number | `A-001` | Calling a patient and showing their place in the queue |
| Private token | `ABC12345` | Looking up registrations on **My Camps**; keep it private |

> Diagrams render directly on GitHub. In a local editor, enable Mermaid preview support.

### Jump to

[Setup](#getting-started) · [Try the app](#try-a-complete-patient-journey) ·
[Architecture](#how-the-parts-work-together) · [Database](#data-model) ·
[Queue lifecycle](#queue-lifecycle) · [Migrations](#understanding-migrations) ·
[Tests](#tests) · [Troubleshooting](#troubleshooting) · [Routes](#routes)

### Who uses it?

| User | Main tasks |
|---|---|
| **Patient / public visitor** | Browse camps, register, look up status using a token |
| **Staff** | Create camps, register walk-ins, check in patients, manage queues |
| **Admin** | Staff capabilities plus managing employees, camp settings, stations, and staff assignments |
| **Display-board viewer** | See queue numbers being served and who is next |

## Features

- **Camp management** — admins and staff create camps; admins edit capacity, time slots, and stations.
- **Queue numbers** — every registration gets a sequential per-camp number displayed as `{queue_prefix}-{number:03d}` (for example `A-001`).
- **Queue lifecycle** — `Registered → Waiting → Called → In Consultation → Completed`, plus `No-show` and `Cancelled`. Invalid transitions are rejected with a flash message.
- **Priority ordering** — `Emergency` (weight 2), `Senior citizen` / `Pregnant` / `Disabled` (weight 1), and `Normal` (weight 0). Ties are ordered by check-in time, then registration id.
- **Staff queue console** — per-camp, per-station waiting lists, Call Next, Recall, Start Consultation, Complete, No-show, Cancel, and Send to next station.
- **Public display board** — big queue numbers per station with automatic polling from a privacy-safe JSON API.
- **Patient status** — `/my-camps` shows queue number, status, people ahead, estimated wait, and a “Please go to …” banner when called.
- **Walk-ins** — staff can check in a walk-in with an optional phone number and print a queue slip.
- **Stations** — admin CRUD for station name, sequence, active counters, and active/inactive state. Camps without stations automatically get a default `Main` station. A station cannot be deactivated while patients are waiting, called, or in consultation there.
- **Capacity and time slots** — optional camp capacity and slot configuration with race-safe counters. Cancelled registrations free capacity.
- **Token lookup** — the existing 8-character hex token remains the private lookup key for `/my-camps`; one token is reused per phone number.
- **Role-based access** — public visitor, `staff`, and `admin`. Existing access rules are preserved.
- **Password hashing** — Werkzeug hashes; legacy plaintext passwords are upgraded on the next successful login.
- **Migrations and tests** — Flask-Migrate/Alembic for every schema change and a pytest suite for queue logic, routes, capacity, concurrency, and APIs.

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.13, Flask 3.1 |
| ORM | Flask-SQLAlchemy / SQLAlchemy 2 |
| Migrations | Flask-Migrate / Alembic |
| Database | SQLite by default; PostgreSQL supported through `DATABASE_URL` |
| Templates | Jinja2 |
| Frontend | Bootstrap 5 (CDN), custom CSS, vanilla JS |
| Tests | pytest |

## How the Parts Work Together

```mermaid
flowchart TD
    Browser["Browser: patient, staff, or admin"] --> Routes["Flask routes: app/__init__.py"]
    Routes --> Service["Business rules: app/queue_service.py"]
    Service --> Models["Database models: app/models.py"]
    Routes --> Models
    Models --> DB[("SQLite database")]
    Routes --> Templates["Jinja templates + CSS + JavaScript"]
    Templates --> Browser
    Board["Public display board"] --> API["Queue JSON API: polls every 5 seconds"]
    API --> Service
    Migrations["Alembic migrations"] --> DB
```

- **Routes** handle requests, validate forms, check roles, and return HTML or JSON.
- **Service functions** decide queue order, valid status changes, capacity, and wait estimates.
- **Models** describe stored records and their relationships.
- **Templates** turn the data into pages users can interact with.
- **Migrations** update database tables when the schema changes.

## Project Structure

```
.
├── run.py                       # App entry point
├── config.py                    # Environment-based configuration
├── requirements.txt
├── pytest.ini
├── PROJECT_OVERVIEW.md          # Detailed project guide
├── PROMPT.md                    # Original task specification
├── migrations/                  # Alembic migrations (baseline + queue schema)
├── instance/
│   └── camps_management.db      # Local SQLite database (not committed)
├── tests/
│   ├── conftest.py
│   ├── test_api.py
│   ├── test_queue_service.py
│   └── test_routes.py
└── app/
    ├── __init__.py              # App factory and routes
    ├── models.py                # Camps, Employees, Registrations, Station,
    │                            # StationVisit, CampSlot, staff_events
    ├── queue_service.py         # Queue lifecycle, ordering, ETA, capacity logic
    ├── static/
    │   ├── css/style.css        # Includes display-board and print styles
    │   └── js/script.js
    └── templates/
        ├── base.html
        ├── home.html
        ├── components/navigation.html
        ├── auth/login.html
        ├── admin/               # employees, camps, edit camp, stations, assignments
        ├── staff/               # registrations, queue console, walk-in, slip
        ├── patient/             # register, my camps, display board
        └── error/               # 404, 500
```

## Getting Started

### Prerequisites

- Python 3.10+ (developed with 3.13)
- pip

### 1. Install Dependencies

```bash
cd "digital Queue Management app"

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

### 2. Create the Database Tables

Migrations own the schema. Run them before starting the app:

```bash
flask --app run.py db upgrade
```

This creates the SQLite database at `instance/camps_management.db` and applies every migration.

<details>
<summary>Upgrading an older database instead of starting fresh</summary>

Only for an **existing database created by the old `db.create_all()` version**: baseline it once and then apply the queue migration. Skip this section for a fresh installation.

```bash
# Back up first.
cp instance/camps_management.db instance/camps_management.db.bak

# Mark the existing old schema as the baseline revision.
flask --app run.py db stamp e505a0f8ad06

# Apply the queue lifecycle/data migration.
flask --app run.py db upgrade
```

The data migration converts old `Attended` statuses to `Completed`, backfills queue numbers per camp, and initializes capacity counters.

</details>

### 3. Start the App

```bash
python run.py
```

Open <http://127.0.0.1:5000>.

The app seeds a default admin account if none exists. It does **not** create tables automatically; run `flask db upgrade` first.

### Default Admin Credentials

| Email | Password |
|---|---|
| `admin@test.com` | `admin123` |

> Change this account before using the app outside local development. The seeded password is hashed. Existing plaintext passwords are upgraded on the next successful login.

## Try a Complete Patient Journey

Fresh installations start without camps. Create one to explore the workflow:

| Step | Act as | Action | Expected result |
|---|---|---|---|
| 1 | Admin | Log in and create a camp from **Camps → Add camp** | Camp appears in the directory |
| 2 | Public visitor | Open a private browser window, choose the camp, and register | Receive a queue number and private token |
| 3 | Staff / admin | Open the camp’s **Queue** and check in the patient | Status becomes **Waiting** |
| 4 | Staff / admin | Press **Call Next** | Status becomes **Called** |
| 5 | Public visitor | Open the camp’s **Display** | Queue number appears under Now serving |
| 6 | Staff / admin | Start consultation, then complete it | Status becomes **Completed** |
| 7 | Patient | Look up the saved token in **My Camps** | See the updated status |

For multiple stations, add a second station as admin. During consultation, use **Send to next station** to continue the same patient’s journey.

**Illustrative public board** — a text mock-up, not a screenshot:

```text
+--------------------------------------+
|           COMMUNITY HEALTH CAMP      |
| Station: Main                        |
|                                      |
|          NOW SERVING: A-001           |
|                                      |
| Next up: A-002, A-003                 |
| Waiting: 2                           |
+--------------------------------------+
```

## Routes

### Public

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Home page |
| GET | `/home/events` | List camps |
| GET/POST | `/camps/<id>/register` | Register for a camp (slots shown when configured) |
| GET/POST | `/my-camps` | Look up registrations by token |
| GET | `/camps/<id>/display` | Public Now Serving display board |
| GET | `/api/camps/<id>/queue` | Public, privacy-safe queue JSON |
| GET | `/api/registrations/status?token=<token>` | Patient status JSON |

### Staff and Admin

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/login` | Staff/admin login |
| GET/POST | `/logout` | Clear session |
| GET | `/staff/registrations` | View all registrations |
| POST | `/staff/registrations/<id>/check-in` | Check in (`Registered → Waiting`) |
| POST | `/staff/registrations/<id>/status` | Apply a valid lifecycle transition |
| POST | `/staff/registrations/<id>/recall` | Recall a called patient |
| POST | `/staff/registrations/<id>/start` | Start consultation |
| POST | `/staff/registrations/<id>/complete` | Complete visit (writes StationVisit) |
| POST | `/staff/registrations/<id>/no-show` | Mark no-show (writes StationVisit) |
| POST | `/staff/registrations/<id>/cancel` | Cancel registration and free capacity |
| POST | `/staff/registrations/<id>/send-next` | Complete current station, queue at next station |
| GET | `/staff/registrations/<id>/slip` | Printable walk-in slip |
| GET | `/staff/camps/<id>/queue` | Staff queue console |
| POST | `/staff/camps/<id>/queue/call-next` | Atomically call the next waiting patient |
| GET/POST | `/staff/camps/<id>/walk-in` | Create a walk-in registration |
| GET | `/api/camps/<id>/staff-queue` | Authenticated staff queue JSON |

### Admin

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/home/events/add_event` | Create a camp (staff can also create) |
| GET/POST | `/home/events/<id>/edit` | Edit capacity, slots, and camp details |
| GET | `/home/events/<id>/stations` | Manage stations |
| POST | `/home/events/<id>/stations/add` | Add a station |
| POST | `/home/events/<id>/stations/<sid>/edit` | Rename, reorder, set counters, activate/deactivate |
| POST | `/home/events/<id>/stations/<sid>/toggle` | Activate/deactivate a station |
| GET/POST | `/home/events/<id>/assign` | Assign staff to a camp |
| GET/POST | `/home/employees` | Staff directory (read-only for staff) |
| GET/POST | `/home/employees/add_staff` | Add a staff member |
| POST | `/home/employees/delete_staff/<id>` | Delete a staff member |

All new state-changing queue/camp actions are POST routes; the existing public GET routes are preserved.

## Data Model

```mermaid
erDiagram
    Camps ||--o{ Registrations : receives
    Camps ||--o{ Station : contains
    Camps ||--o{ CampSlot : offers
    Employees ||--o{ staff_events : assigned
    Camps ||--o{ staff_events : staffed_by
    Station o|--o{ Registrations : current_station
    Registrations ||--o{ StationVisit : has_history
    Station ||--o{ StationVisit : records
```

Read `||` as **one**, `o|` as **zero or one**, and `o{` as **zero or many**. For example, one camp can have many registrations. The `staff_events` table connects employees and camps.

- **Camps** — `id`, `title`, `date`, `description`, `queue_prefix`, `capacity`, `start_time`, `end_time`, `slot_minutes`, `slot_capacity`, `booked_count`.
- **Employees** — `id`, `name`, `password`, `email`, `phone`, `role` (`admin` or `staff`).
- **Registrations** — `id`, `name`, `email`, `phone`, `token`, `status`, `camp_id`, `queue_number`, `priority_label`, `station_id`, `checked_in_at`, `called_at`, `completed_at`, `is_walk_in`, `slot_start`.
- **Station** — `id`, `camp_id`, `name`, `sequence`, `active_counters`, `is_active`.
- **StationVisit** — `id`, `registration_id`, `station_id`, `called_at`, `completed_at`, `outcome` (`Completed` / `No-show`).
- **CampSlot** — `id`, `camp_id`, `start_time`, `capacity`, `booked_count`.
- **staff_events** — many-to-many join table between `Employees` and `Camps`.

Constraints:

- `registrations` has unique `(camp_id, queue_number)` and unique `(camp_id, phone)`.
- `camp_slots` has unique `(camp_id, start_time)`.
- `registrations.phone` is nullable so staff can create walk-ins without a phone.

## Queue Lifecycle

```mermaid
stateDiagram-v2
    state "In Consultation" as Consultation
    state "No-show" as NoShow
    [*] --> Registered
    Registered --> Waiting: Check in
    Waiting --> Called: Call Next
    Called --> Called: Recall
    Called --> Consultation: Start
    Consultation --> Completed: Complete
    Consultation --> Waiting: Send to next station
    Waiting --> NoShow: No-show
    Called --> NoShow: No-show
    Registered --> Cancelled: Cancel
    Waiting --> Cancelled: Cancel
    Called --> Cancelled: Cancel
    Consultation --> Cancelled: Cancel
    Completed --> [*]
    NoShow --> [*]
    Cancelled --> [*]
```

- Walk-ins enter directly in **Waiting**.
- `Recall` keeps the status `Called` but resets `called_at`.
- `Send to next station` writes a `StationVisit`, moves the patient to the next active station by sequence, sets status `Waiting`, resets `checked_in_at`, and clears `called_at` / `completed_at`. The queue number stays the same for the whole journey.
- At the last station, Complete finishes the visit.

Ordering everywhere is:

| Served first | Priority | Weight |
|---|---|---:|
| 1 | Emergency | 2 |
| 2 | Senior citizen, Pregnant, Disabled | 1 |
| 3 | Normal | 0 |

Within the same priority, earlier check-in wins; registration ID breaks ties. A higher queue number can therefore be called first if that patient has higher priority.

```sql
priority weight DESC, checked_in_at ASC, id ASC
```

## ETA

`queue_service.estimate_wait(camp_id, station_id, people_ahead)`:

1. Takes the last 20 `StationVisit` rows at that station with outcome `Completed`.
2. Computes the mean of `completed_at - called_at`.
3. Uses `DEFAULT_SERVICE_MINUTES` (default 5) when fewer than 3 samples exist.
4. Returns `ceil(people_ahead * average / max(station.active_counters, 1))`.

`people_ahead` counts waiting registrations ahead of the patient using the same ordering key. ETA is `None` for Completed, Cancelled, and No-show.

**Example:** 4 waiting patients ahead × 5 minutes average service ÷ 2 counters = **10 minutes estimated wait**. This is an estimate based on waiting patients, not a guaranteed appointment time.

## Capacity and Slots

- `Camps.capacity` is nullable; blank means unlimited.
- Public registration and walk-ins increment `Camps.booked_count` with a conditional `UPDATE ... WHERE booked_count < capacity`.
- Cancelling decrements the counter, so capacity is reusable.
- `CampSlot.booked_count` uses the same conditional-update pattern.
- Public registration requires a valid slot when slots are configured; full slots are disabled in the dropdown and rejected server-side.
- Walk-ins ignore slots but count toward camp capacity.
- If the camp is full, staff see a warning. Admins can tick an override checkbox for a walk-in.
- Queue numbers are allocated as `max(queue_number) + 1` inside the same transaction, protected by the unique `(camp_id, queue_number)` constraint and a retry loop.
- The unique `(camp_id, phone)` constraint plus a retry/duplicate check prevents two simultaneous registrations with the same phone.

SQLite runs in WAL mode with a busy timeout so the conditional updates work under concurrent requests. PostgreSQL uses the same conditional-update logic.

## JSON APIs

### Public queue

`GET /api/camps/<id>/queue`

```json
{
  "camp": {"id": 1, "title": "Free Health Camp", "prefix": "A"},
  "stations": [
    {
      "id": 1,
      "name": "Main",
      "now_serving": ["A-001"],
      "next_up": ["A-002", "A-003"],
      "waiting_count": 2
    }
  ]
}
```

Only queue numbers and station names are exposed. No names, phones, or emails.

### Patient status

`GET /api/registrations/status?token=ABC12345`

Returns the first registration’s fields at the top level plus a `registrations` list for tokens shared across camps:

```json
{
  "token": "ABC12345",
  "camp_id": 1,
  "camp_title": "Free Health Camp",
  "queue_number": "A-003",
  "status": "Waiting",
  "priority_label": "Normal",
  "station": "Main",
  "people_ahead": 2,
  "eta_minutes": 10,
  "registrations": [
    {
      "camp_id": 1,
      "camp_title": "Free Health Camp",
      "queue_number": "A-003",
      "status": "Waiting",
      "station": "Main",
      "people_ahead": 2,
      "eta_minutes": 10
    }
  ]
}
```

### Staff queue

`GET /api/camps/<id>/staff-queue` requires a staff/admin session. It returns the same data as the staff console, including patient names for staff use.

## Configuration

Settings live in `config.py` and can be overridden with environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | development key | Flask session signing |
| `DATABASE_URL` | `sqlite:///camps_management.db` | Database connection |
| `FLASK_DEBUG` | `1` in `run.py` | Debug mode |
| `DEFAULT_SERVICE_MINUTES` | `5` | ETA fallback when fewer than 3 samples |
| `ETA_SAMPLE_SIZE` | `20` | Number of recent visits used for ETA |

```bash
SECRET_KEY="your-production-secret" \
DATABASE_URL="sqlite:///camps_management.db" \
FLASK_DEBUG=0 \
DEFAULT_SERVICE_MINUTES=5 \
python run.py
```

## Understanding Migrations

**A migration is a versioned instruction for changing database tables or existing data.**
Editing `models.py` alone does not update an existing database.

```mermaid
flowchart LR
    A["Edit models.py"] --> B["Generate migration"]
    B --> C["Review generated changes"]
    C --> D["Apply migration"]
    D --> E["Database matches new schema"]
```

| Existing migration | Purpose |
|---|---|
| `e505a0f8ad06_initial_schema.py` | Creates the original tables |
| `439b17e10ddf_queue_lifecycle_and_schema.py` | Adds queue fields, station/slot/history tables, and converts existing records |

For normal installation or after pulling new migrations:

```bash
flask --app run.py db upgrade
```

For developers changing the database model:

```bash
flask --app run.py db migrate -m "Describe the schema change"
# Review the generated file in migrations/versions/ before applying it.
flask --app run.py db upgrade
```

Commit migration files to GitHub so everyone can apply the same schema changes.

## Tests

**Tests automatically compare actual behavior with expected behavior.** For example: register two patients, then assert that their queue numbers are `A-001` and `A-002`.

```mermaid
flowchart LR
    A["pytest"] --> B["Create temporary test database"]
    B --> C["Run queue functions and HTTP requests"]
    C --> D{"Result matches expectation?"}
    D -->|Yes| E["PASS"]
    D -->|No| F["FAIL with details"]
```

```bash
source .venv/bin/activate
pytest -q
```

Tests use temporary SQLite databases, separate from the local demo database. Fixtures in `tests/conftest.py` create the test schema using `db.create_all()`; these tests do not validate the migration upgrade path.

| File | What it verifies |
|---|---|
| `tests/test_queue_service.py` | Queue numbers, lifecycle, priorities, ETA, stations, concurrent calls, capacity |
| `tests/test_routes.py` | Forms, check-in, walk-ins, station management, camp editing, external-redirect regression |
| `tests/test_api.py` | JSON responses, privacy, authentication, allowed HTTP methods |

**Last recorded suite result: 32 passed.** This is a historical result, not a live CI badge; run the command above for the current result.

<details>
<summary>Detailed test coverage</summary>

- queue numbering and labels, duplicate phones, custom prefixes
- lifecycle transitions, invalid transitions, recall, no-show visits
- priority ordering and ETA math
- sequential and concurrent Call Next atomicity
- capacity/slot counters and the last-spot race
- walk-ins, admin capacity override, station CRUD, send-to-next-station
- public registration, check-in, display-board privacy, slot booking
- public queue API, patient status API, staff API authentication

</details>

## Troubleshooting

| Problem | Explanation / next step |
|---|---|
| `OperationalError: no such table: camps` | The database tables have not been created. Run `flask --app run.py db upgrade`, then restart the app. |
| Missing-column error after updating code | Apply pending migrations using the same database configuration as the running app. |
| No camps shown | A fresh database has no camps. Log in and create one. |
| `ModuleNotFoundError` | Activate your virtual environment and run `pip install -r requirements.txt`. |
| Cannot register because a camp or slot is full | Select another available slot/camp or update capacity as admin. |
| No one appears when pressing Call Next | Check that the patient is checked in and waiting at the selected station. |

The local database lives in `instance/`. Deleting it deletes local records; recreating the database requires running migrations again.

## What to Push to GitHub

| Commit | Keep local — covered by `.gitignore` |
|---|---|
| `app/`, `tests/`, `migrations/` | `.venv/`, `.myvenv/` |
| `run.py`, `config.py`, `requirements.txt`, `pytest.ini` | `instance/` and SQLite WAL/SHM files |
| Documentation and `.gitignore` | `.env`, `__pycache__/`, `.pytest_cache/`, Python bytecode |

For a longer walkthrough, see [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md).

## Known Limitations

- No CSRF protection or rate limiting; add Flask-WTF and a limiter for production.
- No pagination or search on the staff registration list.
- SQLite is suitable for a single small camp; use PostgreSQL for heavier concurrent use.
- Public display pages are unauthenticated by design and show queue numbers only.
- The display board polls every 5 seconds; there is no websocket push.
