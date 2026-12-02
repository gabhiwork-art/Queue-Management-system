"""queue lifecycle and schema

Revision ID: 439b17e10ddf
Revises: e505a0f8ad06
Create Date: 2026-12-02 17:33:15.668034

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '439b17e10ddf'
down_revision = 'e505a0f8ad06'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'camp_slots',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('camp_id', sa.Integer(), nullable=False),
        sa.Column('start_time', sa.DateTime(), nullable=False),
        sa.Column('capacity', sa.Integer(), nullable=False),
        sa.Column('booked_count', sa.Integer(), server_default='0', nullable=False),
        sa.ForeignKeyConstraint(['camp_id'], ['camps.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('camp_id', 'start_time', name='uq_camp_slots_camp_start'),
    )
    op.create_table(
        'stations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('camp_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=50), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('active_counters', sa.Integer(), server_default='1', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.ForeignKeyConstraint(['camp_id'], ['camps.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'station_visits',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('registration_id', sa.Integer(), nullable=False),
        sa.Column('station_id', sa.Integer(), nullable=False),
        sa.Column('called_at', sa.DateTime(), nullable=True),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('outcome', sa.String(length=20), nullable=False),
        sa.ForeignKeyConstraint(['registration_id'], ['registrations.id']),
        sa.ForeignKeyConstraint(['station_id'], ['stations.id']),
        sa.PrimaryKeyConstraint('id'),
    )

    with op.batch_alter_table('camps', schema=None) as batch_op:
        batch_op.add_column(sa.Column('queue_prefix', sa.String(length=5),
                                      server_default='A', nullable=False))
        batch_op.add_column(sa.Column('capacity', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('start_time', sa.Time(), nullable=True))
        batch_op.add_column(sa.Column('end_time', sa.Time(), nullable=True))
        batch_op.add_column(sa.Column('slot_minutes', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('slot_capacity', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('booked_count', sa.Integer(),
                                      server_default='0', nullable=False))

    with op.batch_alter_table('registrations', schema=None) as batch_op:
        # Added nullable first so existing rows can be backfilled.
        batch_op.add_column(sa.Column('queue_number', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('priority_label', sa.String(length=20),
                                      server_default='Normal', nullable=False))
        batch_op.add_column(sa.Column('station_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('checked_in_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('called_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('completed_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('is_walk_in', sa.Boolean(),
                                      server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('slot_start', sa.DateTime(), nullable=True))
        batch_op.alter_column('phone', existing_type=sa.VARCHAR(length=10),
                              nullable=True)

    # --- data migration -------------------------------------------------
    op.execute("UPDATE registrations SET status = 'Completed' WHERE status = 'Attended'")
    op.execute("UPDATE registrations SET status = 'Registered' WHERE status IS NULL")

    # Backfill queue numbers per camp in registration-id order.
    bind = op.get_bind()
    camps = bind.execute(sa.text("SELECT id FROM camps ORDER BY id")).fetchall()
    for (camp_id,) in camps:
        rows = bind.execute(
            sa.text(
                "SELECT id FROM registrations "
                "WHERE camp_id = :camp_id ORDER BY id"
            ),
            {"camp_id": camp_id},
        ).fetchall()
        for number, (registration_id,) in enumerate(rows, start=1):
            bind.execute(
                sa.text(
                    "UPDATE registrations SET queue_number = :number "
                    "WHERE id = :registration_id"
                ),
                {"number": number, "registration_id": registration_id},
            )

    # Keep the capacity counter in sync with non-cancelled registrations.
    op.execute(
        "UPDATE camps SET booked_count = ("
        "SELECT COUNT(*) FROM registrations "
        "WHERE registrations.camp_id = camps.id "
        "AND registrations.status != 'Cancelled'"
        ")"
    )

    with op.batch_alter_table('registrations', schema=None) as batch_op:
        batch_op.alter_column('queue_number', existing_type=sa.Integer(),
                              nullable=False)
        batch_op.alter_column('status', existing_type=sa.VARCHAR(length=20),
                              nullable=False)
        batch_op.create_unique_constraint(
            'uq_registrations_camp_phone', ['camp_id', 'phone'])
        batch_op.create_unique_constraint(
            'uq_registrations_camp_queue', ['camp_id', 'queue_number'])
        batch_op.create_foreign_key(
            'fk_registrations_station', 'stations', ['station_id'], ['id'])


def downgrade():
    with op.batch_alter_table('registrations', schema=None) as batch_op:
        batch_op.drop_constraint('fk_registrations_station', type_='foreignkey')
        batch_op.drop_constraint('uq_registrations_camp_queue', type_='unique')
        batch_op.drop_constraint('uq_registrations_camp_phone', type_='unique')
        batch_op.alter_column('status', existing_type=sa.VARCHAR(length=20),
                              nullable=True)
        batch_op.alter_column('phone', existing_type=sa.VARCHAR(length=10),
                              nullable=False)
        batch_op.drop_column('slot_start')
        batch_op.drop_column('is_walk_in')
        batch_op.drop_column('completed_at')
        batch_op.drop_column('called_at')
        batch_op.drop_column('checked_in_at')
        batch_op.drop_column('station_id')
        batch_op.drop_column('priority_label')
        batch_op.drop_column('queue_number')

    with op.batch_alter_table('camps', schema=None) as batch_op:
        batch_op.drop_column('booked_count')
        batch_op.drop_column('slot_capacity')
        batch_op.drop_column('slot_minutes')
        batch_op.drop_column('end_time')
        batch_op.drop_column('start_time')
        batch_op.drop_column('capacity')
        batch_op.drop_column('queue_prefix')

    op.drop_table('station_visits')
    op.drop_table('stations')
    op.drop_table('camp_slots')
