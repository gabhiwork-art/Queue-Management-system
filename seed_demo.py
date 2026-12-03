"""Load isolated, repeatable manual-test fixtures into the configured database."""

from datetime import datetime, time, timedelta
import secrets

from werkzeug.security import generate_password_hash

from app import create_app, queue_service
from app.models import CampSlot, Camps, Employees, Registrations, Station, StationVisit, db


PREFIX = 'QUEUE DEMO - '
PASSWORD = 'QueueDemo123!'


def seed():
    """Use one transaction; reruns preserve already-created demo camps."""
    accounts = []
    for role, phone in [('admin', '9900000001'), ('staff', '9900000002')]:
        email = f'queue.demo.{role}@example.com'
        account = Employees.query.filter_by(email=email).first()
        if account is None:
            if Employees.query.filter_by(phone=phone).first():
                raise ValueError(f'Demo phone {phone} is already in use.')
            account = Employees(
                name=f'Queue demo {role}', email=email, phone=phone,
                password=generate_password_hash(PASSWORD), role=role,
            )
            db.session.add(account)
        accounts.append(account)

    now = queue_service.utcnow()
    date = now.date()
    tokens = {}
    for registration in Registrations.query.filter(
            Registrations.phone.isnot(None)).order_by(Registrations.id):
        tokens.setdefault(registration.phone, registration.token)

    def camp(label, prefix, capacity=None, slots=False):
        title = PREFIX + label
        existing = Camps.query.filter_by(title=title).first()
        if existing:
            return existing, False
        value = Camps(
            title=title, date=date.isoformat(), description='Synthetic manual-test data',
            queue_prefix=prefix, capacity=capacity, booked_count=0,
            start_time=time(9) if slots else None,
            end_time=time(11) if slots else None,
            slot_minutes=30 if slots else None,
            slot_capacity=2 if slots else None,
        )
        db.session.add(value)
        db.session.flush()
        if slots:
            for offset in range(0, 120, 30):
                db.session.add(CampSlot(
                    camp_id=value.id,
                    start_time=datetime.combine(date, time(9)) + timedelta(minutes=offset),
                    capacity=2, booked_count=0,
                ))
        return value, True

    def station(c, name, sequence, counters=1, active=True):
        value = Station(camp_id=c.id, name=name, sequence=sequence,
                        active_counters=counters, is_active=active)
        db.session.add(value)
        db.session.flush()
        return value

    def patient(c, name, status='Waiting', priority='Normal', desk=None,
                minutes=30, phone=None, walk_in=False, slot=None, duration=5):
        number = len(c.registrations) + 1
        token = tokens.setdefault(phone, secrets.token_hex(4).upper()) if phone else secrets.token_hex(4).upper()
        checked = now - timedelta(minutes=minutes) if status != 'Registered' else None
        called = now - timedelta(minutes=10) if status in (
            'Called', 'In Consultation', 'Completed', 'No-show') else None
        completed = called + timedelta(minutes=duration) if status in ('Completed', 'No-show') else None
        value = Registrations(
            camp=c, name=name, email='demo.patient@example.com', phone=phone,
            token=token, queue_number=number, status=status,
            priority_label=priority, station_id=desk.id if desk else None,
            checked_in_at=checked, called_at=called, completed_at=completed,
            consultation_started_at=called if status in ('In Consultation', 'Completed') else None,
            is_walk_in=walk_in, slot_start=slot,
        )
        db.session.add(value)
        db.session.flush()
        if status != 'Cancelled':
            c.booked_count += 1
            if slot:
                CampSlot.query.filter_by(camp_id=c.id, start_time=slot).one().booked_count += 1
        if completed:
            db.session.add(StationVisit(
                registration_id=value.id, station_id=desk.id,
                called_at=called, completed_at=completed, outcome=status,
                consultation_started_at=value.consultation_started_at,
            ))
        return value

    c, fresh = camp('Full journey', 'J')
    if fresh:
        screening = station(c, 'Screening', 1)
        doctor = station(c, 'Doctor', 2, counters=2)
        station(c, 'Inactive lab', 3, active=False)
        pharmacy = station(c, 'Pharmacy', 4)
        patient(c, 'Online pending', 'Registered', phone='9910000001')
        patient(c, 'Normal earlier', desk=screening, minutes=40)
        patient(c, 'Normal later', desk=screening, minutes=35)
        patient(c, 'Senior patient', priority='Senior citizen', desk=screening)
        patient(c, 'Pregnant patient', priority='Pregnant', desk=screening)
        patient(c, 'Disabled patient', priority='Disabled', desk=screening)
        patient(c, 'Emergency patient', priority='Emergency', desk=screening)
        patient(c, 'Recall me', 'Called', desk=screening)
        patient(c, 'Transfer me', 'In Consultation', desk=screening)
        patient(c, 'No-show example', queue_service.STATUS_NO_SHOW, desk=screening)
        patient(c, 'Cancelled example', 'Cancelled', desk=screening)
        patient(c, 'Walk-in no phone', desk=screening, walk_in=True, minutes=20)
        for index, duration in enumerate([4, 6, 8], 1):
            patient(c, f'History {index}', 'Completed', desk=screening, duration=duration)
        patient(c, 'Doctor first', desk=doctor)
        patient(c, 'Doctor second', desk=doctor, minutes=25)
        patient(c, 'Doctor third', desk=doctor, minutes=20)
        patient(c, 'Doctor serving', 'In Consultation', desk=doctor)
        patient(c, 'Finish at pharmacy', 'In Consultation', desk=pharmacy)
        transferred = patient(c, 'Transferred patient', desk=doctor, minutes=15)
        db.session.add(StationVisit(
            registration_id=transferred.id, station_id=screening.id,
            called_at=now - timedelta(minutes=21),
            consultation_started_at=now - timedelta(minutes=21),
            completed_at=now - timedelta(minutes=15), outcome='Completed',
        ))

    c, fresh = camp('Slot booking', 'S', capacity=10, slots=True)
    if fresh:
        station(c, 'Main', 1)
        first = datetime.combine(date, time(9))
        patient(c, 'Shared phone booking', 'Registered', phone='9910000001', slot=first)
        patient(c, 'Full slot booking', 'Registered', slot=first)
        patient(c, 'Partial slot booking', 'Registered', slot=first + timedelta(minutes=30))
        patient(c, 'Cancelled slot booking', 'Cancelled', slot=first + timedelta(minutes=60))

    c, fresh = camp('Full capacity', 'F', capacity=2)
    if fresh:
        main = station(c, 'Main', 1)
        patient(c, 'Capacity registered', 'Registered')
        patient(c, 'Capacity waiting', desk=main)

    c, fresh = camp('Empty queue', 'E')
    if fresh:
        station(c, 'Main', 1)

    demos = Camps.query.filter(Camps.title.startswith(PREFIX)).order_by(Camps.id).all()
    for account in accounts:
        for c in demos:
            if c not in account.events:
                account.events.append(c)
    db.session.commit()
    for c in demos:
        print(f'\n{c.title}: /staff/camps/{c.id}/queue')
        print(f'  Register: /camps/{c.id}/register')
        for r in c.registrations:
            print(f'  {r.queue_label}: {r.name} | {r.status} | token {r.token}')
    print(f'\nNew demo accounts use password: {PASSWORD}')
    for account in accounts:
        print(f'  {account.role}: {account.email}')


if __name__ == '__main__':
    app = create_app()
    with app.app_context():
        seed()
