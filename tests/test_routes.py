from datetime import datetime

from app import queue_service
from app.models import CampSlot, Camps, Employees, Registrations, Station, StationVisit, db


def _register(client, camp_id, name, phone, email=None):
    return client.post(
        f'/camps/{camp_id}/register',
        data={
            'name': name,
            'email': email or f'{name.lower()}@example.com',
            'phone': phone,
        },
        follow_redirects=True,
    )


def test_public_registration_and_my_camps(client, app, camp_id):
    response = _register(client, camp_id, 'Alice', '1111111111')
    assert response.status_code == 200
    assert response.request.path == '/my-camps'
    assert response.history[0].status_code == 302
    assert 'A-001' in response.get_data(as_text=True)
    with app.app_context():
        token = Registrations.query.filter_by(camp_id=camp_id).one().token

    # The token remains visible after the one-time success flash is consumed.
    body = client.get('/my-camps').get_data(as_text=True)
    assert 'Save your token' not in body
    assert 'Your token' in body
    assert token in body

    response = _register(client, camp_id, 'Bob', '2222222222')
    assert 'A-002' in response.get_data(as_text=True)

    with app.app_context():
        registrations = (Registrations.query
                         .filter_by(camp_id=camp_id)
                         .order_by(Registrations.queue_number)
                         .all())
        assert [registration.queue_number for registration in registrations] == [1, 2]
        token = registrations[0].token

    response = client.post('/my-camps', data={'token': token})
    body = response.get_data(as_text=True)
    assert 'A-001' in body
    assert 'Registered' in body

    response = _register(client, camp_id, 'Alice again', '1111111111')
    assert 'already registered' in response.get_data(as_text=True)
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 2


def test_invalid_phone_is_rejected(client, app, camp_id):
    response = _register(client, camp_id, 'Alice', '123')
    assert 'exactly 10 digits' in response.get_data(as_text=True)
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 0


def test_email_is_required(client, app, camp_id):
    response = client.post(
        f'/camps/{camp_id}/register',
        data={'name': 'Alice', 'email': '', 'phone': '1111111111'},
    )
    assert 'Email is required' in response.get_data(as_text=True)
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 0


def test_staff_check_in_and_invalid_transition(admin_client, app, camp_id):
    _register(admin_client, camp_id, 'Alice', '1111111111')
    with app.app_context():
        registration_id = Registrations.query.filter_by(
            camp_id=camp_id).one().id

    response = admin_client.post(
        f'/staff/registrations/{registration_id}/check-in',
        data={'priority_label': 'Senior citizen'},
        follow_redirects=True,
    )
    assert response.status_code == 200

    with app.app_context():
        registration = db.session.get(Registrations, registration_id)
        assert registration.status == queue_service.STATUS_WAITING
        assert registration.priority_label == 'Senior citizen'
        assert registration.checked_in_at is not None

    response = admin_client.post(
        f'/staff/registrations/{registration_id}/status',
        data={'status': queue_service.STATUS_COMPLETED},
        follow_redirects=True,
    )
    assert 'Cannot change status' in response.get_data(as_text=True)


def test_staff_action_does_not_redirect_to_external_referrer(admin_client, app,
                                                              camp_id):
    _register(admin_client, camp_id, 'Alice', '1111111111')
    with app.app_context():
        registration_id = Registrations.query.filter_by(
            camp_id=camp_id).one().id

    response = admin_client.post(
        f'/staff/registrations/{registration_id}/check-in',
        headers={'Referer': 'https://attacker.example/'},
    )

    assert response.status_code == 302
    assert response.headers['Location'].endswith('/staff/registrations')


def test_walk_in_flow(admin_client, app, camp_id):
    response = admin_client.post(
        f'/staff/camps/{camp_id}/walk-in',
        data={
            'name': 'Walk-in Wendy',
            'phone': '',
            'priority_label': 'Emergency',
        },
        follow_redirects=True,
    )
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'A-001' in body
    assert 'Print slip' in body

    with app.app_context():
        registration = Registrations.query.filter_by(camp_id=camp_id).one()
        assert registration.is_walk_in is True
        assert registration.status == queue_service.STATUS_WAITING
        assert registration.priority_label == 'Emergency'
        assert registration.checked_in_at is not None
        assert registration.station_id is not None


def test_walk_in_duplicate_phone(admin_client, app, camp_id):
    _register(admin_client, camp_id, 'Alice', '1111111111')

    response = admin_client.post(
        f'/staff/camps/{camp_id}/walk-in',
        data={'name': 'Walk-in Wendy', 'phone': '1111111111'},
        follow_redirects=True,
    )
    assert 'already registered' in response.get_data(as_text=True)
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 1


def test_walk_in_capacity_and_admin_override(admin_client, staff_client,
                                            app, make_camp):
    camp_id = make_camp(capacity=1)
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        camp.staff_members.append(
            Employees.query.filter_by(role='staff').one())
        db.session.commit()
    _register(admin_client, camp_id, 'Alice', '1111111111')

    response = staff_client.post(
        f'/staff/camps/{camp_id}/walk-in',
        data={'name': 'Walk-in Wendy', 'phone': ''},
        follow_redirects=True,
    )
    assert 'camp is full' in response.get_data(as_text=True).lower()
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 1

    response = admin_client.post(
        f'/staff/camps/{camp_id}/walk-in',
        data={
            'name': 'Walk-in Wendy',
            'phone': '',
            'override_capacity': 'on',
        },
        follow_redirects=True,
    )
    assert 'Print slip' in response.get_data(as_text=True)
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 2
        assert db.session.get(Camps, camp_id).booked_count == 2


def test_token_lookup_is_case_insensitive(client, app, camp_id):
    _register(client, camp_id, 'Alice', '1111111111')
    with app.app_context():
        registration = Registrations.query.filter_by(camp_id=camp_id).one()
        registration.token = registration.token.lower()
        db.session.commit()
        token = registration.token.upper()

    response = client.post('/my-camps', data={'token': token})
    assert 'A-001' in response.get_data(as_text=True)


def test_station_crud(admin_client, staff_client, app, camp_id):
    response = admin_client.get(f'/home/events/{camp_id}/stations')
    assert response.status_code == 200

    response = admin_client.post(
        f'/home/events/{camp_id}/stations/add',
        data={'name': 'Doctor 1', 'sequence': '2', 'active_counters': '2'},
        follow_redirects=True,
    )
    assert response.status_code == 200

    with app.app_context():
        station = Station.query.filter_by(
            camp_id=camp_id, name='Doctor 1').one()
        station_id = station.id
        assert station.sequence == 2
        assert station.active_counters == 2

    admin_client.post(
        f'/home/events/{camp_id}/stations/{station_id}/edit',
        data={
            'name': 'Doctor A',
            'sequence': '3',
            'active_counters': '3',
            'is_active': 'on',
        },
        follow_redirects=True,
    )
    with app.app_context():
        station = db.session.get(Station, station_id)
        assert station.name == 'Doctor A'
        assert station.sequence == 3
        assert station.active_counters == 3
        assert station.is_active is True

    admin_client.post(
        f'/home/events/{camp_id}/stations/{station_id}/toggle',
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Station, station_id).is_active is False
        main = Station.query.filter_by(camp_id=camp_id, name='Main').one()
        main_id = main.id

    # The last active station cannot be deactivated.
    admin_client.post(
        f'/home/events/{camp_id}/stations/{main_id}/toggle',
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Station, main_id).is_active is True

    response = staff_client.get(f'/home/events/{camp_id}/stations')
    assert response.status_code == 302


def test_cannot_deactivate_station_with_waiting_patient(admin_client, app,
                                                        camp_id):
    _register(admin_client, camp_id, 'Alice', '1111111111')
    with app.app_context():
        registration = Registrations.query.filter_by(camp_id=camp_id).one()
        queue_service.check_in(registration.id)
        station = (Station.query.filter_by(camp_id=camp_id)
                   .order_by(Station.sequence.asc(), Station.id.asc())
                   .first())
        station_id = station.id
        db.session.add(Station(
            camp_id=camp_id,
            name='Lab',
            sequence=station.sequence + 1,
            active_counters=1,
            is_active=True,
        ))
        db.session.commit()

    response = admin_client.post(
        f'/home/events/{camp_id}/stations/{station_id}/toggle',
        follow_redirects=True,
    )
    assert 'before deactivating it' in response.get_data(as_text=True)

    with app.app_context():
        assert db.session.get(Station, station_id).is_active is True


def test_send_to_next_station_keeps_queue_number(admin_client, app, camp_id):
    with app.app_context():
        second = Station(camp_id=camp_id, name='Doctor 1', sequence=2,
                         active_counters=1, is_active=True)
        db.session.add(second)
        db.session.commit()
        second_id = second.id

        camp = db.session.get(Camps, camp_id)
        registration = queue_service.create_registration(
            camp, 'Alice', 'alice@example.com', '1111111111')
        queue_service.check_in(registration.id)
        registration_id = registration.id
        queue_number = registration.queue_number

    with app.app_context():
        queue_service.call_next(camp_id)
        queue_service.start_consultation(registration_id)

    response = admin_client.post(
        f'/staff/registrations/{registration_id}/send-next',
        data={'camp_id': camp_id},
        follow_redirects=True,
    )
    assert response.status_code == 200

    with app.app_context():
        registration = db.session.get(Registrations, registration_id)
        assert registration.status == queue_service.STATUS_WAITING
        assert registration.station_id == second_id
        assert registration.queue_number == queue_number
        assert registration.called_at is None
        assert registration.completed_at is None
        visits = StationVisit.query.filter_by(
            registration_id=registration_id).all()
        assert len(visits) == 1
        assert visits[0].outcome == queue_service.STATUS_COMPLETED

    with app.app_context():
        queue_service.call_next(camp_id, second_id)
        queue_service.start_consultation(registration_id)
        completed = queue_service.complete(registration_id)
        assert completed.status == queue_service.STATUS_COMPLETED


def test_display_board_contains_queue_numbers_only(client, app, camp_id):
    _register(client, camp_id, 'Alice', '1111111111')
    with app.app_context():
        registration_id = Registrations.query.filter_by(
            camp_id=camp_id).one().id
        queue_service.check_in(registration_id)
        queue_service.call_next(camp_id)

    response = client.get(f'/camps/{camp_id}/display')
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'A-001' in body
    assert 'Alice' not in body
    assert '1111111111' not in body


def test_new_pages_render(admin_client, app, camp_id):
    _register(admin_client, camp_id, 'Alice', '1111111111')
    with app.app_context():
        registration_id = Registrations.query.filter_by(
            camp_id=camp_id).one().id

    urls = [
        f'/home/events/{camp_id}/edit',
        f'/home/events/{camp_id}/stations',
        f'/staff/camps/{camp_id}/queue',
        f'/staff/camps/{camp_id}/walk-in',
        f'/camps/{camp_id}/display',
        f'/staff/registrations/{registration_id}/slip',
        f'/api/camps/{camp_id}/queue',
        f'/api/camps/{camp_id}/staff-queue',
    ]
    for url in urls:
        response = admin_client.get(url)
        assert response.status_code == 200, url


def test_edit_camp_and_slots(admin_client, client, app, camp_id):
    response = admin_client.post(
        f'/home/events/{camp_id}/edit',
        data={
            'title': 'Free Health Camp',
            'date': '2026-12-10',
            'description': 'General checkup',
            'queue_prefix': 'A',
            'capacity': '5',
            'start_time': '09:00',
            'end_time': '10:00',
            'slot_minutes': '30',
            'slot_capacity': '1',
        },
        follow_redirects=True,
    )
    assert response.status_code == 200

    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        assert camp.capacity == 5
        assert camp.start_time == datetime.strptime('09:00', '%H:%M').time()
        assert CampSlot.query.filter_by(camp_id=camp_id).count() == 2
        first_slot = (CampSlot.query
                      .filter_by(camp_id=camp_id)
                      .order_by(CampSlot.start_time)
                      .first())
        first_slot_value = first_slot.start_time.isoformat()

    response = client.get(f'/camps/{camp_id}/register')
    body = response.get_data(as_text=True)
    assert 'Time slot' in body
    assert '9:00 AM' in body
    assert '9:30 AM' in body

    response = client.post(
        f'/camps/{camp_id}/register',
        data={
            'name': 'Alice',
            'email': 'alice@example.com',
            'phone': '1111111111',
            'slot_start': first_slot_value,
        },
        follow_redirects=True,
    )
    assert 'A-001' in response.get_data(as_text=True)

    response = client.post(
        f'/camps/{camp_id}/register',
        data={
            'name': 'Bob',
            'email': 'bob@example.com',
            'phone': '2222222222',
            'slot_start': first_slot_value,
        },
        follow_redirects=True,
    )
    assert 'slot is full' in response.get_data(as_text=True).lower()

    with app.app_context():
        slot = (CampSlot.query
                .filter_by(camp_id=camp_id, start_time=datetime.fromisoformat(
                    first_slot_value))
                .one())
        assert slot.booked_count == 1
