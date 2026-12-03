from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import false, true

db = SQLAlchemy()

staff_events = db.Table(
    'staff_events',
    db.Column('employee_id', db.Integer, db.ForeignKey('employees.id'), primary_key=True),
    db.Column('camp_id', db.Integer, db.ForeignKey('camps.id'), primary_key=True),
)


class Camps(db.Model):
    __tablename__ = 'camps'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    date = db.Column(db.String(10), nullable=False)
    description = db.Column(db.String(300), nullable=False)

    # Queue / capacity configuration
    queue_prefix = db.Column(db.String(5), nullable=False, default='A', server_default='A')
    capacity = db.Column(db.Integer, nullable=True)
    start_time = db.Column(db.Time, nullable=True)
    end_time = db.Column(db.Time, nullable=True)
    slot_minutes = db.Column(db.Integer, nullable=True)
    slot_capacity = db.Column(db.Integer, nullable=True)
    # Internal counter used for race-safe capacity checks.
    booked_count = db.Column(db.Integer, nullable=False, default=0, server_default='0')

    stations = db.relationship(
        'Station', backref='camp', lazy=True, cascade='all, delete-orphan',
        order_by='Station.sequence, Station.id',
    )
    slots = db.relationship(
        'CampSlot', backref='camp', lazy=True, cascade='all, delete-orphan',
        order_by='CampSlot.start_time',
    )

    @property
    def registered_count(self):
        """Number of registrations that still count toward capacity."""
        return sum(1 for registration in self.registrations
                   if registration.status != 'Cancelled')

    @property
    def is_full(self):
        return self.capacity is not None and self.registered_count >= self.capacity

    @property
    def has_slots(self):
        return bool(self.start_time and self.end_time
                    and self.slot_minutes and self.slot_capacity)

    def __repr__(self):
        return f'<Camps {self.id} {self.title!r}>'


class Employees(db.Model):
    __tablename__ = 'employees'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(25), nullable=False)
    password = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(30), unique=True)
    phone = db.Column(db.String(10), nullable=False, unique=True)
    role = db.Column(db.String(10), nullable=False, default='staff')  # 'admin' or 'staff'
    events = db.relationship(
        'Camps', secondary=staff_events,
        backref=db.backref('staff_members', lazy=True),
    )

    def __repr__(self):
        return f'<Employees {self.id} {self.email!r}>'


class Registrations(db.Model):
    __tablename__ = 'registrations'
    __table_args__ = (
        db.UniqueConstraint('camp_id', 'queue_number', name='uq_registrations_camp_queue'),
        db.UniqueConstraint('camp_id', 'phone', name='uq_registrations_camp_phone'),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(25), nullable=False)
    email = db.Column(db.String(30), nullable=False, default='')
    phone = db.Column(db.String(10), nullable=True)  # nullable for staff walk-ins
    token = db.Column(db.String(8), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='Registered',
                       server_default='Registered')
    camp_id = db.Column(db.Integer, db.ForeignKey('camps.id'), nullable=False)
    camp = db.relationship(
        'Camps',
        backref=db.backref('registrations', lazy=True,
                           order_by='Registrations.queue_number'),
    )

    # Queue lifecycle
    queue_number = db.Column(db.Integer, nullable=False)
    priority_label = db.Column(db.String(20), nullable=False, default='Normal',
                               server_default='Normal')
    station_id = db.Column(db.Integer, db.ForeignKey('stations.id'), nullable=True)
    station = db.relationship(
        'Station',
        backref=db.backref('registrations', lazy=True),
    )
    checked_in_at = db.Column(db.DateTime, nullable=True)
    called_at = db.Column(db.DateTime, nullable=True)
    consultation_started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    is_walk_in = db.Column(db.Boolean, nullable=False, default=False,
                           server_default=false())
    slot_start = db.Column(db.DateTime, nullable=True)

    @property
    def queue_label(self):
        if self.queue_number is None:
            return ''
        prefix = self.camp.queue_prefix if self.camp else 'A'
        return f'{prefix}-{self.queue_number:03d}'

    def __repr__(self):
        return f'<Registrations {self.id} {self.queue_label}>'


class Station(db.Model):
    __tablename__ = 'stations'

    id = db.Column(db.Integer, primary_key=True)
    camp_id = db.Column(db.Integer, db.ForeignKey('camps.id'), nullable=False)
    name = db.Column(db.String(50), nullable=False)
    sequence = db.Column(db.Integer, nullable=False, default=1)
    active_counters = db.Column(db.Integer, nullable=False, default=1,
                                server_default='1')
    is_active = db.Column(db.Boolean, nullable=False, default=True,
                          server_default=true())

    visits = db.relationship('StationVisit', backref='station', lazy=True)

    def __repr__(self):
        return f'<Station {self.id} {self.name!r}>'


class StationVisit(db.Model):
    __tablename__ = 'station_visits'

    id = db.Column(db.Integer, primary_key=True)
    registration_id = db.Column(
        db.Integer, db.ForeignKey('registrations.id'), nullable=False)
    station_id = db.Column(db.Integer, db.ForeignKey('stations.id'), nullable=False)
    called_at = db.Column(db.DateTime, nullable=True)
    consultation_started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    outcome = db.Column(db.String(20), nullable=False)  # Completed / No-show

    registration = db.relationship(
        'Registrations',
        backref=db.backref('station_visits', lazy=True,
                           order_by='StationVisit.id'),
    )

    def __repr__(self):
        return f'<StationVisit {self.id} {self.outcome!r}>'


class CampSlot(db.Model):
    __tablename__ = 'camp_slots'
    __table_args__ = (
        db.UniqueConstraint('camp_id', 'start_time', name='uq_camp_slots_camp_start'),
    )

    id = db.Column(db.Integer, primary_key=True)
    camp_id = db.Column(db.Integer, db.ForeignKey('camps.id'), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    booked_count = db.Column(db.Integer, nullable=False, default=0,
                             server_default='0')

    @property
    def remaining(self):
        return max(self.capacity - self.booked_count, 0)

    def __repr__(self):
        return f'<CampSlot {self.id} {self.start_time}>'
