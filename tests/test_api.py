import json

from app import queue_service
from app.models import Camps, Registrations, db


def _seed_waiting(app, camp_id, names):
    tokens = {}
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        for index, name in enumerate(names, start=1):
            registration = queue_service.create_registration(
                camp, name, f'{name.lower()}@example.com', f'111111111{index}')
            queue_service.check_in(registration.id)
            tokens[name] = registration.token
    return tokens


def test_public_queue_api_is_privacy_safe(client, app, camp_id):
    _seed_waiting(app, camp_id, ['Alice', 'Bob', 'Cara'])

    with app.app_context():
        queue_service.call_next(camp_id)

    response = client.get(f'/api/camps/{camp_id}/queue')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['camp']['id'] == camp_id
    station = payload['stations'][0]
    assert station['name'] == 'Main'
    assert station['now_serving'] == ['A-001']
    assert station['next_up'] == ['A-002', 'A-003']
    assert station['waiting_count'] == 2

    raw = json.dumps(payload)
    for private_value in ['Alice', 'Bob', 'Cara', '1111111111', '@example.com']:
        assert private_value not in raw


def test_public_queue_api_404_for_missing_camp(client):
    response = client.get('/api/camps/99999/queue')
    assert response.status_code == 404
    assert response.get_json()['error'] == 'Camp not found.'


def test_registration_status_api_by_token(client, app, camp_id):
    tokens = _seed_waiting(app, camp_id, ['Alice', 'Bob', 'Cara'])

    response = client.get('/api/registrations/status',
                          query_string={'token': tokens['Cara']})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['queue_number'] == 'A-003'
    assert payload['status'] == queue_service.STATUS_WAITING
    assert payload['station'] == 'Main'
    assert payload['people_ahead'] == 2
    assert payload['eta_minutes'] == 10
    assert len(payload['registrations']) == 1

    raw = json.dumps(payload)
    for private_value in ['Cara', '1111111113', '@example.com']:
        assert private_value not in raw

    assert client.get('/api/registrations/status').status_code == 400
    response = client.get('/api/registrations/status',
                          query_string={'token': 'NOPE'})
    assert response.status_code == 404


def test_staff_queue_api_requires_staff_login(staff_client, client,
                                              app, assigned_camp_id):
    camp_id = assigned_camp_id
    _seed_waiting(app, camp_id, ['Alice'])

    response = client.get(f'/api/camps/{camp_id}/staff-queue')
    assert response.status_code == 403

    response = staff_client.get(f'/api/camps/{camp_id}/staff-queue')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['camp']['id'] == camp_id
    assert payload['stations'][0]['waiting'][0]['name'] == 'Alice'
    assert payload['stations'][0]['waiting'][0]['queue_number'] == 'A-001'


def test_api_endpoints_are_get_only(client, camp_id):
    response = client.post(f'/api/camps/{camp_id}/queue')
    assert response.status_code == 405
    response = client.post('/api/registrations/status')
    assert response.status_code == 405
