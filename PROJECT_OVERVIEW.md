# Digital Queue Management — Project Overview

## 1. Purpose

Doc Camps is a Flask application for managing queues at health and medical camps.

It supports:

- Public camp registration
- Queue number generation
- Patient status lookup using a private token
- Staff check-in and queue management
- Priority-based queue ordering
- Multiple stations and patient movement between stations
- Walk-in registrations
- Capacity and appointment time slots
- Public queue display boards
- Staff and public JSON APIs
- Admin and staff access control

## 2. Technology

| Area | Technology |
|---|---|
| Backend | Python 3.13, Flask 3.1 |
| Database | SQLite by default; PostgreSQL supported |
| ORM | Flask-SQLAlchemy |
| Migrations | Flask-Migrate / Alembic |
| Templates | Jinja2 |
| Frontend | Bootstrap 5 CDN, custom CSS, vanilla JavaScript |
| Testing | pytest |

## 3. Project Structure

```text
.
├── app/
│   ├── __init__.py              # App factory and HTTP routes
│   ├── models.py                # SQLAlchemy database models
│   ├── queue_service.py         # Queue and capacity business logic
│   ├── static/
│   │   ├── css/style.css
│   │   └── js/script.js
│   └── templates/               # Jinja HTML templates
├── migrations/
│   └── versions/                # Database migration history
├── tests/
│   ├── conftest.py              # Test fixtures
│   ├── test_queue_service.py    # Core queue tests
│   ├── test_routes.py            # Route and workflow tests
│   └── test_api.py               # API tests
├── config.py                    # Environment-based configuration
├── run.py                       # Development entry point
├── requirements.txt             # Python dependencies
├── pytest.ini                   # pytest configuration
├── README.md                    # Feature and route reference
└── PROJECT_OVERVIEW.md          # This document
```

## 4. Application Architecture

### App factory and routes

`app/__init__.py` creates the Flask application, configures SQLAlchemy and Flask-Migrate, seeds the default admin account, and defines the routes.

Routes should remain thin: they validate request data, check permissions, call the service layer, and render or redirect.

### Service layer

`app/queue_service.py` contains the core business rules:

- Queue number allocation
- Registration creation
- Capacity and slot counters
- Status transitions
- Priority ordering
- Calling the next patient
- Station movement
- ETA calculation
- Public and staff API payloads

### Database models

`app/models.py` defines the persistent data model using SQLAlchemy.

## 5. User Roles

### Public visitor

Can:

- View camps
- Register for a camp
- View the public display board
- Look up their registrations with a token
- Read public queue APIs

Cannot access staff or admin pages.

### Staff

Can:

- View registrations
- Check patients in
- Create walk-ins
- Call, recall, start, complete, cancel, or mark patients as no-show
- Move patients to the next station
- View staff queue consoles
- Create camps

### Admin

Can do everything staff can do, plus:

- Add staff accounts
- Delete staff accounts
- Edit camps
- Manage stations
- Assign staff to camps
- Override camp capacity for walk-ins

## 6. Queue Lifecycle

```text
Registered
    └── Check in ──> Waiting
                         └── Call Next ──> Called
                                              ├── Recall ──> Called
                                              ├── Start ──> In Consultation
                                              │                 ├── Complete ──> Completed
                                              │                 └── Send next ──> Waiting
                                              └── No-show ──> No-show

Registered, Waiting, Called, or In Consultation
    └── Cancel ──> Cancelled
```

Completed, No-show, and Cancelled are final states.

For completed or no-show visits, a `StationVisit` history row is written.

## 7. Queue Ordering

Waiting patients are ordered by:

```text
priority weight descending
checked-in time ascending
registration id ascending
```

Priority weights:

| Priority | Weight |
|---|---:|
| Emergency | 2 |
| Senior citizen | 1 |
| Pregnant | 1 |
| Disabled | 1 |
| Normal | 0 |

Queue labels use the camp prefix and a three-digit number:

```text
A-001
A-002
B-017
```

Queue numbers are sequential per camp and remain unchanged when a patient moves between stations.

## 8. Stations

Each camp has at least one active station. If none exists, the application creates a default `Main` station.

Stations contain:

- Name
- Sequence number
- Number of active counters
- Active/inactive state

Patients wait separately at each station. When a patient is sent onward, the current visit is recorded and the patient is placed into the next active station’s waiting queue.

A station cannot be deactivated while patients are waiting, called, or in consultation there.

## 9. Capacity and Time Slots

Camp capacity is optional. A blank capacity means unlimited registrations.

Optional slot configuration includes:

- Start time
- End time
- Slot length
- Slot capacity

Registration and slot counters use conditional database updates to avoid overbooking during concurrent requests.

Cancelled registrations release capacity.

Walk-ins count toward camp capacity but do not use time slots. Admins may override camp capacity for walk-ins.

## 10. Privacy Rules

Public pages and public APIs expose queue numbers and station names only.

They must not expose:

- Patient names
- Phone numbers
- Email addresses

The patient status token is a private lookup key. The same phone number reuses one token across camps.

## 11. Important Routes

### Public

| Method | Route | Purpose |
|---|---|---|
| GET | `/` | Home page |
| GET | `/home/events` | Camp list |
| GET/POST | `/camps/<id>/register` | Public registration |
| GET/POST | `/my-camps` | Token-based patient lookup |
| GET | `/camps/<id>/display` | Public display board |
| GET | `/api/camps/<id>/queue` | Privacy-safe queue API |
| GET | `/api/registrations/status?token=...` | Patient status API |

### Staff and admin

| Method | Route | Purpose |
|---|---|---|
| GET | `/login` | Login page |
| GET/POST | `/logout` | Logout |
| GET | `/staff/registrations` | Registration list |
| POST | `/staff/registrations/<id>/check-in` | Check in patient |
| POST | `/staff/registrations/<id>/status` | Apply lifecycle transition |
| GET | `/staff/camps/<id>/queue` | Staff queue console |
| POST | `/staff/camps/<id>/queue/call-next` | Call next patient |
| GET/POST | `/staff/camps/<id>/walk-in` | Create walk-in |
| GET | `/api/camps/<id>/staff-queue` | Authenticated staff queue API |

### Admin

| Method | Route | Purpose |
|---|---|---|
| GET/POST | `/home/events/add_event` | Create camp |
| GET/POST | `/home/events/<id>/edit` | Edit camp |
| GET | `/home/events/<id>/stations` | Manage stations |
| POST | `/home/events/<id>/stations/add` | Add station |
| POST | `/home/events/<id>/stations/<sid>/edit` | Edit station |
| POST | `/home/events/<id>/stations/<sid>/toggle` | Activate/deactivate station |
| GET/POST | `/home/events/<id>/assign` | Assign staff |
| GET/POST | `/home/employees` | Staff directory |
| GET/POST | `/home/employees/add_staff` | Add staff |

## 12. Database Models

### `Camps`

Stores camp details, queue prefix, capacity, slot configuration, and booked count.

### `Employees`

Stores admin and staff users. Passwords are hashed with Werkzeug.

### `Registrations`

Stores patient information, token, queue number, current status, priority, station, timestamps, walk-in flag, and selected slot.

Important constraints:

- Unique `(camp_id, queue_number)`
- Unique `(camp_id, phone)`
- Phone may be null only for staff walk-ins

### `Station`

Stores the stations belonging to a camp.

### `StationVisit`

Stores completed and no-show station visit history for ETA and reporting.

### `CampSlot`

Stores configured time slots and booked counters.

### `staff_events`

Many-to-many relationship between staff members and camps.

## 13. Database Setup

Create or activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Apply migrations:

```bash
export FLASK_APP=run.py
flask db upgrade
```

Start the development server:

```bash
python run.py
```

Open:

```text
http://127.0.0.1:5000
```

The default development admin is:

```text
Email: admin@test.com
Password: admin123
```

Change this password before production use.

## 14. Configuration

Configuration is read from environment variables:

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Flask session signing |
| `DATABASE_URL` | Database connection |
| `FLASK_DEBUG` | Development debug mode |
| `DEFAULT_SERVICE_MINUTES` | ETA fallback, default `5` |
| `ETA_SAMPLE_SIZE` | Recent visits used for ETA, default `20` |

Example:

```bash
SECRET_KEY="change-this-secret" \
DATABASE_URL="sqlite:///camps_management.db" \
FLASK_DEBUG=0 \
python run.py
```

## 15. Testing

Run the complete suite:

```bash
pytest -q
```

The suite currently contains 32 tests.

| Test file | Coverage |
|---|---|
| `tests/test_queue_service.py` | Queue logic, lifecycle, ordering, ETA, stations, concurrency, capacity, and slots |
| `tests/test_routes.py` | Registration, staff actions, walk-ins, stations, display privacy, camp editing, and redirects |
| `tests/test_api.py` | Public queue privacy, patient status, staff authentication, and HTTP methods |

Latest known result:

```text
32 passed
```

The tests use temporary SQLite databases and do not modify the development database.

## 16. Files Not to Commit

These are local or generated files and are ignored by `.gitignore`:

```text
.myvenv/
.venv/
__pycache__/
*.pyc
.pytest_cache/
instance/
*.db-wal
*.db-shm
.env
```

Do commit source code, templates, static files, tests, migrations, `requirements.txt`, and documentation.

## 17. Development Rules

- Use migrations for schema changes.
- Keep queue logic in `app/queue_service.py`.
- Use POST for state-changing operations.
- Preserve role checks on protected routes.
- Validate all form input server-side.
- Keep public responses privacy-safe.
- Use database constraints and conditional updates for concurrent operations.
- Add tests for every new queue or route behavior.

## 18. Known Limitations

- CSRF protection is not currently enabled.
- There is no rate limiting.
- Staff registration lists do not have pagination or search.
- SQLite is intended for a small single-site deployment; PostgreSQL is preferable for heavier concurrency.
- The public display updates by polling rather than websockets.
