"""supplier directory (company) and award

Revision ID: b7f3c2a91d40
Revises: e8c80f5cd20f
Create Date: 2026-12-26 21:10:00

Written by hand: creates the `company` table, links every existing supplier to a
company (matched by normalised name), moves the GLPI fields to `company` and adds the
award columns to `procurement`.
"""
from datetime import UTC, datetime

from alembic import op
import sqlalchemy as sa


revision = 'b7f3c2a91d40'
down_revision = 'e8c80f5cd20f'
branch_labels = None
depends_on = None


def _normalise(name: str) -> str:
    # Same rule as app.services.directory.normalise_name; copied so the migration
    # keeps working if the app code changes later.
    return " ".join(name.split()).casefold()


def upgrade():
    op.create_table('company',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('name_key', sa.String(length=255), nullable=False),
    sa.Column('address', sa.Text(), nullable=False),
    sa.Column('contact_person', sa.String(length=255), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('phone', sa.String(length=64), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('external_source', sa.String(length=32), nullable=True),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_company')),
    sa.UniqueConstraint('name_key', name=op.f('uq_company_name_key'))
    )

    with op.batch_alter_table('supplier', schema=None) as batch_op:
        batch_op.add_column(sa.Column('company_id', sa.Integer(), nullable=True))

    # Backfill: one company per normalised name. The supplier with the highest id (the
    # most recent entry) provides the company's details.
    conn = op.get_bind()
    company = sa.table('company', *[sa.column(c) for c in (
        'id', 'name', 'name_key', 'address', 'contact_person', 'email', 'phone',
        'is_active', 'external_source', 'external_id', 'created_at', 'updated_at')])
    rows = conn.execute(sa.text(
        "SELECT id, procurement_id, name, address, contact_person, email, phone,"
        " external_source, external_id FROM supplier ORDER BY id DESC"
    )).mappings().all()
    company_ids: dict[str, int] = {}
    used: set[tuple[int, int]] = set()  # (procurement_id, company_id)
    # SQLAlchemy's SQLite DateTime format; avoids the deprecated sqlite3 datetime adapter.
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" ")
    for row in rows:
        key = _normalise(row['name'])
        company_id = company_ids.get(key)
        if company_id is not None and (row['procurement_id'], company_id) in used:
            # Two suppliers in one procurement whose names differ only in case:
            # keep them apart with their own company.
            key, company_id = f"{key} #{row['id']}", None
        if company_id is None:
            company_id = conn.execute(company.insert().values(
                name=" ".join(row['name'].split()), name_key=key,
                address=row['address'] or '', contact_person=row['contact_person'] or '',
                email=row['email'] or '', phone=row['phone'] or '', is_active=True,
                external_source=row['external_source'], external_id=row['external_id'],
                created_at=now, updated_at=now,
            )).lastrowid
            company_ids.setdefault(key, company_id)
        used.add((row['procurement_id'], company_id))
        conn.execute(sa.text("UPDATE supplier SET company_id = :c WHERE id = :s"),
                     {"c": company_id, "s": row['id']})

    with op.batch_alter_table('supplier', schema=None) as batch_op:
        batch_op.alter_column('company_id', existing_type=sa.Integer(), nullable=False)
        batch_op.create_index(batch_op.f('ix_supplier_company_id'), ['company_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_supplier_company_id_company'), 'company',
                                    ['company_id'], ['id'], ondelete='RESTRICT')
        batch_op.create_unique_constraint(batch_op.f('uq_supplier_procurement_id_company_id'),
                                          ['procurement_id', 'company_id'])
        batch_op.drop_column('external_id')
        batch_op.drop_column('external_source')

    with op.batch_alter_table('procurement', schema=None) as batch_op:
        batch_op.add_column(sa.Column('awarded_supplier_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('awarded_at', sa.Date(), nullable=True))
        batch_op.create_index(batch_op.f('ix_procurement_awarded_supplier_id'), ['awarded_supplier_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_procurement_awarded_supplier_id_supplier'), 'supplier',
                                    ['awarded_supplier_id'], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('procurement', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_procurement_awarded_supplier_id_supplier'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_procurement_awarded_supplier_id'))
        batch_op.drop_column('awarded_at')
        batch_op.drop_column('awarded_supplier_id')

    with op.batch_alter_table('supplier', schema=None) as batch_op:
        batch_op.add_column(sa.Column('external_source', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('external_id', sa.String(length=64), nullable=True))

    op.execute(
        "UPDATE supplier SET"
        " external_source = (SELECT external_source FROM company WHERE company.id = supplier.company_id),"
        " external_id = (SELECT external_id FROM company WHERE company.id = supplier.company_id)"
    )

    with op.batch_alter_table('supplier', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('uq_supplier_procurement_id_company_id'), type_='unique')
        batch_op.drop_constraint(batch_op.f('fk_supplier_company_id_company'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_supplier_company_id'))
        batch_op.drop_column('company_id')

    op.drop_table('company')
