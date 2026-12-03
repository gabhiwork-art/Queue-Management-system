from datetime import timedelta

import pytest

from app import queue_service as service
from app.models import Camps, Employees, Registrations, Station, StationVisit, db


def test_consultation_duration_excludes_recalls(app, camp_id, monkeypatch):
    with app.app_context():
        now = service.utcnow()
        camp = db.session.get(Camps, camp_id)
        r = service.create_registration(camp, 'Timing', '', None, is_walk_in=True)
        service.call_next(camp_id)
        monkeypatch.setattr(service, 'utcnow', lambda: now + timedelta(minutes=2))
        service.recall(r.id)
        monkeypatch.setattr(service, 'utcnow', lambda: now + timedelta(minutes=3))
        service.transition_status(r.id, service.STATUS_IN_CONSULTATION)
        monkeypatch.setattr(service, 'utcnow', lambda: now + timedelta(minutes=9))
        service.complete(r.id)
        visit = StationVisit.query.filter_by(registration_id=r.id).one()
        assert visit.completed_at - visit.consultation_started_at == timedelta(minutes=6)


def test_eta_includes_occupied_counter(app, camp_id):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        service.create_registration(camp, 'Serving', '', None, is_walk_in=True)
        waiting = service.create_registration(camp, 'Waiting', '', None, is_walk_in=True)
        serving = service.call_next(camp_id)
        assert service.registration_status(waiting)['people_ahead'] == 0
        assert service.registration_status(waiting)['eta_minutes'] == 5
        service.no_show(serving.id)
        assert service.registration_status(waiting)['eta_minutes'] == 0


def test_check_in_rejects_other_camp_station(app, camp_id, make_camp):
    other_id = make_camp()
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        r = service.create_registration(camp, 'Patient', '', None)
        other = Station.query.filter_by(camp_id=other_id).one()
        with pytest.raises(service.QueueError):
            service.check_in(r.id, station_id=other.id)
        assert db.session.get(Registrations, r.id).status == service.STATUS_REGISTERED


def test_assignment_invalid_ids_do_not_crash(admin_client, app, camp_id):
    for value in ['invalid', '999999']:
        response = admin_client.post(
            f'/home/events/{camp_id}/assign', data={'staff_ids': value},
            follow_redirects=True)
        assert response.status_code == 200
        assert 'Choose valid staff' in response.get_data(as_text=True)
    with app.app_context():
        admin_id = Employees.query.filter_by(role='admin').one().id
    response = admin_client.post(
        f'/home/events/{camp_id}/assign', data={'staff_ids': str(admin_id)},
        follow_redirects=True)
    assert 'Choose valid staff' in response.get_data(as_text=True)


def test_booked_schedule_cannot_be_removed(admin_client, app, make_camp):
    from datetime import time

    camp_id = make_camp(start_time=time(9), end_time=time(10),
                        slot_minutes=30, slot_capacity=2)
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        slot = service.get_slot_options(camp)[0]['start']
        service.create_registration(camp, 'Booked', '', None, slot_start=slot)
    response = admin_client.post(f'/home/events/{camp_id}/edit', data={
        'title': 'Edited', 'date': '2026-12-10', 'description': 'Edited',
        'queue_prefix': 'A',
    })
    assert 'Cannot remove or move booked' in response.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Camps, camp_id).has_slots


def test_walk_in_slip_contains_lookup_token(admin_client, app, camp_id):
    response = admin_client.post(f'/staff/camps/{camp_id}/walk-in',
                                 data={'name': 'Walk in'}, follow_redirects=True)
    with app.app_context():
        token = Registrations.query.filter_by(camp_id=camp_id).one().token
    assert token in response.get_data(as_text=True)


def test_blank_token_does_not_reuse_previous_lookup(client, app, camp_id):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        r = service.create_registration(camp, 'Patient', '', None)
        token = r.token
    client.post('/my-camps', data={'token': token})
    response = client.post('/my-camps', data={'token': ''})
    assert 'No registrations found' in response.get_data(as_text=True)
    assert 'registration-card' not in response.get_data(as_text=True)


def test_token_collision_is_regenerated(app, camp_id, monkeypatch):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        first = service.create_registration(camp, 'First', '', None)
        tokens = iter([first.token.lower(), 'abcdef12'])
        monkeypatch.setattr(service.secrets, 'token_hex', lambda _: next(tokens))
        second = service.create_registration(camp, 'Second', '', None)
        assert second.token == 'ABCDEF12'
        assert second.token != first.token


def test_deleted_staff_session_loses_access(staff_client, app, camp_id):
    with app.app_context():
        employee = Employees.query.filter_by(role='staff').one()
        db.session.delete(employee)
        db.session.commit()
    assert staff_client.get(f'/api/camps/{camp_id}/staff-queue').status_code == 403
    assert staff_client.get('/staff/registrations').status_code == 302


def test_demo_seed_repeatable_and_consistent(app, capsys):
    from seed_demo import PREFIX, seed

    with app.app_context():
        seed()
        seed()
        camps = Camps.query.filter(Camps.title.startswith(PREFIX)).all()
        assert len(camps) == 4
        assert Registrations.query.count() == 27
        assert {r.status for r in Registrations.query.all()} == set(service.ALL_STATUSES)
        for camp in camps:
            assert camp.booked_count == camp.registered_count
            for slot in camp.slots:
                assert slot.booked_count == Registrations.query.filter(
                    Registrations.camp_id == camp.id,
                    Registrations.slot_start == slot.start_time,
                    Registrations.status != service.STATUS_CANCELLED,
                ).count()
        shared = Registrations.query.filter_by(phone='9910000001').all()
        assert len(shared) == 2
        assert shared[0].token == shared[1].token
