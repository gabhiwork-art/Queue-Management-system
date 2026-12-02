import queue
import threading
from datetime import datetime, timedelta

import pytest

from app import queue_service
from app.models import CampSlot, Camps, Registrations, Station, StationVisit, db


def _create(app, camp_id, name, phone=None, priority='Normal',
            check_in=True, checked_in_at=None):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        registration = queue_service.create_registration(
            camp, name, f'{name.lower()}@example.com', phone)
        if check_in:
            queue_service.check_in(registration.id, priority_label=priority)
        if checked_in_at is not None:
            (db.session.query(Registrations)
             .filter_by(id=registration.id)
             .update({'checked_in_at': checked_in_at}))
            db.session.commit()
        return registration.id


def _station_id(app, camp_id):
    with app.app_context():
        return (Station.query
                .filter_by(camp_id=camp_id, is_active=True)
                .order_by(Station.sequence.asc(), Station.id.asc())
                .first().id)


def test_queue_numbers_and_labels(app, camp_id):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        first = queue_service.create_registration(
            camp, 'Alice', 'alice@example.com', '1111111111')
        second = queue_service.create_registration(
            camp, 'Bob', 'bob@example.com', '2222222222')

        assert first.queue_number == 1
        assert second.queue_number == 2
        assert first.queue_label == 'A-001'
        assert second.queue_label == 'A-002'

        with pytest.raises(queue_service.DuplicatePhoneError):
            queue_service.create_registration(
                camp, 'Alice again', 'alice2@example.com', '1111111111')

        assert Registrations.query.filter_by(camp_id=camp_id).count() == 2


def test_custom_queue_prefix(app, make_camp):
    camp_id = make_camp(queue_prefix='B')
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        registration = queue_service.create_registration(
            camp, 'Alice', 'alice@example.com', '1111111111')
        assert registration.queue_label == 'B-001'


def test_lifecycle_transitions_and_station_visit(app, camp_id):
    registration_id = _create(app, camp_id, 'Alice', '1111111111')

    with app.app_context():
        registration = db.session.get(Registrations, registration_id)
        assert registration.status == queue_service.STATUS_WAITING
        assert registration.checked_in_at is not None

        with pytest.raises(queue_service.InvalidTransitionError):
            queue_service.complete(registration_id)

        called = queue_service.call_next(camp_id)
        assert called.id == registration_id
        assert called.status == queue_service.STATUS_CALLED
        assert called.called_at is not None

        old_called_at = called.called_at
        recalled = queue_service.recall(registration_id)
        assert recalled.status == queue_service.STATUS_CALLED
        assert recalled.called_at >= old_called_at

        in_consultation = queue_service.start_consultation(registration_id)
        assert in_consultation.status == queue_service.STATUS_IN_CONSULTATION

        completed = queue_service.complete(registration_id)
        assert completed.status == queue_service.STATUS_COMPLETED
        assert completed.completed_at is not None

        visit = StationVisit.query.filter_by(
            registration_id=registration_id).one()
        assert visit.outcome == queue_service.STATUS_COMPLETED
        assert visit.station_id is not None

        with pytest.raises(queue_service.InvalidTransitionError):
            queue_service.cancel(registration_id)


def test_no_show_writes_station_visit(app, camp_id):
    registration_id = _create(app, camp_id, 'Alice', '1111111111')

    with app.app_context():
        queue_service.call_next(camp_id)
        registration = queue_service.no_show(registration_id)
        assert registration.status == queue_service.STATUS_NO_SHOW

        visit = StationVisit.query.filter_by(
            registration_id=registration_id).one()
        assert visit.outcome == queue_service.STATUS_NO_SHOW


def test_priority_then_check_in_time_then_id_ordering(app, camp_id):
    start = datetime(2026, 1, 1, 10, 0)
    alice = _create(app, camp_id, 'Alice', '1111111111', 'Normal',
                    checked_in_at=start)
    bob = _create(app, camp_id, 'Bob', '2222222222', 'Senior citizen',
                  checked_in_at=start + timedelta(minutes=5))
    cara = _create(app, camp_id, 'Cara', '3333333333', 'Emergency',
                   checked_in_at=start + timedelta(minutes=10))
    dave = _create(app, camp_id, 'Dave', '4444444444', 'Normal',
                   checked_in_at=start - timedelta(minutes=5))

    with app.app_context():
        station_id = _station_id(app, camp_id)
        waiting = queue_service.waiting_query(camp_id, station_id).all()
        assert [registration.name for registration in waiting] == [
            'Cara', 'Bob', 'Dave', 'Alice']

    assert alice != bob != cara != dave


def test_eta_uses_default_then_recent_completed_visits(app, camp_id):
    registration_id = _create(app, camp_id, 'Alice', '1111111111')

    with app.app_context():
        station_id = _station_id(app, camp_id)
        assert queue_service.estimate_wait(camp_id, station_id, 0) == 0
        assert queue_service.estimate_wait(camp_id, station_id, 3) == 15

        now = queue_service.utcnow()
        for _ in range(3):
            db.session.add(StationVisit(
                registration_id=registration_id,
                station_id=station_id,
                called_at=now - timedelta(minutes=10),
                completed_at=now,
                outcome=queue_service.STATUS_COMPLETED,
            ))
        db.session.commit()

        assert queue_service.estimate_wait(camp_id, station_id, 2) == 20

        station = db.session.get(Station, station_id)
        station.active_counters = 2
        db.session.commit()
        assert queue_service.estimate_wait(camp_id, station_id, 4) == 20


def test_next_station_handles_duplicate_sequences(app, camp_id):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        main = (Station.query.filter_by(camp_id=camp_id)
                .order_by(Station.sequence.asc(), Station.id.asc())
                .first())
        second = Station(
            camp_id=camp_id,
            name='Lab',
            sequence=main.sequence,
            active_counters=1,
            is_active=True,
        )
        db.session.add(second)
        db.session.commit()

        assert queue_service.next_active_station(camp, main).id == second.id
        assert queue_service.next_active_station(camp, second) is None


def test_call_next_returns_each_waiting_person_once(app, camp_id):
    first = _create(app, camp_id, 'Alice', '1111111111')
    second = _create(app, camp_id, 'Bob', '2222222222')

    with app.app_context():
        called_first = queue_service.call_next(camp_id)
        called_second = queue_service.call_next(camp_id)
        called_none = queue_service.call_next(camp_id)

        assert {called_first.id, called_second.id} == {first, second}
        assert called_none is None
        assert Registrations.query.filter_by(
            camp_id=camp_id,
            status=queue_service.STATUS_CALLED,
        ).count() == 2


def test_call_next_is_atomic_under_concurrency(app, camp_id):
    first = _create(app, camp_id, 'Alice', '1111111111')
    second = _create(app, camp_id, 'Bob', '2222222222')
    station_id = _station_id(app, camp_id)

    barrier = threading.Barrier(2)
    results = queue.Queue()
    errors = queue.Queue()

    def worker():
        with app.app_context():
            barrier.wait()
            try:
                registration = queue_service.call_next(camp_id, station_id)
                results.put(registration.id if registration else None)
            except Exception as exc:  # pragma: no cover - failure detail
                errors.put(repr(exc))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    failures = []
    while not errors.empty():
        failures.append(errors.get())
    called_ids = []
    while not results.empty():
        called_ids.append(results.get())

    assert failures == []
    assert len(called_ids) == 2
    assert set(called_ids) == {first, second}


def test_capacity_and_slot_counters(app, make_camp):
    camp_id = make_camp(
        capacity=2,
        start_time=datetime.strptime('09:00', '%H:%M').time(),
        end_time=datetime.strptime('10:00', '%H:%M').time(),
        slot_minutes=30,
        slot_capacity=1,
    )

    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        options = queue_service.get_slot_options(camp)
        assert [option['label'] for option in options] == ['9:00 AM', '9:30 AM']

        first_slot = options[0]['start']
        second_slot = options[1]['start']

        first = queue_service.create_registration(
            camp, 'Alice', 'alice@example.com', '1111111111',
            slot_start=first_slot)
        assert first.queue_label == 'A-001'

        with pytest.raises(queue_service.SlotCapacityError):
            queue_service.create_registration(
                camp, 'Bob', 'bob@example.com', '2222222222',
                slot_start=first_slot)

        second = queue_service.create_registration(
            camp, 'Bob', 'bob@example.com', '2222222222',
            slot_start=second_slot)

        with pytest.raises(queue_service.CapacityError):
            queue_service.create_registration(
                camp, 'Cara', 'cara@example.com', '3333333333',
                slot_start=second_slot)

        queue_service.cancel(second.id)

        slot = (CampSlot.query
                .filter_by(camp_id=camp_id, start_time=second_slot)
                .one())
        assert slot.booked_count == 0

        third = queue_service.create_registration(
            camp, 'Cara', 'cara@example.com', '3333333333',
            slot_start=second_slot)
        assert third.queue_number == 3

        assert db.session.get(Camps, camp_id).booked_count == 2


def test_walk_in_counts_toward_capacity_and_can_override(app, make_camp):
    camp_id = make_camp(capacity=1)

    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        queue_service.create_registration(
            camp, 'Alice', 'alice@example.com', '1111111111')

        with pytest.raises(queue_service.CapacityError):
            queue_service.create_registration(
                camp, 'Walk-in', '', None, is_walk_in=True)

        walk_in = queue_service.create_registration(
            camp, 'Walk-in', '', None, is_walk_in=True,
            override_capacity=True)
        assert walk_in.status == queue_service.STATUS_WAITING
        assert walk_in.is_walk_in is True
        assert walk_in.checked_in_at is not None
        assert walk_in.station_id is not None
        assert db.session.get(Camps, camp_id).booked_count == 2


def test_capacity_last_spot_race(app, make_camp):
    camp_id = make_camp(capacity=1)
    barrier = threading.Barrier(2)
    results = queue.Queue()
    errors = queue.Queue()

    def worker(name, phone):
        with app.app_context():
            camp = db.session.get(Camps, camp_id)
            barrier.wait()
            try:
                queue_service.create_registration(
                    camp, name, f'{name.lower()}@example.com', phone)
                results.put('created')
            except queue_service.CapacityError:
                results.put('full')
            except Exception as exc:  # pragma: no cover - failure detail
                errors.put(repr(exc))

    threads = [
        threading.Thread(target=worker, args=('Alice', '1111111111')),
        threading.Thread(target=worker, args=('Bob', '2222222222')),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    failures = []
    while not errors.empty():
        failures.append(errors.get())
    outcomes = []
    while not results.empty():
        outcomes.append(results.get())

    assert failures == []
    assert sorted(outcomes) == ['created', 'full']

    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 1
        assert db.session.get(Camps, camp_id).booked_count == 1
