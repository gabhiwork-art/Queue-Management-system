import re
import secrets
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import event, func, inspect

from flask import Flask , render_template , request , redirect ,url_for,flash,session, jsonify, abort
from flask_migrate import Migrate
from werkzeug.security import generate_password_hash, check_password_hash

from config import Config
from app.models import Camps ,Employees, db,Registrations, Station, StationVisit, CampSlot
from app import queue_service

migrate = Migrate()

PASSWORD_HASH_PREFIXES = ("pbkdf2:", "scrypt:", "argon2:")


def verify_password(stored_password, provided_password):
    """Check a hashed password, falling back to plaintext for legacy rows."""
    if stored_password and stored_password.startswith(PASSWORD_HASH_PREFIXES):
        return check_password_hash(stored_password, provided_password)
    return stored_password == provided_password


def _queue_redirect():
    """Return to the staff console when a camp_id was posted with the action."""
    camp_id = request.form.get('camp_id', type=int)
    if camp_id:
        return redirect(url_for('staff_queue', camp_id=camp_id))
    referrer = request.referrer
    if referrer:
        target = urlsplit(referrer)
        if (not target.netloc and target.path.startswith('/')
                and not target.path.startswith('//')):
            return redirect(referrer)
        if (target.scheme in {'http', 'https'}
                and target.netloc == request.host):
            return redirect(referrer)
    return redirect(url_for('registrations'))


def _registrations_for_token(token):
    """Find registrations by token, tolerating legacy lowercase tokens."""
    return (Registrations.query
            .filter(func.upper(Registrations.token) == token.upper())
            .order_by(Registrations.camp_id, Registrations.queue_number))


def _station_has_active_patients(station_id):
    """True when a station still has patients who need staff attention."""
    return (db.session.query(Registrations.id)
            .filter(
                Registrations.station_id == station_id,
                Registrations.status.in_([
                    queue_service.STATUS_WAITING,
                    queue_service.STATUS_CALLED,
                    queue_service.STATUS_IN_CONSULTATION,
                ]),
            )
            .first() is not None)


def _parse_positive_int(raw_value, label, errors):
    raw_value = (raw_value or '').strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError:
        errors.append(f'{label} must be a whole number.')
        return None
    if value <= 0:
        errors.append(f'{label} must be greater than zero.')
        return None
    return value


def _empty_camp_values():
    return {
        'title': '',
        'date': '',
        'description': '',
        'queue_prefix': 'A',
        'capacity': '',
        'start_time': '',
        'end_time': '',
        'slot_minutes': '',
        'slot_capacity': '',
    }


def _camp_values_from_camp(camp):
    values = _empty_camp_values()
    values.update({
        'title': camp.title,
        'date': camp.date,
        'description': camp.description,
        'queue_prefix': camp.queue_prefix,
        'capacity': '' if camp.capacity is None else camp.capacity,
        'start_time': camp.start_time.strftime('%H:%M') if camp.start_time else '',
        'end_time': camp.end_time.strftime('%H:%M') if camp.end_time else '',
        'slot_minutes': '' if camp.slot_minutes is None else camp.slot_minutes,
        'slot_capacity': '' if camp.slot_capacity is None else camp.slot_capacity,
    })
    return values


def _parse_camp_form(form):
    errors = []
    values = _empty_camp_values()

    values['title'] = (form.get('title') or '').strip()
    values['date'] = (form.get('date') or '').strip()
    values['description'] = (form.get('description') or '').strip()
    prefix = re.sub(r'[^A-Za-z0-9]', '', form.get('queue_prefix') or '')
    values['queue_prefix'] = prefix.upper()[:5] or 'A'

    if not values['title']:
        errors.append('Camp title is required.')
    elif len(values['title']) > 100:
        errors.append('Camp title must be 100 characters or fewer.')

    if not values['date']:
        errors.append('Camp date is required.')
    else:
        try:
            datetime.strptime(values['date'], '%Y-%m-%d')
        except ValueError:
            errors.append('Camp date must be a valid date.')

    if not values['description']:
        errors.append('Description is required.')
    elif len(values['description']) > 300:
        errors.append('Description must be 300 characters or fewer.')

    capacity = _parse_positive_int(form.get('capacity'), 'Capacity', errors)
    values['capacity'] = '' if capacity is None else capacity

    start_raw = (form.get('start_time') or '').strip()
    end_raw = (form.get('end_time') or '').strip()
    slot_minutes_raw = (form.get('slot_minutes') or '').strip()
    slot_capacity_raw = (form.get('slot_capacity') or '').strip()
    schedule_parts = [start_raw, end_raw, slot_minutes_raw, slot_capacity_raw]
    values['start_time'] = start_raw
    values['end_time'] = end_raw
    values['slot_minutes'] = slot_minutes_raw
    values['slot_capacity'] = slot_capacity_raw

    if any(schedule_parts):
        if not all(schedule_parts):
            errors.append(
                'Provide start time, end time, slot length and slot capacity together.')
        else:
            try:
                start_time = datetime.strptime(start_raw, '%H:%M').time()
                end_time = datetime.strptime(end_raw, '%H:%M').time()
            except ValueError:
                errors.append('Start and end times must use HH:MM.')
            else:
                if end_time <= start_time:
                    errors.append('End time must be after start time.')

            slot_minutes = _parse_positive_int(
                slot_minutes_raw, 'Slot length', errors)
            slot_capacity = _parse_positive_int(
                slot_capacity_raw, 'Slot capacity', errors)
            values['slot_minutes'] = '' if slot_minutes is None else slot_minutes
            values['slot_capacity'] = '' if slot_capacity is None else slot_capacity

    return values, errors


def _apply_camp_values(camp, values):
    camp.title = values['title']
    camp.date = values['date']
    camp.description = values['description']
    camp.queue_prefix = values['queue_prefix']
    camp.capacity = values['capacity'] or None
    camp.start_time = (
        datetime.strptime(values['start_time'], '%H:%M').time()
        if values['start_time'] else None
    )
    camp.end_time = (
        datetime.strptime(values['end_time'], '%H:%M').time()
        if values['end_time'] else None
    )
    camp.slot_minutes = values['slot_minutes'] or None
    camp.slot_capacity = values['slot_capacity'] or None


def _station_values_from_form(form):
    errors = []
    values = {
        'name': (form.get('name') or '').strip(),
        'sequence': (form.get('sequence') or '').strip(),
        'active_counters': (form.get('active_counters') or '').strip(),
        'is_active': form.get('is_active') == 'on',
    }
    if not values['name']:
        errors.append('Station name is required.')
    elif len(values['name']) > 50:
        errors.append('Station name must be 50 characters or fewer.')

    sequence = _parse_positive_int(values['sequence'], 'Sequence', errors)
    counters = _parse_positive_int(
        values['active_counters'], 'Active counters', errors)
    values['sequence'] = sequence
    values['active_counters'] = counters
    return values, errors


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)

    if app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
        with app.app_context():
            engine = db.engine

        @event.listens_for(engine, 'connect')
        def _set_sqlite_pragma(dbapi_connection, connection_record):
            # WAL lets a reader and a writer coexist, which makes the
            # conditional UPDATE based queue operations reliable.
            cursor = dbapi_connection.cursor()
            cursor.execute('PRAGMA journal_mode=WAL')
            cursor.execute('PRAGMA busy_timeout=15000')
            cursor.close()

    app.add_template_filter(queue_service.queue_label_filter, 'queue_label')
    app.jinja_env.globals.update(
        STATUS_REGISTERED=queue_service.STATUS_REGISTERED,
        STATUS_WAITING=queue_service.STATUS_WAITING,
        STATUS_CALLED=queue_service.STATUS_CALLED,
        STATUS_IN_CONSULTATION=queue_service.STATUS_IN_CONSULTATION,
        STATUS_COMPLETED=queue_service.STATUS_COMPLETED,
        STATUS_NO_SHOW=queue_service.STATUS_NO_SHOW,
        STATUS_CANCELLED=queue_service.STATUS_CANCELLED,
        ALL_STATUSES=queue_service.ALL_STATUSES,
        ALLOWED_TRANSITIONS=queue_service.ALLOWED_TRANSITIONS,
        PRIORITY_LABELS=queue_service.PRIORITY_LABELS,
        PRIORITY_WEIGHTS=queue_service.PRIORITY_WEIGHTS,
    )

    with app.app_context():
        # Migrations own the schema. Seed only when the table already exists
        # (e.g. after `flask db upgrade` or in tests that call db.create_all()).
        table_names = inspect(db.engine).get_table_names()
        if 'employees' in table_names:
            if not Employees.query.filter_by(role='admin').first():
                db.session.add(Employees(name='Admin', email='admin@test.com',phone='9999999999',
                                         password=generate_password_hash('admin123'), role='admin'))
                db.session.commit()

    @app.errorhandler(404)
    def page_not_found(error):
         return render_template('error/404.html'),404

    @app.errorhandler(500)
    def server_error(error):
        db.session.rollback()
        return render_template('error/500.html'),500

    @app.before_request
    def refresh_staff_session():
        user_id = session.get('user_id')
        if user_id is not None:
            employee = db.session.get(Employees, user_id)
            if employee is None:
                session.pop('user_id', None)
                session.pop('name', None)
                session.pop('role', None)
            else:
                session['role'] = employee.role
                session['name'] = employee.name

    @app.before_request
    def enforce_staff_camp_assignment():
        """Protect both reads and writes, using the resource's actual camp."""
        if session.get('role') != 'staff':
            return
        if not (request.path.startswith('/staff/')
                or request.endpoint == 'api_staff_queue'):
            return
        args = request.view_args or {}
        camp_id = args.get('camp_id')
        if 'reg_id' in args:
            registration = db.get_or_404(Registrations, args['reg_id'])
            camp_id = registration.camp_id
        if camp_id is None:
            return  # Collection routes apply their own assignment filter.
        assigned = Camps.query.filter(
            Camps.id == camp_id,
            Camps.staff_members.any(Employees.id == session.get('user_id')),
        ).first()
        if assigned is None:
            if request.endpoint == 'api_staff_queue':
                return jsonify({'error': 'You are not assigned to this camp.'}), 403
            abort(403, description='You are not assigned to this camp.')

    # ---------------- login / logout (staff + admin only) ----------------
    @app.route("/login", methods=['GET', 'POST'])
    def login():
        if request.method == 'POST':
            email = request.form.get('email', '').strip()
            password = request.form.get('password', '')

            user = Employees.query.filter_by(email=email).first()
            if user and verify_password(user.password, password):
                # Upgrade legacy plaintext passwords the next time the user logs in.
                if not user.password.startswith(PASSWORD_HASH_PREFIXES):
                    user.password = generate_password_hash(password)
                    db.session.commit()
                session.clear()
                session['user_id'] = user.id
                session['name'] = user.name
                session['role'] = user.role          # 'admin' or 'staff'
                if user.role == 'admin':
                    return redirect(url_for('employees'))
                return redirect(url_for('registrations'))

            flash("Wrong email or password.", "danger")

        return render_template('auth/login.html')

# ------------------------------LOGOUT----------------------------------------------------------------------

    @app.route("/logout", methods=['GET', 'POST'])
    def logout():
        session.clear()
        return redirect(url_for('login'))
    
# -------------------------------HOME-----------------------------------------------------------------------
    @app.route("/")
    def home():
        return render_template('home.html')

# ------------------------------EMPLOYEES LIST (STAFF VIEW, ADMIN MANAGE)------------------------------------
    @app.route("/home/employees" ,methods = ['GET','POST'])
    def employees():
        if session.get('role') not in ['admin', 'staff']:      # staff can view, admin can manage
            return redirect(url_for('login'))
        staff = Employees.query.all()
        return render_template('admin/employees.html',staff = staff)

# --------------------------ADD STAFF BY ADMIN--------------------------------------------------------------

    @app.route("/home/employees/add_staff",methods = ['GET','POST'])
    def add_staff():
        if session.get('role') != 'admin':          # ADMIN ONLY
            return redirect(url_for('login'))

        if request.method == 'POST':
            Employee_name = request.form.get('Employee_name', "").strip()
            Employee_email = request.form.get('Employee_email', "").strip()
            Employee_phone = request.form.get('Employee_phone', "").strip()
            Employee_password = request.form.get('Employee_password', "").strip()

            # ---------VALIDATION----------->
            if not (Employee_phone.isdigit() and len(Employee_phone) == 10):
                flash("Phone number must be exactly 10 digits.", "danger")
                return render_template('admin/add_staff.html')
            if not Employee_name.replace(" ", "").isalpha():
                flash("Enter valid name.", "danger")
                return render_template('admin/add_staff.html')
            if len(Employee_name) > 25:
                flash("Name must be 25 characters or fewer.", "danger")
                return render_template('admin/add_staff.html')
            if (len(Employee_email) > 30
                    or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', Employee_email)):
                flash("Enter a valid email of 30 characters or fewer.", "danger")
                return render_template('admin/add_staff.html')
            if len(Employee_password) < 8:
                flash("Password must be at least 8 characters.", "danger")
                return render_template('admin/add_staff.html')
            if Employees.query.filter_by(email=Employee_email).first():
                flash("Email is already registered.", "danger")
                return render_template('admin/add_staff.html')
            if Employees.query.filter_by(phone=Employee_phone).first():
                flash("Phone number is already registered.", "danger")
                return render_template('admin/add_staff.html')

            new_employee = Employees(name=Employee_name,
                                     password=generate_password_hash(Employee_password),
                                     email=Employee_email, phone=Employee_phone)
            db.session.add(new_employee)
            db.session.commit()
            return redirect(url_for('employees'))
        return render_template('admin/add_staff.html')

# -----------------------------------DELETE STAFF (ADMIN ONLY)-----------------------------------------------
    @app.route("/home/employees/delete_staff/<int:staff_id>",methods=['POST'])
    def delete_staff(staff_id):
        if session.get('role') != 'admin':
            return redirect(url_for('login'))
        employee = db.get_or_404(Employees, staff_id)
        if employee.role == 'admin':
            flash('Admin accounts cannot be deleted here.', 'danger')
            return redirect(url_for('employees'))
        db.session.delete(employee)
        db.session.commit()
        return redirect(url_for('employees'))

# ------------------------------------admin: assign staff to an event ----------------------------------------------------

    @app.route("/home/events/<int:event_id>/assign", methods=['GET', 'POST'])
    def assign_staff(event_id):
        if session.get('role') != 'admin':          # admin only
            return redirect(url_for('login'))

        event = db.get_or_404(Camps, event_id)
        all_staff = Employees.query.filter_by(role='staff').all()

        if request.method == 'POST':
            try:
                selected_ids = {int(i) for i in request.form.getlist('staff_ids')}
            except ValueError:
                flash('Choose valid staff members.', 'danger')
                return redirect(url_for('assign_staff', event_id=event.id))
            selected = Employees.query.filter(
                Employees.id.in_(selected_ids), Employees.role == 'staff').all()
            if len(selected) != len(selected_ids):
                flash('Choose valid staff members.', 'danger')
                return redirect(url_for('assign_staff', event_id=event.id))
            event.staff_members = selected
            db.session.commit()
            flash("Staff assigned successfully.", "success")
            return redirect(url_for('Events'))

        return render_template('admin/assign_staff.html', event=event, all_staff=all_staff)

# ---------------------------------EVENTS---------------------------------------------------------------------  
    @app.route('/home/events')
    def Events():
        query = Camps.query
        if session.get('role') == 'staff':
            query = query.filter(
                Camps.staff_members.any(Employees.id == session.get('user_id')))
        events = query.all()
        return render_template('admin/events.html',events = events)

# ---------------------------------ADD EVENTS (ADMIN ONLY)--------------------------------------------------

    @app.route("/home/events/add_event", methods = ['GET','POST'])
    def add_event():
        if session.get('role') == 'staff':
            abort(403, description='Only admins can create camps.')
        if session.get('role') != 'admin':
            return redirect(url_for('login'))

        values = _empty_camp_values()
        if request.method == 'POST':
            values, errors = _parse_camp_form(request.form)
            if not errors:
                new_camp = Camps(
                    title=values['title'],
                    date=values['date'],
                    description=values['description'],
                    queue_prefix=values['queue_prefix'],
                )
                _apply_camp_values(new_camp, values)
                db.session.add(new_camp)
                db.session.commit()
                queue_service.ensure_default_station(new_camp)
                db.session.commit()
                if new_camp.has_slots:
                    queue_service.sync_camp_slots(new_camp)
                flash(f'Camp "{new_camp.title}" created.', 'success')
                return redirect(url_for('Events'))

            for error in errors:
                flash(error, 'danger')

        return render_template('admin/add_event.html', values=values)

    @app.route("/home/events/<int:event_id>/edit", methods=['GET', 'POST'])
    def edit_event(event_id):
        if session.get('role') != 'admin':
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, event_id)
        values = _camp_values_from_camp(camp)

        if request.method == 'POST':
            values, errors = _parse_camp_form(request.form)
            if not errors:
                # Booked appointment times must remain selectable after edits.
                proposed = Camps(title=values['title'], date=values['date'],
                                 description=values['description'])
                _apply_camp_values(proposed, values)
                new_times = set(queue_service.camp_slot_datetimes(proposed))
                for slot in camp.slots:
                    if slot.booked_count and slot.start_time not in new_times:
                        errors.append('Cannot remove or move booked time slots.')
                        break
                    if (slot.booked_count and proposed.slot_capacity
                            and slot.booked_count > proposed.slot_capacity):
                        errors.append('Slot capacity cannot be below existing bookings.')
                        break
                if proposed.capacity is not None and proposed.capacity < camp.booked_count:
                    errors.append('Camp capacity cannot be below existing bookings.')
            if not errors:
                _apply_camp_values(camp, values)
                db.session.commit()
                if camp.has_slots:
                    queue_service.sync_camp_slots(camp)
                flash(f'Camp "{camp.title}" updated.', 'success')
                return redirect(url_for('Events'))

            for error in errors:
                flash(error, 'danger')

        return render_template('admin/add_event.html', values=values,
                               camp=camp, editing=True)

    # ------------------------------------- admin: station CRUD ------------------------------------------------
    @app.get("/home/events/<int:event_id>/stations")
    def stations(event_id):
        if session.get('role') != 'admin':
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, event_id)
        queue_service.ensure_default_station(camp)
        db.session.commit()
        camp_stations = (Station.query
                         .filter_by(camp_id=camp.id)
                         .order_by(Station.sequence.asc(), Station.id.asc())
                         .all())
        return render_template('admin/stations.html', camp=camp,
                               stations=camp_stations)

    @app.post("/home/events/<int:event_id>/stations/add")
    def add_station(event_id):
        if session.get('role') != 'admin':
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, event_id)
        values, errors = _station_values_from_form(request.form)
        if not values['active_counters']:
            values['active_counters'] = 1

        if values['name']:
            duplicate = (Station.query
                         .filter(
                             Station.camp_id == camp.id,
                             func.lower(Station.name) == values['name'].lower(),
                         )
                         .first())
            if duplicate is not None:
                errors.append('A station with that name already exists.')

        if not errors:
            next_sequence = (db.session.query(func.max(Station.sequence))
                             .filter_by(camp_id=camp.id)
                             .scalar()) or 0
            station = Station(
                camp_id=camp.id,
                name=values['name'],
                sequence=values['sequence'] or next_sequence + 1,
                active_counters=values['active_counters'],
                is_active=True,
            )
            db.session.add(station)
            db.session.commit()
            flash(f'Station "{station.name}" added.', 'success')
            return redirect(url_for('stations', event_id=camp.id))

        for error in errors:
            flash(error, 'danger')
        return redirect(url_for('stations', event_id=camp.id))

    @app.post("/home/events/<int:event_id>/stations/<int:station_id>/edit")
    def edit_station(event_id, station_id):
        if session.get('role') != 'admin':
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, event_id)
        station = Station.query.filter_by(
            id=station_id, camp_id=camp.id).first_or_404()
        values, errors = _station_values_from_form(request.form)

        if values['name']:
            duplicate = (Station.query
                         .filter(
                             Station.camp_id == camp.id,
                             Station.id != station.id,
                             func.lower(Station.name) == values['name'].lower(),
                         )
                         .first())
            if duplicate is not None:
                errors.append('A station with that name already exists.')

        if not values['is_active']:
            other_active = (Station.query
                            .filter(
                                Station.camp_id == camp.id,
                                Station.id != station.id,
                                Station.is_active.is_(True),
                            )
                            .count())
            if other_active == 0:
                errors.append('At least one station must stay active.')
            elif (station.is_active
                  and _station_has_active_patients(station.id)):
                errors.append(
                    'Finish, move or cancel patients at this station before '
                    'deactivating it.')

        if not errors:
            station.name = values['name']
            station.sequence = values['sequence'] or station.sequence
            station.active_counters = values['active_counters'] or station.active_counters
            station.is_active = values['is_active']
            db.session.commit()
            flash(f'Station "{station.name}" updated.', 'success')
            return redirect(url_for('stations', event_id=camp.id))

        for error in errors:
            flash(error, 'danger')
        return redirect(url_for('stations', event_id=camp.id))

    @app.post("/home/events/<int:event_id>/stations/<int:station_id>/toggle")
    def toggle_station(event_id, station_id):
        if session.get('role') != 'admin':
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, event_id)
        station = Station.query.filter_by(
            id=station_id, camp_id=camp.id).first_or_404()

        if station.is_active:
            other_active = (Station.query
                            .filter(
                                Station.camp_id == camp.id,
                                Station.id != station.id,
                                Station.is_active.is_(True),
                            )
                            .count())
            if other_active == 0:
                flash('At least one station must stay active.', 'danger')
                return redirect(url_for('stations', event_id=camp.id))
            if _station_has_active_patients(station.id):
                flash(
                    'Finish, move or cancel patients at this station before '
                    'deactivating it.',
                    'danger',
                )
                return redirect(url_for('stations', event_id=camp.id))

        station.is_active = not station.is_active
        db.session.commit()
        flash(
            f'Station "{station.name}" '
            f'{"activated" if station.is_active else "deactivated"}.',
            'success',
        )
        return redirect(url_for('stations', event_id=camp.id))

    # ---------------------------------------- staff + admin: registrations -------------------------------------
    @app.route("/staff/registrations")
    def registrations():
        if session.get('role') not in ['admin', 'staff']:    # staff or admin
            return redirect(url_for('login'))

        query = Registrations.query
        if session.get('role') == 'staff':
            query = query.filter(Registrations.camp.has(
                Camps.staff_members.any(Employees.id == session.get('user_id'))))
        regs = query.order_by(
            Registrations.camp_id, Registrations.queue_number).all()
        return render_template(
            'staff/registrations.html',
            regs=regs,
            transitions=queue_service.ALLOWED_TRANSITIONS,
            priority_labels=queue_service.PRIORITY_LABELS,
        )

    @app.post("/staff/registrations/<int:reg_id>/status")
    def update_status(reg_id):
        if session.get('role') not in ['admin', 'staff']:    # staff or admin
            return redirect(url_for('login'))

        new_status = request.form.get('status')
        priority_label = request.form.get('priority_label')
        try:
            queue_service.transition_status(
                reg_id, new_status, priority_label=priority_label)
            flash("Status updated.", "success")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for('registrations'))

    @app.post("/staff/registrations/<int:reg_id>/check-in")
    def check_in(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        priority_label = request.form.get('priority_label', 'Normal')
        try:
            registration = queue_service.check_in(
                reg_id, priority_label=priority_label)
            flash(
                f"{registration.queue_label} checked in as "
                f"{registration.priority_label}.",
                "success",
            )
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    # ------------------------------------- staff: walk-in registration ----------------------------------------
    @app.route("/staff/camps/<int:camp_id>/walk-in", methods=['GET', 'POST'])
    def walk_in(camp_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, camp_id)
        queue_service.ensure_default_station(camp)
        db.session.commit()

        full = (camp.capacity is not None
                and camp.booked_count >= camp.capacity)

        if request.method == 'POST':
            name = (request.form.get('name') or '').strip()
            phone = (request.form.get('phone') or '').strip()
            priority_label = request.form.get('priority_label', 'Normal')
            override_capacity = (
                session.get('role') == 'admin'
                and request.form.get('override_capacity') == 'on'
            )

            if not name:
                flash('Name is required.', 'danger')
            elif len(name) > 25:
                flash('Name must be 25 characters or fewer.', 'danger')
            elif phone and not (phone.isdigit() and len(phone) == 10):
                flash('Phone number must be exactly 10 digits.', 'danger')
            elif full and not override_capacity:
                flash(
                    'This camp is full. An admin can override the capacity limit.',
                    'danger',
                )
            else:
                try:
                    registration = queue_service.create_registration(
                        camp, name, '', phone,
                        priority_label=priority_label,
                        is_walk_in=True,
                        override_capacity=override_capacity,
                    )
                    flash(
                        f'{registration.queue_label} checked in for {name}.',
                        'success',
                    )
                    return redirect(url_for(
                        'walk_in_slip', reg_id=registration.id))
                except queue_service.DuplicatePhoneError as exc:
                    flash(str(exc), 'warning')
                except queue_service.CapacityError as exc:
                    flash(str(exc), 'danger')
                except queue_service.QueueError as exc:
                    flash(str(exc), 'danger')

            full = (camp.capacity is not None
                    and camp.booked_count >= camp.capacity)

        return render_template(
            'staff/walk_in.html',
            camp=camp,
            full=full,
            priority_labels=queue_service.PRIORITY_LABELS,
            is_admin=session.get('role') == 'admin',
        )

    @app.get("/staff/registrations/<int:reg_id>/slip")
    def walk_in_slip(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        registration = db.get_or_404(Registrations, reg_id)
        return render_template('staff/walk_in_slip.html',
                               registration=registration)

# ------------------------------ STAFF QUEUE CONSOLE --------------------------------------------------------
    @app.get("/staff/camps/<int:camp_id>/queue")
    def staff_queue(camp_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        camp = db.get_or_404(Camps, camp_id)
        queue_service.ensure_default_station(camp)
        db.session.commit()
        data = queue_service.staff_queue_data(camp)
        return render_template('staff/queue.html', camp=camp, data=data,
                               priority_labels=queue_service.PRIORITY_LABELS)

    @app.post("/staff/camps/<int:camp_id>/queue/call-next")
    def call_next(camp_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        station_id = request.form.get('station_id', type=int)
        try:
            registration = queue_service.call_next(camp_id, station_id)
            if registration is None:
                flash("No one is waiting at this station.", "info")
            else:
                flash(f"Now serving {registration.queue_label}.", "success")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for('staff_queue', camp_id=camp_id))

    @app.post("/staff/registrations/<int:reg_id>/recall")
    def recall_registration(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        try:
            registration = queue_service.recall(reg_id)
            flash(f"{registration.queue_label} recalled.", "success")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    @app.post("/staff/registrations/<int:reg_id>/start")
    def start_registration(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        try:
            registration = queue_service.start_consultation(reg_id)
            flash(f"{registration.queue_label} started consultation.", "success")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    @app.post("/staff/registrations/<int:reg_id>/complete")
    def complete_registration(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        try:
            registration = queue_service.complete(reg_id)
            flash(f"{registration.queue_label} completed.", "success")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    @app.post("/staff/registrations/<int:reg_id>/no-show")
    def no_show_registration(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        try:
            registration = queue_service.no_show(reg_id)
            flash(f"{registration.queue_label} marked as no-show.", "warning")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    @app.post("/staff/registrations/<int:reg_id>/cancel")
    def cancel_registration(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        try:
            registration = queue_service.cancel(reg_id)
            flash(f"{registration.queue_label} cancelled.", "warning")
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    @app.post("/staff/registrations/<int:reg_id>/send-next")
    def send_next_station(reg_id):
        if session.get('role') not in ['admin', 'staff']:
            return redirect(url_for('login'))

        try:
            registration, next_station = queue_service.send_to_next_station(reg_id)
            if next_station is None:
                flash(f"{registration.queue_label} completed.", "success")
            else:
                flash(
                    f"{registration.queue_label} sent to {next_station.name}.",
                    "success",
                )
        except queue_service.QueueError as exc:
            flash(str(exc), "danger")
        return _queue_redirect()

    # ------------------------------ PUBLIC DISPLAY BOARD ---------------------------------------------------
    @app.get("/camps/<int:camp_id>/display")
    def camp_display(camp_id):
        camp = db.get_or_404(Camps, camp_id)
        queue_service.ensure_default_station(camp)
        db.session.commit()
        data = queue_service.display_data(camp)
        return render_template('patient/display.html', camp=camp, data=data)

    # ------------------------------ JSON APIs (Phase 4) -----------------------------------------------------
    @app.get("/api/camps/<int:camp_id>/queue")
    def api_camp_queue(camp_id):
        camp = db.session.get(Camps, camp_id)
        if camp is None:
            return jsonify({'error': 'Camp not found.'}), 404
        queue_service.ensure_default_station(camp)
        db.session.commit()
        return jsonify(queue_service.public_queue_payload(camp))

    @app.get("/api/registrations/status")
    def api_registration_status():
        token = (request.args.get('token') or '').strip().upper()
        if not token:
            return jsonify({'error': 'token is required.'}), 400

        registrations = _registrations_for_token(token).all()
        if not registrations:
            return jsonify({'error': 'No registration found for that token.'}), 404

        payload = []
        for registration in registrations:
            info = queue_service.registration_status(registration)
            payload.append({
                'camp_id': info['camp_id'],
                'camp_title': info['camp_title'],
                'queue_number': info['queue_number'],
                'status': info['status'],
                'priority_label': info['priority_label'],
                'station': info['station'],
                'people_ahead': info['people_ahead'],
                'eta_minutes': info['eta_minutes'],
            })

        response = {'token': token}
        # Keep the single-registration shape convenient while still returning
        # every camp that shares this token.
        response.update(payload[0])
        response['registrations'] = payload
        return jsonify(response)

    @app.get("/api/camps/<int:camp_id>/staff-queue")
    def api_staff_queue(camp_id):
        if session.get('role') not in ['admin', 'staff']:
            return jsonify({'error': 'Unauthorized.'}), 403

        camp = db.session.get(Camps, camp_id)
        if camp is None:
            return jsonify({'error': 'Camp not found.'}), 404
        queue_service.ensure_default_station(camp)
        db.session.commit()
        return jsonify(queue_service.staff_queue_payload(camp))

# ---------------- ------------------------normal users: register + token -------------------------------------
    @app.route("/camps/<int:camp_id>/register", methods=['GET', 'POST'])
    def register_camp(camp_id):
        camp = db.get_or_404(Camps, camp_id)
        slot_options = queue_service.get_slot_options(camp)

        if request.method == 'POST':
            name = request.form.get('name', '').strip()
            email = request.form.get('email', '').strip()
            phone = request.form.get('phone', '').strip()

            if not name:
                flash("Name is required.", "danger")
                return render_template('patient/register.html', camp=camp,
                                       slot_options=slot_options)

            if len(name) > 25:
                flash("Name must be 25 characters or fewer.", "danger")
                return render_template('patient/register.html', camp=camp,
                                       slot_options=slot_options)

            if not email:
                flash("Email is required.", "danger")
                return render_template('patient/register.html', camp=camp,
                                       slot_options=slot_options)

            if len(email) > 30:
                flash("Email must be 30 characters or fewer.", "danger")
                return render_template('patient/register.html', camp=camp,
                                       slot_options=slot_options)

            if not (phone.isdigit() and len(phone) == 10):
                flash("Phone number must be exactly 10 digits.", "danger")
                return render_template('patient/register.html', camp=camp,
                                       slot_options=slot_options)

            slot_start = None
            if camp.has_slots:
                slot_start = queue_service.slot_start_from_form(
                    camp, request.form.get('slot_start', ''))
                if slot_start is None:
                    flash("Please choose a valid time slot.", "danger")
                    return render_template('patient/register.html', camp=camp,
                                           slot_options=queue_service.get_slot_options(camp))

            try:
                registration = queue_service.create_registration(
                    camp, name, email, phone, slot_start=slot_start)
            except queue_service.DuplicatePhoneError as exc:
                flash(str(exc), "warning")
                return render_template(
                    'patient/register.html', camp=camp,
                    slot_options=queue_service.get_slot_options(camp))
            except (queue_service.CapacityError,
                    queue_service.SlotCapacityError) as exc:
                flash(str(exc), "danger")
                return render_template(
                    'patient/register.html', camp=camp,
                    slot_options=queue_service.get_slot_options(camp))
            except queue_service.QueueError as exc:
                flash(str(exc), "danger")
                return render_template(
                    'patient/register.html', camp=camp,
                    slot_options=queue_service.get_slot_options(camp))

            session['token'] = registration.token
            flash(
                f"Registered! Your queue number is {registration.queue_label}. "
                f"Save your token {registration.token} to check your status.",
                "success",
            )
            return redirect(url_for('my_camps'))

        return render_template('patient/register.html', camp=camp,
                               slot_options=slot_options)

    @app.route("/my-camps", methods=['GET', 'POST'])
    def my_camps():
        token = (request.form.get('token', '').strip().upper()
                 if request.method == 'POST' else session.get('token'))
        regs = []

        if token:
            regs = _registrations_for_token(token).all()
            if regs:
                session['token'] = token
            else:
                session.pop('token', None)
                flash("Invalid token.", "danger")

        rows = [
            {'registration': registration,
             'status': queue_service.registration_status(registration)}
            for registration in regs
        ]
        return render_template('patient/my_camps.html', registrations=regs, rows=rows)


    
    return app
