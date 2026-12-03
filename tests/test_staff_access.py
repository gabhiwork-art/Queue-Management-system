import pytest

from app import queue_service
from app.models import Camps, Employees, Registrations, db


@pytest.fixture()
def restricted_patient(app, camp_id):
    with app.app_context():
        patient = queue_service.create_registration(
            db.session.get(Camps, camp_id), 'Private patient',
            'private@example.com', '1234567890')
        return patient.id


def test_staff_lists_only_assigned_camps(staff_client, admin_client, client,
                                         app, assigned_camp_id, make_camp):
    other_id = make_camp(title='Unassigned secret camp')
    with app.app_context():
        for camp_id, name in [(assigned_camp_id, 'Assigned patient'),
                              (other_id, 'Hidden patient')]:
            queue_service.create_registration(
                db.session.get(Camps, camp_id), name, '', None)
    body = staff_client.get('/home/events').get_data(as_text=True)
    assert 'Free Health Camp' in body
    assert 'Unassigned secret camp' not in body
    body = staff_client.get('/staff/registrations').get_data(as_text=True)
    assert 'Assigned patient' in body
    assert 'Hidden patient' not in body
    for browser in (admin_client, client):
        assert 'Unassigned secret camp' in browser.get(
            '/home/events').get_data(as_text=True)
    assert 'Hidden patient' in admin_client.get(
        '/staff/registrations').get_data(as_text=True)


@pytest.mark.parametrize('action', [
    'status', 'check-in', 'recall', 'start', 'complete', 'no-show',
    'cancel', 'send-next',
])
def test_unassigned_registration_actions_rejected(
        staff_client, app, restricted_patient, make_camp, action):
    assigned_camp_id = make_camp()
    with app.app_context():
        camp = db.session.get(Camps, assigned_camp_id)
        camp.staff_members.append(
            Employees.query.filter_by(role='staff').one())
        db.session.commit()
    response = staff_client.post(
        f'/staff/registrations/{restricted_patient}/{action}',
        data={'status': 'Waiting', 'camp_id': assigned_camp_id})
    assert response.status_code == 403
    with app.app_context():
        assert db.session.get(Registrations, restricted_patient).status == 'Registered'


def test_unassigned_camp_pages_and_actions_rejected(
        staff_client, app, camp_id, restricted_patient):
    for path in [
        f'/staff/camps/{camp_id}/queue',
        f'/staff/camps/{camp_id}/walk-in',
        f'/staff/registrations/{restricted_patient}/slip',
        f'/api/camps/{camp_id}/staff-queue',
    ]:
        assert staff_client.get(path).status_code == 403, path
    assert staff_client.post(f'/staff/camps/{camp_id}/walk-in',
                             data={'name': 'Intruder'}).status_code == 403
    assert staff_client.post(
        f'/staff/camps/{camp_id}/queue/call-next').status_code == 403
    with app.app_context():
        assert Registrations.query.filter_by(camp_id=camp_id).count() == 1


def test_assignment_removal_takes_effect_immediately(
        staff_client, app, assigned_camp_id):
    url = f'/staff/camps/{assigned_camp_id}/queue'
    assert staff_client.get(url).status_code == 200
    with app.app_context():
        camp = db.session.get(Camps, assigned_camp_id)
        camp.staff_members.clear()
        db.session.commit()
    assert staff_client.get(url).status_code == 403
    assert staff_client.get(
        f'/api/camps/{assigned_camp_id}/staff-queue').status_code == 403


def test_assigned_staff_can_check_in_and_read_slip(staff_client, app,
                                                 assigned_camp_id):
    with app.app_context():
        r = queue_service.create_registration(
            db.session.get(Camps, assigned_camp_id), 'Allowed', '', None)
        reg_id = r.id
    assert staff_client.post(
        f'/staff/registrations/{reg_id}/check-in').status_code == 302
    assert staff_client.get(
        f'/staff/registrations/{reg_id}/slip').status_code == 200
    with app.app_context():
        assert db.session.get(Registrations, reg_id).status == 'Waiting'


def test_staff_cannot_create_camp(staff_client, app):
    assert staff_client.get('/home/events/add_event').status_code == 403
    response = staff_client.post('/home/events/add_event', data={
        'title': 'Staff created camp', 'date': '2026-12-10',
        'description': 'Created by staff',
    })
    assert response.status_code == 403
    with app.app_context():
        assert Camps.query.filter_by(title='Staff created camp').first() is None
    assert '/home/events/add_event' not in staff_client.get(
        '/home/events').get_data(as_text=True)


def test_admin_can_create_camp(admin_client, app):
    assert admin_client.get('/home/events/add_event').status_code == 200
    response = admin_client.post('/home/events/add_event', data={
        'title': 'Admin created camp', 'date': '2026-12-10',
        'description': 'Created by admin',
    })
    assert response.status_code == 302
    with app.app_context():
        assert Camps.query.filter_by(title='Admin created camp').one()
