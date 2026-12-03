"""Record actual consultation start times for accurate service history."""

from alembic import op
import sqlalchemy as sa

revision = 'b7c901e2a643'
down_revision = '439b17e10ddf'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('registrations', 'station_visits'):
        op.add_column(table, sa.Column('consultation_started_at', sa.DateTime(),
                                      nullable=True))


def downgrade():
    for table in ('station_visits', 'registrations'):
        with op.batch_alter_table(table) as batch:
            batch.drop_column('consultation_started_at')
