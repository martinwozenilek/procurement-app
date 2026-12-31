"""lots (milestone 14)

Every procurement gets lot 1 with its estimate and award; every supplier is asked for it; every
offer belongs to it. Then the estimate and award columns are dropped from procurement.

Revision ID: c4e1a7d2b9f3
Revises: 04351aa9097f
Create Date: 2026-12-31 12:20:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c4e1a7d2b9f3'
down_revision = '04351aa9097f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'lot',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('procurement_id', sa.Integer(), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=255), server_default='', nullable=False),
        sa.Column('description', sa.Text(), server_default='', nullable=False),
        sa.Column('cost_estimate_cents', sa.Integer(), server_default='0', nullable=False),
        sa.Column('awarded_supplier_id', sa.Integer(), nullable=True),
        sa.Column('awarded_at', sa.Date(), nullable=True),
        sa.Column('award_reason', sa.Text(), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('cost_estimate_cents >= 0', name=op.f('ck_lot_cost_estimate_non_negative')),
        sa.CheckConstraint('number >= 1', name=op.f('ck_lot_number_positive')),
        sa.ForeignKeyConstraint(['procurement_id'], ['procurement.id'],
                                name=op.f('fk_lot_procurement_id_procurement'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['awarded_supplier_id'], ['supplier.id'],
                                name=op.f('fk_lot_awarded_supplier_id_supplier'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_lot')),
        sa.UniqueConstraint('procurement_id', 'number', name=op.f('uq_lot_procurement_id_number')),
    )
    with op.batch_alter_table('lot', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_lot_procurement_id'), ['procurement_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_lot_awarded_supplier_id'), ['awarded_supplier_id'], unique=False)

    op.create_table(
        'supplier_lot',
        sa.Column('supplier_id', sa.Integer(), nullable=False),
        sa.Column('lot_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['lot_id'], ['lot.id'], name=op.f('fk_supplier_lot_lot_id_lot'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['supplier_id'], ['supplier.id'], name=op.f('fk_supplier_lot_supplier_id_supplier'),
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('supplier_id', 'lot_id', name=op.f('pk_supplier_lot')),
    )
    with op.batch_alter_table('supplier_lot', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_supplier_lot_lot_id'), ['lot_id'], unique=False)

    # Lot 1 per procurement, with its estimate and award.
    op.execute(
        "INSERT INTO lot (procurement_id, number, title, description, cost_estimate_cents, awarded_supplier_id,"
        " awarded_at, award_reason, created_at, updated_at)"
        " SELECT id, 1, '', '', cost_estimate_cents, awarded_supplier_id, awarded_at, award_reason,"
        " created_at, updated_at FROM procurement"
    )
    op.execute(
        "INSERT INTO supplier_lot (supplier_id, lot_id)"
        " SELECT supplier.id, lot.id FROM supplier JOIN lot ON lot.procurement_id = supplier.procurement_id"
    )

    with op.batch_alter_table('offer', schema=None) as batch_op:
        batch_op.add_column(sa.Column('lot_id', sa.Integer(), nullable=True))
    op.execute(
        "UPDATE offer SET lot_id = (SELECT lot.id FROM supplier JOIN lot ON lot.procurement_id = supplier.procurement_id"
        " WHERE supplier.id = offer.supplier_id)"
    )
    with op.batch_alter_table('offer', schema=None) as batch_op:
        batch_op.alter_column('lot_id', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_constraint(op.f('uq_offer_supplier_id'), type_='unique')
        batch_op.create_unique_constraint(batch_op.f('uq_offer_supplier_id_lot_id'), ['supplier_id', 'lot_id'])
        batch_op.create_foreign_key(batch_op.f('fk_offer_lot_id_lot'), 'lot', ['lot_id'], ['id'], ondelete='CASCADE')
        batch_op.create_index(batch_op.f('ix_offer_lot_id'), ['lot_id'], unique=False)

    with op.batch_alter_table('procurement', schema=None) as batch_op:
        batch_op.add_column(sa.Column('has_lots', sa.Boolean(), server_default='0', nullable=False))
        batch_op.drop_index(op.f('ix_procurement_awarded_supplier_id'))
        batch_op.drop_constraint(op.f('fk_procurement_awarded_supplier_id_supplier'), type_='foreignkey')
        batch_op.drop_constraint(op.f('ck_procurement_cost_estimate_non_negative'), type_='check')
        batch_op.drop_column('award_reason')
        batch_op.drop_column('awarded_at')
        batch_op.drop_column('awarded_supplier_id')
        batch_op.drop_column('cost_estimate_cents')


def downgrade():
    """Keeps lot 1 of each procurement; other lots, their offers and supplier links are lost."""
    with op.batch_alter_table('procurement', schema=None) as batch_op:
        batch_op.add_column(sa.Column('cost_estimate_cents', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('awarded_supplier_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('awarded_at', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('award_reason', sa.Text(), server_default='', nullable=False))
    op.execute(
        "UPDATE procurement SET"
        " cost_estimate_cents = (SELECT cost_estimate_cents FROM lot WHERE lot.procurement_id = procurement.id AND number = 1),"
        " awarded_supplier_id = (SELECT awarded_supplier_id FROM lot WHERE lot.procurement_id = procurement.id AND number = 1),"
        " awarded_at = (SELECT awarded_at FROM lot WHERE lot.procurement_id = procurement.id AND number = 1),"
        " award_reason = (SELECT award_reason FROM lot WHERE lot.procurement_id = procurement.id AND number = 1)"
    )
    with op.batch_alter_table('procurement', schema=None) as batch_op:
        batch_op.create_check_constraint(op.f('ck_procurement_cost_estimate_non_negative'), 'cost_estimate_cents >= 0')
        batch_op.create_foreign_key(op.f('fk_procurement_awarded_supplier_id_supplier'), 'supplier',
                                    ['awarded_supplier_id'], ['id'], ondelete='SET NULL')
        batch_op.create_index(op.f('ix_procurement_awarded_supplier_id'), ['awarded_supplier_id'], unique=False)
        batch_op.drop_column('has_lots')

    op.execute("DELETE FROM offer WHERE lot_id NOT IN (SELECT id FROM lot WHERE number = 1)")
    with op.batch_alter_table('offer', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_offer_lot_id'))
        batch_op.drop_constraint(batch_op.f('fk_offer_lot_id_lot'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('uq_offer_supplier_id_lot_id'), type_='unique')
        batch_op.create_unique_constraint(op.f('uq_offer_supplier_id'), ['supplier_id'])
        batch_op.drop_column('lot_id')

    with op.batch_alter_table('supplier_lot', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_supplier_lot_lot_id'))
    op.drop_table('supplier_lot')
    with op.batch_alter_table('lot', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_lot_awarded_supplier_id'))
        batch_op.drop_index(batch_op.f('ix_lot_procurement_id'))
    op.drop_table('lot')
