"""Core queue logic.

All queue operations live here so routes stay thin and the behaviour can be
unit tested. The functions use the Flask-SQLAlchemy session and are intended
to be called inside an application context.
"""

import math
import secrets
import time
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import CampSlot, Camps, Registrations, Station, StationVisit, db


# ---------------------------------------------------------------------------
# Status lifecycle
# ---------------------------------------------------------------------------

STATUS_REGISTERED = 'Registered'
STATUS_WAITING = 'Waiting'
STATUS_CALLED = 'Called'
STATUS_IN_CONSULTATION = 'In Consultation'
STATUS_COMPLETED = 'Completed'
STATUS_NO_SHOW = 'No-show'
STATUS_CANCELLED = 'Cancelled'

ALL_STATUSES = [
    STATUS_REGISTERED,
    STATUS_WAITING,
    STATUS_CALLED,
    STATUS_IN_CONSULTATION,
    STATUS_COMPLETED,
    STATUS_NO_SHOW,
    STATUS_CANCELLED,
]

FINAL_STATUSES = {STATUS_COMPLETED, STATUS_NO_SHOW, STATUS_CANCELLED}

# The single source of truth for legal status changes.
ALLOWED_TRANSITIONS = {
    STATUS_REGISTERED: {STATUS_WAITING, STATUS_CANCELLED},
    STATUS_WAITING: {STATUS_CALLED, STATUS_NO_SHOW, STATUS_CANCELLED},
    STATUS_CALLED: {
        STATUS_IN_CONSULTATION,
        STATUS_NO_SHOW,
        STATUS_CANCELLED,
        STATUS_CALLED,  # recall
    },
    STATUS_IN_CONSULTATION: {STATUS_COMPLETED, STATUS_CANCELLED},
    STATUS_COMPLETED: set(),
    STATUS_NO_SHOW: set(),
    STATUS_CANCELLED: set(),
}


# ---------------------------------------------------------------------------
# Priority
# ---------------------------------------------------------------------------

PRIORITY_WEIGHTS = {
    'Normal': 0,
    'Senior citizen': 1,
    'Pregnant': 1,
    'Disabled': 1,
    'Emergency': 2,
}

PRIORITY_LABELS = list(PRIORITY_WEIGHTS)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class QueueError(Exception):
    """Base class for expected queue errors."""


class DuplicatePhoneError(QueueError):
    pass


class CapacityError(QueueError):
    pass


class SlotCapacityError(QueueError):
    pass


class InvalidTransitionError(QueueError):
    pass


class ConflictError(QueueError):
    pass


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def utcnow():
    """Return a naive UTC datetime, which is portable across SQLite/Postgres."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def format_queue_label(camp, queue_number):
    if camp is None or queue_number is None:
        return ''
    return f'{camp.queue_prefix or "A"}-{queue_number:03d}'


def registration_label(registration):
    if registration is None:
        return ''
    return format_queue_label(registration.camp, registration.queue_number)


def queue_label_filter(registration):
    return registration_label(registration)


def _priority_case():
    return case(
        *[(Registrations.priority_label == label, weight)
          for label, weight in PRIORITY_WEIGHTS.items()],
        else_=0,
    )


def waiting_query(camp_id, station_id=None):
    """Waiting registrations ordered by priority, check-in time, then id."""
    query = db.session.query(Registrations).filter(
        Registrations.camp_id == camp_id,
        Registrations.status == STATUS_WAITING,
    )
    if station_id is not None:
        query = query.filter(Registrations.station_id == station_id)
    return query.order_by(
        _priority_case().desc(),
        Registrations.checked_in_at.asc(),
        Registrations.id.asc(),
    )


def _sleep_before_retry(attempt):
    time.sleep(0.03 * (attempt + 1))


def _is_locked_error(exc):
    """True for transient SQLite lock and PostgreSQL serialization errors."""
    message = str(exc).lower()
    return (
        'database is locked' in message
        or 'deadlock detected' in message
        or 'could not serialize access' in message
    )


# ---------------------------------------------------------------------------
# Stations
# ---------------------------------------------------------------------------

def ensure_default_station(camp):
    """Return the first active station, creating a default one if needed.

    The caller is responsible for committing if this is used outside a larger
    transaction.
    """
    station = (db.session.query(Station)
               .filter_by(camp_id=camp.id, is_active=True)
               .order_by(Station.sequence.asc(), Station.id.asc())
               .first())
    if station is not None:
        return station

    station = Station(
        camp_id=camp.id,
        name='Main',
        sequence=1,
        active_counters=1,
        is_active=True,
    )
    db.session.add(station)
    db.session.flush()
    return station


def active_stations(camp):
    stations = (db.session.query(Station)
                .filter_by(camp_id=camp.id, is_active=True)
                .order_by(Station.sequence.asc(), Station.id.asc())
                .all())
    if stations:
        return stations
    return [ensure_default_station(camp)]


def next_active_station(camp, current_station):
    """Return the next station in journey order.

    Stations are ordered by ``(sequence, id)``. Using the full key (instead of
    ``sequence > current.sequence``) keeps the journey deterministic when two
    stations share a sequence and still works if the current station has been
    deactivated.
    """
    if current_station is None:
        return first_station(camp)

    current_key = (current_station.sequence, current_station.id)
    for station in active_stations(camp):
        if (station.sequence, station.id) > current_key:
            return station
    return None


def first_station(camp):
    return active_stations(camp)[0]


# ---------------------------------------------------------------------------
# Slots
# ---------------------------------------------------------------------------

def camp_slot_datetimes(camp):
    if not camp.has_slots:
        return []
    try:
        camp_date = datetime.strptime(camp.date, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return []

    start = datetime.combine(camp_date, camp.start_time)
    end = datetime.combine(camp_date, camp.end_time)
    if end <= start or camp.slot_minutes <= 0:
        return []

    slots = []
    current = start
    while current < end:
        slots.append(current)
        current += timedelta(minutes=camp.slot_minutes)
    return slots


def sync_camp_slots(camp):
    """Create/update CampSlot rows for the camp's configured slots."""
    if not camp.has_slots:
        return []

    times = camp_slot_datetimes(camp)
    existing = {
        slot.start_time: slot
        for slot in db.session.query(CampSlot).filter_by(camp_id=camp.id).all()
    }

    slots = []
    for start in times:
        slot = existing.pop(start, None)
        if slot is None:
            slot = CampSlot(
                camp_id=camp.id,
                start_time=start,
                capacity=camp.slot_capacity,
                booked_count=0,
            )
            db.session.add(slot)
        else:
            slot.capacity = camp.slot_capacity
        slots.append(slot)

    # Drop unbooked slots that are no longer part of the schedule.
    for slot in existing.values():
        if slot.booked_count == 0:
            db.session.delete(slot)

    db.session.commit()
    return slots


def get_slot_options(camp):
    """Return the configured slot options without writing to the database.

    Slot rows are materialized by the admin camp form and by the first booking
    for a slot, so a public GET stays read-only.
    """
    times = camp_slot_datetimes(camp)
    if not times:
        return []

    existing = {
        slot.start_time: slot
        for slot in db.session.query(CampSlot).filter_by(camp_id=camp.id).all()
    }

    options = []
    for start in times:
        slot = existing.get(start)
        capacity = slot.capacity if slot is not None else camp.slot_capacity
        booked = slot.booked_count if slot is not None else 0
        remaining = max(capacity - booked, 0)
        options.append({
            'start': start,
            'value': start.isoformat(),
            'label': start.strftime('%I:%M %p').lstrip('0'),
            'remaining': remaining,
            'full': remaining <= 0,
        })
    return options


def slot_start_from_form(camp, value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    for option in get_slot_options(camp):
        if option['start'] == parsed:
            return parsed
    return None


def _get_or_create_slot(camp, slot_start):
    slot = (db.session.query(CampSlot)
            .filter_by(camp_id=camp.id, start_time=slot_start)
            .first())
    if slot is None:
        slot = CampSlot(
            camp_id=camp.id,
            start_time=slot_start,
            capacity=camp.slot_capacity,
            booked_count=0,
        )
        db.session.add(slot)
        db.session.flush()
    elif slot.capacity != camp.slot_capacity:
        slot.capacity = camp.slot_capacity
    return slot


# ---------------------------------------------------------------------------
# Registration creation
# ---------------------------------------------------------------------------

def create_registration(camp, name, email, phone, priority_label='Normal',
                        is_walk_in=False, slot_start=None,
                        override_capacity=False):
    """Create a registration with an atomically allocated queue number.

    Capacity and slot counters are updated with conditional UPDATE statements
    so two simultaneous requests cannot overbook the last spot.
    """
    if priority_label not in PRIORITY_WEIGHTS:
        priority_label = 'Normal'

    phone = (phone or '').strip() or None
    email = (email or '').strip()

    if phone is not None:
        existing_phone = (db.session.query(Registrations.id)
                          .filter_by(camp_id=camp.id, phone=phone)
                          .first())
        if existing_phone is not None:
            raise DuplicatePhoneError(
                'This phone number is already registered for this camp.')

    last_error = None
    for attempt in range(5):
        try:
            return _create_registration_once(
                camp, name, email, phone, priority_label,
                is_walk_in, slot_start, override_capacity,
            )
        except IntegrityError as exc:
            db.session.rollback()
            last_error = exc
            if phone is not None:
                duplicate = (db.session.query(Registrations.id)
                             .filter_by(camp_id=camp.id, phone=phone)
                             .first())
                if duplicate is not None:
                    raise DuplicatePhoneError(
                        'This phone number is already registered for this camp.')
            if attempt < 4:
                _sleep_before_retry(attempt)
                continue
        except OperationalError as exc:
            db.session.rollback()
            last_error = exc
            if _is_locked_error(exc) and attempt < 4:
                _sleep_before_retry(attempt)
                continue
            raise

    raise ConflictError('Could not allocate a queue number. Please try again.') from last_error


def _create_registration_once(camp, name, email, phone, priority_label,
                              is_walk_in, slot_start, override_capacity):
    # Re-read the camp in case a previous retry rolled the session back.
    camp = db.session.get(Camps, camp.id)

    # Capacity is tracked with a counter and a conditional update.
    if camp.capacity is not None and not override_capacity:
        updated = (db.session.query(Camps)
                   .filter(
                       Camps.id == camp.id,
                       Camps.booked_count < Camps.capacity,
                   )
                   .update(
                       {Camps.booked_count: Camps.booked_count + 1},
                       synchronize_session=False,
                   ))
        if updated != 1:
            db.session.rollback()
            raise CapacityError('This camp is full.')
    else:
        (db.session.query(Camps)
         .filter(Camps.id == camp.id)
         .update(
             {Camps.booked_count: Camps.booked_count + 1},
             synchronize_session=False,
         ))

    # Slots are ignored for walk-ins by passing slot_start=None.
    if slot_start is not None and camp.slot_capacity:
        slot = _get_or_create_slot(camp, slot_start)
        updated = (db.session.query(CampSlot)
                   .filter(
                       CampSlot.id == slot.id,
                       CampSlot.booked_count < CampSlot.capacity,
                   )
                   .update(
                       {CampSlot.booked_count: CampSlot.booked_count + 1},
                       synchronize_session=False,
                   ))
        if updated != 1:
            db.session.rollback()
            raise SlotCapacityError('This time slot is full.')

    # Keep the existing behaviour: one token per phone number.
    existing = None
    if phone is not None:
        existing = (db.session.query(Registrations)
                    .filter(Registrations.phone == phone)
                    .order_by(Registrations.id.asc())
                    .first())
    token = existing.token if existing is not None else secrets.token_hex(4).upper()
    if existing is None:
        while (db.session.query(Registrations.id)
               .filter(func.upper(Registrations.token) == token).first()):
            token = secrets.token_hex(4).upper()

    status = STATUS_WAITING if is_walk_in else STATUS_REGISTERED
    checked_in_at = utcnow() if is_walk_in else None
    station_id = None
    if is_walk_in:
        station_id = first_station(camp).id

    max_number = (db.session.query(func.max(Registrations.queue_number))
                  .filter(Registrations.camp_id == camp.id)
                  .scalar()) or 0

    registration = Registrations(
        name=name,
        email=email,
        phone=phone,
        token=token,
        status=status,
        camp_id=camp.id,
        queue_number=max_number + 1,
        priority_label=priority_label,
        station_id=station_id,
        checked_in_at=checked_in_at,
        is_walk_in=is_walk_in,
        slot_start=slot_start,
    )
    db.session.add(registration)
    db.session.commit()
    return registration


# ---------------------------------------------------------------------------
# Status transitions
# ---------------------------------------------------------------------------

def transition_status(reg_id, new_status, priority_label=None, station_id=None):
    """Apply a validated lifecycle transition and write history where needed."""
    registration = db.session.get(Registrations, reg_id)
    if registration is None:
        raise QueueError('Registration not found.')

    allowed = ALLOWED_TRANSITIONS.get(registration.status, set())
    if new_status not in allowed:
        raise InvalidTransitionError(
            f'Cannot change status from {registration.status} to {new_status}.')

    now = utcnow()
    values = {'status': new_status}

    if new_status == STATUS_WAITING:
        if registration.checked_in_at is None:
            values['checked_in_at'] = now
        if priority_label in PRIORITY_WEIGHTS:
            values['priority_label'] = priority_label
        chosen_station = station_id or registration.station_id
        if chosen_station is None:
            chosen_station = first_station(registration.camp).id
        station = db.session.get(Station, chosen_station)
        if (station is None or station.camp_id != registration.camp_id
                or not station.is_active):
            raise QueueError('Station not found for this camp.')
        values['station_id'] = chosen_station

    elif new_status == STATUS_CALLED:
        values['called_at'] = now
        if registration.station_id is None:
            values['station_id'] = first_station(registration.camp).id

    elif new_status == STATUS_IN_CONSULTATION:
        values['consultation_started_at'] = now

    elif new_status in (STATUS_COMPLETED, STATUS_NO_SHOW):
        values['completed_at'] = now

    elif new_status == STATUS_CANCELLED:
        # Cancelled registrations stop counting toward capacity.
        (db.session.query(Camps)
         .filter(Camps.id == registration.camp_id, Camps.booked_count > 0)
         .update(
             {Camps.booked_count: Camps.booked_count - 1},
             synchronize_session=False,
         ))
        if registration.slot_start is not None:
            (db.session.query(CampSlot)
             .filter(
                 CampSlot.camp_id == registration.camp_id,
                 CampSlot.start_time == registration.slot_start,
                 CampSlot.booked_count > 0,
             )
             .update(
                 {CampSlot.booked_count: CampSlot.booked_count - 1},
                 synchronize_session=False,
             ))

    updated = (db.session.query(Registrations)
               .filter(
                   Registrations.id == reg_id,
                   Registrations.status == registration.status,
               )
               .update(values, synchronize_session=False))

    if updated != 1:
        db.session.rollback()
        raise ConflictError('This registration changed. Please try again.')

    if new_status in (STATUS_COMPLETED, STATUS_NO_SHOW):
        visit_station_id = registration.station_id
        if visit_station_id is None:
            visit_station_id = first_station(registration.camp).id
        db.session.add(StationVisit(
            registration_id=registration.id,
            station_id=visit_station_id,
            called_at=registration.called_at or registration.checked_in_at,
            consultation_started_at=registration.consultation_started_at,
            completed_at=now,
            outcome=(STATUS_COMPLETED if new_status == STATUS_COMPLETED
                     else STATUS_NO_SHOW),
        ))

    db.session.commit()
    return db.session.get(Registrations, reg_id)


def check_in(reg_id, priority_label='Normal', station_id=None):
    return transition_status(
        reg_id, STATUS_WAITING,
        priority_label=priority_label,
        station_id=station_id,
    )


def recall(reg_id):
    now = utcnow()
    updated = (db.session.query(Registrations)
               .filter(
                   Registrations.id == reg_id,
                   Registrations.status == STATUS_CALLED,
               )
               .update({Registrations.called_at: now}, synchronize_session=False))
    if updated != 1:
        db.session.rollback()
        raise InvalidTransitionError('Only a called registration can be recalled.')
    db.session.commit()
    return db.session.get(Registrations, reg_id)


def start_consultation(reg_id):
    updated = (db.session.query(Registrations)
               .filter(
                   Registrations.id == reg_id,
                   Registrations.status == STATUS_CALLED,
               )
                .update({
                    Registrations.status: STATUS_IN_CONSULTATION,
                    Registrations.consultation_started_at: utcnow(),
                },
                        synchronize_session=False))
    if updated != 1:
        db.session.rollback()
        raise InvalidTransitionError(
            'Only a called registration can start a consultation.')
    db.session.commit()
    return db.session.get(Registrations, reg_id)


def complete(reg_id):
    return transition_status(reg_id, STATUS_COMPLETED)


def no_show(reg_id):
    return transition_status(reg_id, STATUS_NO_SHOW)


def cancel(reg_id):
    return transition_status(reg_id, STATUS_CANCELLED)


def call_next(camp_id, station_id=None):
    """Atomically call the next waiting registration at a station.

    Two simultaneous callers can never receive the same registration: the
    UPDATE is conditional on status='Waiting', and a losing caller retries with
    a fresh query.
    """
    camp = db.session.get(Camps, camp_id)
    if camp is None:
        raise QueueError('Camp not found.')

    if station_id is None:
        station = first_station(camp)
        station_id = station.id
    else:
        station = db.session.get(Station, station_id)
        if (station is None or station.camp_id != camp_id
                or not station.is_active):
            raise QueueError('Station not found for this camp.')

    for attempt in range(5):
        try:
            candidate = waiting_query(camp_id, station_id).first()
            if candidate is None:
                db.session.commit()
                return None

            now = utcnow()
            updated = (db.session.query(Registrations)
                       .filter(
                           Registrations.id == candidate.id,
                           Registrations.status == STATUS_WAITING,
                           or_(
                               Registrations.station_id == station_id,
                               Registrations.station_id.is_(None),
                           ),
                       )
                       .update(
                           {
                               Registrations.status: STATUS_CALLED,
                               Registrations.called_at: now,
                               Registrations.station_id: station_id,
                           },
                           synchronize_session=False,
                       ))
            if updated == 1:
                db.session.commit()
                return db.session.get(Registrations, candidate.id)

            db.session.rollback()
        except OperationalError as exc:
            db.session.rollback()
            if not _is_locked_error(exc) or attempt >= 4:
                raise

        _sleep_before_retry(attempt)

    raise ConflictError('The queue is busy. Please try again.')


def send_to_next_station(reg_id):
    """Complete the current station visit and move the patient to the next one."""
    registration = db.session.get(Registrations, reg_id)
    if registration is None:
        raise QueueError('Registration not found.')
    if registration.status != STATUS_IN_CONSULTATION:
        raise InvalidTransitionError(
            'Only an in-consultation registration can be sent to the next station.')

    camp = registration.camp
    current = registration.station or first_station(camp)
    following = next_active_station(camp, current)
    if following is None:
        return complete(reg_id), None

    now = utcnow()
    updated = (db.session.query(Registrations)
               .filter(
                   Registrations.id == registration.id,
                   Registrations.status == STATUS_IN_CONSULTATION,
               )
               .update(
                   {
                       Registrations.status: STATUS_WAITING,
                       Registrations.station_id: following.id,
                       Registrations.checked_in_at: now,
                        Registrations.called_at: None,
                        Registrations.consultation_started_at: None,
                        Registrations.completed_at: None,
                   },
                   synchronize_session=False,
               ))
    if updated != 1:
        db.session.rollback()
        raise ConflictError('This registration changed. Please try again.')

    db.session.add(StationVisit(
        registration_id=registration.id,
        station_id=current.id,
        called_at=registration.called_at or registration.checked_in_at,
        consultation_started_at=registration.consultation_started_at,
        completed_at=now,
        outcome=STATUS_COMPLETED,
    ))
    db.session.commit()
    return db.session.get(Registrations, registration.id), following


# ---------------------------------------------------------------------------
# Read helpers
# ---------------------------------------------------------------------------

def people_ahead(registration):
    if registration.status != STATUS_WAITING:
        return 0
    waiting = waiting_query(registration.camp_id, registration.station_id).all()
    for index, candidate in enumerate(waiting):
        if candidate.id == registration.id:
            return index
    return len(waiting)


def estimate_wait(camp_id, station_id, ahead):
    """Estimate wait in minutes using recent completed station visits."""
    if ahead is None:
        return 0

    sample_size = current_app.config.get('ETA_SAMPLE_SIZE', 20)
    default_minutes = current_app.config.get('DEFAULT_SERVICE_MINUTES', 5)

    visits = (db.session.query(StationVisit)
              .filter(
                  StationVisit.station_id == station_id,
                  StationVisit.outcome == STATUS_COMPLETED,
                  StationVisit.called_at.isnot(None),
                  StationVisit.completed_at.isnot(None),
              )
              .order_by(StationVisit.completed_at.desc())
              .limit(sample_size)
              .all())

    durations = [
        (visit.completed_at - (visit.consultation_started_at or visit.called_at)).total_seconds() / 60.0
        for visit in visits
        if visit.completed_at > (visit.consultation_started_at or visit.called_at)
    ]
    if len(durations) < 3:
        average = default_minutes
    else:
        average = sum(durations) / len(durations)

    station = db.session.get(Station, station_id) if station_id else None
    counters = max((station.active_counters if station else 1), 1)
    serving = (db.session.query(Registrations)
               .filter(
                   Registrations.camp_id == camp_id,
                   Registrations.station_id == station_id,
                   Registrations.status.in_([STATUS_CALLED, STATUS_IN_CONSULTATION]),
               ).count())
    # Include occupied service positions; the first waiting patient must not
    # see zero merely because everyone ahead has already been called.
    return math.ceil(max(ahead + serving, 0) * average / counters)


def registration_status(registration):
    """Return the patient-facing status payload for one registration."""
    ahead = 0
    eta = None

    if registration.status == STATUS_WAITING:
        ahead = people_ahead(registration)
        eta = estimate_wait(
            registration.camp_id, registration.station_id, ahead)
    elif registration.status in (STATUS_CALLED, STATUS_IN_CONSULTATION):
        ahead = 0
        eta = 0
    elif registration.status in FINAL_STATUSES:
        ahead = 0
        eta = None
    elif registration.status == STATUS_REGISTERED:
        ahead = 0
        eta = None

    return {
        'id': registration.id,
        'camp_id': registration.camp_id,
        'camp_title': registration.camp.title if registration.camp else '',
        'queue_number': registration.queue_label,
        'status': registration.status,
        'priority_label': registration.priority_label,
        'station': registration.station.name if registration.station else None,
        'people_ahead': ahead,
        'eta_minutes': eta,
    }


def display_data(camp):
    """Per-station data for the public board (no personal information)."""
    data = []
    for station in active_stations(camp):
        now_serving = (db.session.query(Registrations)
                       .filter(
                           Registrations.camp_id == camp.id,
                           Registrations.station_id == station.id,
                           Registrations.status.in_(
                               [STATUS_CALLED, STATUS_IN_CONSULTATION]),
                       )
                       .order_by(Registrations.called_at.asc(),
                                 Registrations.id.asc())
                       .all())
        next_up = waiting_query(camp.id, station.id).limit(5).all()
        waiting_count = waiting_query(camp.id, station.id).count()
        data.append({
            'station': station,
            'now_serving': now_serving,
            'next_up': next_up,
            'waiting_count': waiting_count,
        })
    return data


def public_queue_payload(camp):
    return {
        'camp': {
            'id': camp.id,
            'title': camp.title,
            'prefix': camp.queue_prefix,
        },
        'stations': [
            {
                'id': block['station'].id,
                'name': block['station'].name,
                'now_serving': [r.queue_label for r in block['now_serving']],
                'next_up': [r.queue_label for r in block['next_up']],
                'waiting_count': block['waiting_count'],
            }
            for block in display_data(camp)
        ],
    }


def staff_queue_data(camp):
    """Data used by the staff console and the authenticated staff API."""
    not_checked_in = (db.session.query(Registrations)
                      .filter(
                          Registrations.camp_id == camp.id,
                          Registrations.status == STATUS_REGISTERED,
                      )
                      .order_by(Registrations.queue_number.asc())
                      .all())

    stations = []
    for station in active_stations(camp):
        now_serving = (db.session.query(Registrations)
                       .filter(
                           Registrations.camp_id == camp.id,
                           Registrations.station_id == station.id,
                           Registrations.status.in_(
                               [STATUS_CALLED, STATUS_IN_CONSULTATION]),
                       )
                       .order_by(Registrations.called_at.asc(),
                                 Registrations.id.asc())
                       .all())
        stations.append({
            'station': station,
            'waiting': waiting_query(camp.id, station.id).all(),
            'now_serving': now_serving,
            'next_station': next_active_station(camp, station),
        })

    return {
        'camp': camp,
        'not_checked_in': not_checked_in,
        'stations': stations,
    }


def staff_queue_payload(camp):
    data = staff_queue_data(camp)
    return {
        'camp': {'id': camp.id, 'title': camp.title},
        'not_checked_in': [
            {
                'id': r.id,
                'queue_number': r.queue_label,
                'name': r.name,
                'phone': r.phone,
                'priority_label': r.priority_label,
                'status': r.status,
            }
            for r in data['not_checked_in']
        ],
        'stations': [
            {
                'id': block['station'].id,
                'name': block['station'].name,
                'waiting_count': len(block['waiting']),
                'waiting': [
                    {
                        'id': r.id,
                        'queue_number': r.queue_label,
                        'name': r.name,
                        'priority_label': r.priority_label,
                    }
                    for r in block['waiting']
                ],
                'now_serving': [
                    {
                        'id': r.id,
                        'queue_number': r.queue_label,
                        'name': r.name,
                        'status': r.status,
                        'station': block['station'].name,
                    }
                    for r in block['now_serving']
                ],
            }
            for block in data['stations']
        ],
    }
