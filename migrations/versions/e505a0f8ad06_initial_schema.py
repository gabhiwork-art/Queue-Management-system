"""initial schema

Revision ID: e505a0f8ad06
Revises:
Create Date: 2026-12-02 17:32:50.746663

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e505a0f8ad06'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'camps',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=100), nullable=False),
        sa.Column('date', sa.String(length=10), nullable=False),
        sa.Column('description', sa.String(length=300), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'employees',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=25), nullable=False),
        sa.Column('password', sa.String(length=255), nullable=False),
        sa.Column('email', sa.String(length=30), nullable=True),
        sa.Column('phone', sa.String(length=10), nullable=False),
        sa.Column('role', sa.String(length=10), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email'),
        sa.UniqueConstraint('phone'),
    )
    op.create_table(
        'staff_events',
        sa.Column('employee_id', sa.Integer(), nullable=False),
        sa.Column('camp_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['camp_id'], ['camps.id']),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id']),
        sa.PrimaryKeyConstraint('employee_id', 'camp_id'),
    )
    op.create_table(
        'registrations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=25), nullable=False),
        sa.Column('email', sa.String(length=30), nullable=False),
        sa.Column('phone', sa.String(length=10), nullable=False),
        sa.Column('token', sa.String(length=8), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('camp_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['camp_id'], ['camps.id']),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade():
    op.drop_table('registrations')
    op.drop_table('staff_events')
    op.drop_table('employees')
    op.drop_table('camps')
