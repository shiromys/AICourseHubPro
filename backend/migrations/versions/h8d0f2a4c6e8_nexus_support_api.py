"""Application Nexus Support API: tickets, API keys, settings, call log, webhook queue

Revision ID: h8d0f2a4c6e8
Revises: g7c9e1f3b5d7
Create Date: 2026-12-09 00:00:00.000000

Adds new tables only (nothing existing is changed) and copies the existing contact-form messages
into support_tickets / support_messages so the Nexus sees the history. Messages already marked
read become 'resolved'; unread ones become 'open'.
"""
from alembic import op
import sqlalchemy as sa


revision = 'h8d0f2a4c6e8'
down_revision = 'g7c9e1f3b5d7'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'support_tickets',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('subject', sa.String(length=200), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='open'),
        sa.Column('priority', sa.String(length=20), nullable=False, server_default='normal'),
        sa.Column('channel', sa.String(length=20), nullable=False, server_default='form'),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('user_email', sa.String(length=255), nullable=False),
        sa.Column('assignee', sa.String(length=100), nullable=True),
        sa.Column('source_contact_id', sa.Integer(), nullable=True, unique=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_support_tickets_user_id', 'support_tickets', ['user_id'])
    op.create_index('ix_support_tickets_updated_at', 'support_tickets', ['updated_at'])

    op.create_table(
        'support_messages',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ticket_id', sa.Integer(), sa.ForeignKey('support_tickets.id'), nullable=False),
        sa.Column('type', sa.String(length=10), nullable=False),
        sa.Column('author', sa.String(length=100), nullable=False),
        sa.Column('body_text', sa.Text(), nullable=False),
        sa.Column('body_html', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_support_messages_ticket_id', 'support_messages', ['ticket_id'])

    op.create_table(
        'nexus_api_keys',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('label', sa.String(length=100), nullable=False),
        sa.Column('key_prefix', sa.String(length=16), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False, unique=True),
        sa.Column('scopes', sa.String(length=100), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.String(length=120), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('revoked_at', sa.DateTime(), nullable=True),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('last_used_ip', sa.String(length=64), nullable=True),
    )

    op.create_table(
        'nexus_config',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('webhook_url', sa.String(length=500), nullable=True),
        sa.Column('webhook_secret', sa.String(length=80), nullable=True),
        sa.Column('ip_allowlist', sa.Text(), nullable=True),
        sa.Column('history_days', sa.Integer(), nullable=False, server_default='365'),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )

    op.create_table(
        'nexus_api_logs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('key_id', sa.Integer(), nullable=True),
        sa.Column('agent', sa.String(length=100), nullable=True),
        sa.Column('method', sa.String(length=8), nullable=False),
        sa.Column('path', sa.String(length=255), nullable=False),
        sa.Column('status', sa.Integer(), nullable=False),
        sa.Column('ip', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_nexus_api_logs_key_id', 'nexus_api_logs', ['key_id'])
    op.create_index('ix_nexus_api_logs_created_at', 'nexus_api_logs', ['created_at'])

    op.create_table(
        'nexus_idempotency',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('key_id', sa.Integer(), nullable=False),
        sa.Column('idem_key', sa.String(length=120), nullable=False),
        sa.Column('method', sa.String(length=8), nullable=False),
        sa.Column('path', sa.String(length=255), nullable=False),
        sa.Column('status', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('body', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('key_id', 'idem_key', 'method', 'path', name='uq_nexus_idem'),
    )
    op.create_index('ix_nexus_idempotency_created_at', 'nexus_idempotency', ['created_at'])

    op.create_table(
        'nexus_webhook_deliveries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('event', sa.String(length=40), nullable=False),
        sa.Column('object_id', sa.String(length=40), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('next_attempt_at', sa.DateTime(), nullable=True),
        sa.Column('last_status_code', sa.Integer(), nullable=True),
        sa.Column('last_error', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('delivered_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_nexus_webhook_deliveries_status', 'nexus_webhook_deliveries', ['status'])
    op.create_index('ix_nexus_webhook_deliveries_next_attempt_at', 'nexus_webhook_deliveries', ['next_attempt_at'])

    # Bring the existing contact-form history in, so support staff see it in the Nexus.
    op.execute("""
        INSERT INTO support_tickets (subject, status, priority, channel, user_id, user_email, assignee,
                                     source_contact_id, created_at, updated_at)
        SELECT COALESCE(NULLIF(TRIM(cm.subject), ''), 'General Inquiry'),
               CASE WHEN cm.is_read THEN 'resolved' ELSE 'open' END,
               'normal', 'form',
               (SELECT u.id FROM users u WHERE LOWER(u.email) = LOWER(TRIM(cm.email)) LIMIT 1),
               COALESCE(NULLIF(TRIM(cm.email), ''), 'unknown'),
               NULL, cm.id,
               COALESCE(cm.created_at, CURRENT_TIMESTAMP), COALESCE(cm.created_at, CURRENT_TIMESTAMP)
        FROM contact_messages cm
    """)
    op.execute("""
        INSERT INTO support_messages (ticket_id, type, author, body_text, created_at)
        SELECT t.id, 'user', COALESCE(NULLIF(TRIM(cm.name), ''), 'User'), COALESCE(cm.message, ''),
               COALESCE(cm.created_at, CURRENT_TIMESTAMP)
        FROM support_tickets t JOIN contact_messages cm ON cm.id = t.source_contact_id
    """)


def downgrade():
    op.drop_table('nexus_webhook_deliveries')
    op.drop_table('nexus_idempotency')
    op.drop_table('nexus_api_logs')
    op.drop_table('nexus_config')
    op.drop_table('nexus_api_keys')
    op.drop_table('support_messages')
    op.drop_table('support_tickets')
