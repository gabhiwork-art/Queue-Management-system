import pytest
from werkzeug.security import generate_password_hash

from app import create_app, queue_service
from app.models import Camps, Employees, db


@pytest.fixture()
def app(tmp_path):
    database_path = tmp_path / 'test.db'
    app = create_app({
        'TESTING': True,
        'SECRET_KEY': 'test-secret',
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{database_path}',
        'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'DEFAULT_SERVICE_MINUTES': 5,
        'ETA_SAMPLE_SIZE': 20,
    })

    with app.app_context():
        db.create_all()
        db.session.add_all([
            Employees(
                name='Admin',
                email='admin@test.com',
                phone='9999999999',
                password=generate_password_hash('admin123'),
                role='admin',
            ),
            Employees(
                name='Staff',
                email='staff@test.com',
                phone='8888888888',
                password=generate_password_hash('staff123'),
                role='staff',
            ),
        ])
        db.session.commit()

    yield app

    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def admin_client(app):
    client = app.test_client()
    response = client.post('/login', data={
        'email': 'admin@test.com',
        'password': 'admin123',
    })
    assert response.status_code == 302
    return client


@pytest.fixture()
def staff_client(app):
    client = app.test_client()
    response = client.post('/login', data={
        'email': 'staff@test.com',
        'password': 'staff123',
    })
    assert response.status_code == 302
    return client


@pytest.fixture()
def make_camp(app):
    def _make(**overrides):
        values = {
            'title': 'Free Health Camp',
            'date': '2026-12-10',
            'description': 'General checkup',
            'queue_prefix': 'A',
        }
        values.update(overrides)
        with app.app_context():
            camp = Camps(**values)
            db.session.add(camp)
            db.session.commit()
            queue_service.ensure_default_station(camp)
            db.session.commit()
            return camp.id

    return _make


@pytest.fixture()
def camp_id(make_camp):
    return make_camp()


@pytest.fixture()
def assigned_camp_id(app, camp_id):
    with app.app_context():
        camp = db.session.get(Camps, camp_id)
        camp.staff_members.append(Employees.query.filter_by(role='staff').one())
        db.session.commit()
    return camp_id
