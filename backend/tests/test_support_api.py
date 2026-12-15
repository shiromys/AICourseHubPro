"""
Tests for the Application Nexus Support API (backend/support_api.py).

Run against a throwaway Postgres (never the real database):
    DATABASE_URL=postgresql://... JWT_SECRET_KEY=x FRONTEND_URL=https://staging.example.com NEXUS_WEBHOOKS_SYNC=1 \
        python -m pytest backend/tests -q
The tests create every table they need (db.create_all) and wipe the Nexus tables between tests.
"""
import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

os.environ.setdefault('NEXUS_WEBHOOKS_SYNC', '1')
os.environ.setdefault('FRONTEND_URL', 'https://staging.example.com')

import support_api  # noqa: E402
from app import app  # noqa: E402
from database import db  # noqa: E402
from flask_jwt_extended import create_access_token  # noqa: E402
from models import (ContactMessage, Course, Enrollment, FlaggedPayment, LessonAttempt, NexusApiKey,  # noqa: E402
                    NexusApiLog, NexusConfig, NexusIdempotency, NexusWebhookDelivery, SupportMessage,
                    SupportTicket, User, UserActivity, AuditLog)

AGENT = {'X-Nexus-Agent': 'agent-7'}


@pytest.fixture(autouse=True)
def clean():
    with app.app_context():
        db.create_all()
        for M in (NexusWebhookDelivery, NexusIdempotency, NexusApiLog, NexusConfig, NexusApiKey, SupportMessage,
                  SupportTicket, FlaggedPayment, LessonAttempt, UserActivity, Enrollment, ContactMessage, AuditLog):
            M.query.delete()
        User.query.delete()
        Course.query.delete()
        db.session.commit()
    support_api._deps['send_email'] = lambda *a, **k: True      # never send real email from tests
    yield


@pytest.fixture
def client():
    return app.test_client()


def make_key(scopes=('support', 'billing:read', 'activity:read')):
    with app.app_context():
        row, plain = support_api._new_key('test key', list(scopes), 'admin@test')
        return plain, row.id


def H(key, **extra):
    return {'Authorization': f'Bearer {key}', **AGENT, **extra}


def seed():
    """Two courses, a paying learner (Ann), a banned learner, a deleted learner, one ticket for Ann."""
    with app.app_context():
        c1 = Course(title='AI for HR', price=29.0)
        c2 = Course(title='Prompt Analytics', price=29.0)
        db.session.add_all([c1, c2])
        ann = User(email='ann@example.com', password='HASHED-SECRET', name='Ann Lee', login_count=3,
                   last_login=datetime.utcnow() - timedelta(days=1))
        bob = User(email='bob@example.com', password='HASHED-SECRET', name='Bob', ban_expiry=datetime.utcnow() + timedelta(days=3))
        gone = User(email='gone@example.com', password='HASHED-SECRET', name='Gone', is_deleted=True)
        admin = User(email='admin@example.com', password='x', name='Admin', is_admin=True)
        db.session.add_all([ann, bob, gone, admin])
        db.session.commit()
        e1 = Enrollment(user_id=ann.id, course_id=c1.id, status='completed', progress=100, certificate_id='CERT-1',
                        stripe_session_id='cs_test_SECRETSESSION', payment_source='stripe', amount_paid_cents=2900, currency='USD',
                        completion_date=datetime.utcnow() - timedelta(days=2), enrolled_at=datetime.utcnow() - timedelta(days=10))
        e2 = Enrollment(user_id=ann.id, course_id=c2.id, status='in-progress', progress=40, payment_source='admin_grant',
                        enrolled_at=datetime.utcnow() - timedelta(days=5))
        db.session.add_all([e1, e2])
        db.session.add(FlaggedPayment(user_id=ann.id, course_id=c1.id, stripe_session_id='cs_test_DUP', payment_intent_id='pi_SECRET',
                                      amount_cents=2900, currency='usd', resolved=True, outcome='refunded',
                                      resolved_at=datetime.utcnow() - timedelta(days=1), created_at=datetime.utcnow() - timedelta(days=3),
                                      resolved_by='admin@example.com', resolution_note='private staff note'))
        now = datetime.utcnow()
        for et, detail, ago, cid in [
            ('signup', 'Created an account (email signup)', 20, None), ('login', 'Logged in', 2, None),
            ('login_failed', 'Failed login attempt (wrong password)', 3, None),
            ('page_view', 'Home', 1, None), ('lesson_progress', 'Reached module 1', 1, c1.id),
            ('quiz_attempt', 'Quiz attempt 1: 4/5 (80%) - passed', 4, c1.id),
            ('course_granted', 'Admin admin@example.com granted access to Prompt Analytics', 5, c2.id),
            ('ban_change', 'User banned for 3 days (by admin@example.com)', 1, None),
        ]:
            db.session.add(UserActivity(user_id=ann.id, event_type=et, detail=detail, course_id=cid, created_at=now - timedelta(days=ago),
                                        ip_address='203.0.113.9', user_agent='Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537'))
        db.session.add(LessonAttempt(user_id=ann.id, course_id=c1.id, module_idx=0, lesson_idx=2, kind='quiz', score=80.0, passed=True,
                                     answers={'0': 'b'}, created_at=now - timedelta(days=4)))
        cm = ContactMessage(name='Ann', email='ann@example.com', subject='Billing Question', message='I was charged twice')
        db.session.add(cm)
        db.session.commit()
        t = support_api.create_ticket_from_contact(cm)
        return {'ann': ann.id, 'bob': bob.id, 'gone': User.query.filter_by(email='gone@example.com').first().id,
                'admin': admin.id, 'ticket': t.id, 'contact': cm.id, 'c1': c1.id}


# ------------------------------------------------------------------ authentication
def test_requires_a_valid_key(client):
    ids = seed()
    assert client.get('/support/v1/tickets').status_code == 401
    r = client.get('/support/v1/tickets', headers={'Authorization': 'Bearer nxk_not-a-real-key-at-all', **AGENT})
    assert r.status_code == 401 and r.get_json()['error']['code'] == 'invalid_key'
    key, _ = make_key()
    assert client.get('/support/v1/tickets', headers=H(key)).status_code == 200


def test_key_never_accepted_in_url(client):
    key, _ = make_key()
    assert client.get(f'/support/v1/tickets?key={key}&api_key={key}', headers=AGENT).status_code == 401


def test_agent_header_required_for_data_but_not_for_monitoring(client):
    key, _ = make_key()
    assert client.get('/support/v1/tickets', headers={'Authorization': f'Bearer {key}'}).get_json()['error']['code'] == 'agent_required'
    assert client.get('/support/v1/health', headers={'Authorization': f'Bearer {key}'}).status_code == 200
    bad = client.get('/support/v1/tickets', headers={'Authorization': f'Bearer {key}', 'X-Nexus-Agent': 'a b<script>'})
    assert bad.status_code == 400


def test_scopes_are_enforced(client):
    seed()
    support_only, _ = make_key(['support'])
    billing_only, _ = make_key(['billing:read'])
    activity_only, _ = make_key(['activity:read'])
    uid = 1
    with app.app_context():
        uid = User.query.filter_by(email='ann@example.com').first().id
    assert client.get('/support/v1/tickets', headers=H(billing_only)).status_code == 403
    assert client.get(f'/support/v1/users/{uid}/billing', headers=H(support_only)).status_code == 403
    assert client.get(f'/support/v1/users/{uid}/billing/events', headers=H(activity_only)).status_code == 403
    assert client.get(f'/support/v1/users/{uid}/activity', headers=H(billing_only)).status_code == 403
    assert client.get(f'/support/v1/users/{uid}/billing', headers=H(billing_only)).status_code == 200
    assert client.get(f'/support/v1/users/{uid}/activity', headers=H(activity_only)).status_code == 200
    assert client.get('/support/v1/health', headers=H(billing_only)).status_code == 200   # any valid key may check health


def test_revoked_expired_and_rotated_keys(client):
    key, kid = make_key()
    assert client.get('/support/v1/tickets', headers=H(key)).status_code == 200
    with app.app_context():
        k = db.session.get(NexusApiKey, kid)
        k.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.session.commit()
    assert client.get('/support/v1/tickets', headers=H(key)).status_code == 401
    with app.app_context():
        k = db.session.get(NexusApiKey, kid)
        k.expires_at, k.revoked_at = None, datetime.utcnow()
        db.session.commit()
    assert client.get('/support/v1/tickets', headers=H(key)).status_code == 401


def test_only_a_hash_of_the_key_is_stored():
    key, kid = make_key()
    with app.app_context():
        k = db.session.get(NexusApiKey, kid)
        assert key not in (k.key_hash, k.key_prefix) and k.key_hash == hashlib.sha256(key.encode()).hexdigest()
        assert key.startswith(k.key_prefix) and len(k.key_prefix) < len(key)


def test_ip_allowlist(client):
    key, _ = make_key()
    with app.app_context():
        cfg = support_api._config()
        cfg.ip_allowlist = '198.51.100.0/24'
        db.session.commit()
    r = client.get('/support/v1/tickets', headers=H(key), environ_base={'REMOTE_ADDR': '192.0.2.1'})
    assert r.status_code == 403 and r.get_json()['error']['code'] == 'ip_not_allowed'
    assert client.get('/support/v1/tickets', headers=H(key), environ_base={'REMOTE_ADDR': '198.51.100.77'}).status_code == 200


def test_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    key, _ = make_key()
    monkeypatch.setattr(support_api, 'RATE_LIMIT_PER_MINUTE', 3)
    codes = [client.get('/support/v1/health', headers=H(key)).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429
    assert client.get('/support/v1/health', headers=H(key)).headers.get('Retry-After')


def test_every_call_is_audit_logged_with_the_agent(client):
    key, kid = make_key()
    client.get('/support/v1/tickets', headers=H(key))
    with app.app_context():
        row = NexusApiLog.query.filter_by(key_id=kid).order_by(NexusApiLog.id.desc()).first()
        assert row.agent == 'agent-7' and row.path == '/support/v1/tickets' and row.method == 'GET' and row.status == 200


def test_unknown_endpoint_uses_standard_error_shape(client):
    key, _ = make_key()
    r = client.get('/support/v1/nope', headers=H(key))
    assert r.status_code == 404 and set(r.get_json()['error']) == {'code', 'message'}


# ------------------------------------------------------------------ meta
def test_health_manifest_status(client):
    key, _ = make_key()
    h = client.get('/support/v1/health', headers=H(key)).get_json()
    assert h['status'] == 'ok' and set(h['capabilities']) == {'billing', 'activity', 'sections', 'actions'}
    m = client.get('/support/v1/manifest', headers=H(key)).get_json()
    assert m['app_name'] == 'AICourseHubPro' and m['user_label'] == 'student' and m['spec_version'] == '1'
    assert m['capabilities'] == h['capabilities'] and {s['layout'] for s in m['sections']} <= {'summary', 'table', 'timeline', 'metrics'}
    assert m['admin_url'].startswith('https://staging.example.com')
    s = client.get('/support/v1/status', headers=H(key)).get_json()
    assert s['state'] in ('operational', 'degraded', 'outage') and 'updated_at' in s


# ------------------------------------------------------------------ tickets
def test_ticket_list_and_detail_shapes(client):
    ids = seed()
    key, _ = make_key()
    lst = client.get('/support/v1/tickets', headers=H(key)).get_json()
    t = lst['items'][0]
    assert set(t) >= {'id', 'subject', 'status', 'priority', 'channel', 'user_id', 'user_email', 'assignee', 'created_at',
                      'updated_at', 'last_message_preview'}
    assert t['status'] == 'open' and t['channel'] == 'form' and t['user_id'] == str(ids['ann']) and t['assignee'] is None
    assert t['last_message_preview'] == 'I was charged twice' and t['created_at'].endswith('Z')
    d = client.get(f"/support/v1/tickets/{t['id']}", headers=H(key)).get_json()
    m = d['messages'][0]
    assert set(m) >= {'id', 'ticket_id', 'type', 'author', 'body_text', 'body_html', 'attachments', 'created_at'}
    assert m['type'] == 'user' and m['attachments'] == []
    assert client.get('/support/v1/tickets/99999', headers=H(key)).status_code == 404


def test_ticket_filters_search_and_paging(client):
    seed()
    key, _ = make_key()
    with app.app_context():
        base = datetime.utcnow()
        for i in range(5):
            db.session.add(SupportTicket(subject=f'Extra {i}', status='pending' if i % 2 else 'open', user_email=f'x{i}@e.com',
                                         updated_at=base + timedelta(minutes=i + 1), created_at=base))
        db.session.commit()
    seen, cursor = [], None
    while True:
        r = client.get('/support/v1/tickets?limit=2' + (f'&cursor={cursor}' if cursor else ''), headers=H(key)).get_json()
        seen += [t['id'] for t in r['items']]
        cursor = r.get('next_cursor')
        if not cursor:
            break
    assert len(seen) == 6 and len(set(seen)) == 6
    assert all(t['status'] == 'pending' for t in client.get('/support/v1/tickets?status=pending', headers=H(key)).get_json()['items'])
    assert len(client.get('/support/v1/tickets?q=charged%20twice', headers=H(key)).get_json()['items']) == 1
    assert len(client.get('/support/v1/tickets?q=x3@e.com', headers=H(key)).get_json()['items']) == 1
    since = (datetime.utcnow() + timedelta(minutes=3, seconds=30)).strftime('%Y-%m-%dT%H:%M:%SZ')
    assert len(client.get(f'/support/v1/tickets?updated_since={since}', headers=H(key)).get_json()['items']) == 2
    assert client.get('/support/v1/tickets?limit=500', headers=H(key)).status_code == 400
    assert client.get('/support/v1/tickets?status=bogus', headers=H(key)).status_code == 400
    assert client.get('/support/v1/tickets?updated_since=yesterday', headers=H(key)).status_code == 400
    assert client.get('/support/v1/tickets?q=%25', headers=H(key)).get_json()['items'] == []   # % is a plain character


def test_reply_sends_email_from_the_app_and_records_it(client):
    ids = seed()
    key, _ = make_key()
    sent = []
    support_api._deps['send_email'] = lambda *a, **k: sent.append((a, k)) or True
    r = client.post(f"/support/v1/tickets/{ids['ticket']}/messages", headers=H(key),
                    json={'type': 'reply', 'body_text': 'Hi Ann,\nWe refunded you <b>today</b>.'})
    assert r.status_code == 201
    body = r.get_json()
    assert body['type'] == 'reply' and body['author'] == 'agent-7'
    (args, kw) = sent[0]
    assert args[0] == 'ann@example.com' and args[1].startswith('Re: Billing Question') and f"#{ids['ticket']}" in args[1]
    assert '&lt;b&gt;' in args[2] and '<b>' not in args[2]          # what the agent typed cannot inject markup
    assert kw['headers']['In-Reply-To'] == kw['headers']['References'] and kw['reply_to']
    with app.app_context():
        assert db.session.get(ContactMessage, ids['contact']).is_read is True
        assert UserActivity.query.filter_by(user_id=ids['ann'], event_type='ticket').count() == 1


def test_note_is_internal_and_sends_no_email(client):
    ids = seed()
    key, _ = make_key()
    sent = []
    support_api._deps['send_email'] = lambda *a, **k: sent.append(1) or True
    r = client.post(f"/support/v1/tickets/{ids['ticket']}/messages", headers=H(key), json={'type': 'note', 'body_text': 'Checked Stripe'})
    assert r.status_code == 201 and sent == []


def test_reply_failure_records_nothing_and_can_be_retried(client):
    ids = seed()
    key, _ = make_key()
    support_api._deps['send_email'] = lambda *a, **k: False
    url = f"/support/v1/tickets/{ids['ticket']}/messages"
    r = client.post(url, headers=H(key, **{'Idempotency-Key': 'k-1'}), json={'type': 'reply', 'body_text': 'Hello'})
    assert r.status_code == 502 and r.get_json()['error']['code'] == 'email_failed'
    with app.app_context():
        assert SupportMessage.query.filter_by(ticket_id=ids['ticket'], type='reply').count() == 0
    support_api._deps['send_email'] = lambda *a, **k: True
    r2 = client.post(url, headers=H(key, **{'Idempotency-Key': 'k-1'}), json={'type': 'reply', 'body_text': 'Hello'})
    assert r2.status_code == 201


def test_idempotency_key_prevents_double_send(client):
    ids = seed()
    key, _ = make_key()
    sent = []
    support_api._deps['send_email'] = lambda *a, **k: sent.append(1) or True
    url = f"/support/v1/tickets/{ids['ticket']}/messages"
    a = client.post(url, headers=H(key, **{'Idempotency-Key': 'same'}), json={'type': 'reply', 'body_text': 'Once only'})
    b = client.post(url, headers=H(key, **{'Idempotency-Key': 'same'}), json={'type': 'reply', 'body_text': 'Once only'})
    assert a.status_code == b.status_code == 201 and a.get_json() == b.get_json()
    assert b.headers.get('Idempotent-Replayed') == 'true' and len(sent) == 1
    with app.app_context():
        assert SupportMessage.query.filter_by(ticket_id=ids['ticket'], type='reply').count() == 1


def test_message_validation(client):
    ids = seed()
    key, _ = make_key()
    url = f"/support/v1/tickets/{ids['ticket']}/messages"
    for bad in ({}, {'type': 'reply'}, {'type': 'shout', 'body_text': 'x'}, {'type': 'reply', 'body_text': '   '},
                {'type': 'reply', 'body_text': 'x' * 20001}):
        assert client.post(url, headers=H(key), json=bad).status_code == 400
    assert client.post(url, headers=H(key), data='not json').status_code == 400
    with app.app_context():
        t = db.session.get(SupportTicket, ids['ticket'])
        t.user_email = 'unknown'
        db.session.commit()
    assert client.post(url, headers=H(key), json={'type': 'reply', 'body_text': 'hi'}).status_code == 422


def test_patch_ticket(client):
    ids = seed()
    key, _ = make_key()
    url = f"/support/v1/tickets/{ids['ticket']}"
    r = client.patch(url, headers=H(key), json={'status': 'pending', 'priority': 'high', 'assignee': 'agent-7'})
    assert r.status_code == 200 and r.get_json()['status'] == 'pending' and r.get_json()['assignee'] == 'agent-7'
    assert client.patch(url, headers=H(key), json={'assignee': None}).get_json()['assignee'] is None
    for bad in ({}, {'status': 'done'}, {'priority': 'asap'}, {'assignee': 5}, {'subject': 'hack'}):
        assert client.patch(url, headers=H(key), json=bad).status_code == 400
    client.patch(url, headers=H(key), json={'status': 'resolved'})
    with app.app_context():
        assert db.session.get(ContactMessage, ids['contact']).is_read is True


# ------------------------------------------------------------------ users
def test_users_lookup(client):
    ids = seed()
    key, _ = make_key()
    u = client.get(f"/support/v1/users/{ids['ann']}", headers=H(key)).get_json()
    assert set(u) >= {'id', 'name', 'email', 'plan', 'account_status', 'created_at', 'last_active_at', 'admin_url', 'email_verified'}
    assert u['account_status'] == 'active' and u['email_verified'] is False and u['plan'].startswith('Pay per course')
    assert 'password' not in json.dumps(u).lower() and 'HASHED' not in json.dumps(u)
    assert u['admin_url'].startswith('https://staging.example.com/admin') and 'ann%40example.com' in u['admin_url']
    assert client.get(f"/support/v1/users/{ids['bob']}", headers=H(key)).get_json()['account_status'] == 'suspended'
    assert client.get(f"/support/v1/users/{ids['gone']}", headers=H(key)).status_code == 404     # deleted = gone
    by_email = client.get('/support/v1/users?email=ANN@example.com', headers=H(key)).get_json()['items']
    assert [x['id'] for x in by_email] == [str(ids['ann'])]
    assert len(client.get('/support/v1/users?q=lee', headers=H(key)).get_json()['items']) == 1
    all_ids = [x['id'] for x in client.get('/support/v1/users', headers=H(key)).get_json()['items']]
    assert str(ids['gone']) not in all_ids
    tix = client.get(f"/support/v1/users/{ids['ann']}/tickets", headers=H(key)).get_json()['items']
    assert len(tix) == 1 and tix[0]['id'] == str(ids['ticket'])


def test_email_verified_only_after_the_person_proves_control(client):
    ids = seed()
    key, _ = make_key()
    with app.app_context():
        db.session.add(UserActivity(user_id=ids['ann'], event_type='password_reset', detail='Password changed via reset link'))
        db.session.commit()
    assert client.get(f"/support/v1/users/{ids['ann']}", headers=H(key)).get_json()['email_verified'] is True


# ------------------------------------------------------------------ billing
def test_billing_summary_and_events_have_no_payment_secrets(client):
    ids = seed()
    key, _ = make_key()
    b = client.get(f"/support/v1/users/{ids['ann']}/billing", headers=H(key)).get_json()
    assert b['plan_status'] == 'active' and b['billing_period'] == 'one_time' and b['amount_due'] == '0.00' and b['currency'] == 'USD'
    assert b['payment_method_type'] in ('card', 'bank_transfer', 'wallet', 'other', 'none') and b['next_renewal_at'] is None
    ev = client.get(f"/support/v1/users/{ids['ann']}/billing/events", headers=H(key)).get_json()['items']
    types = [e['type'] for e in ev]
    assert 'payment_succeeded' in types and 'refunded' in types and 'plan_changed' in types
    pay = next(e for e in ev if e['id'].startswith('enr-') and e['type'] == 'payment_succeeded')
    assert pay['amount'] == '29.00' and pay['status'] == 'paid' and 'AI for HR' in pay['description']
    assert next(e for e in ev if e['type'] == 'refunded')['status'] == 'refunded'
    assert [e['occurred_at'] for e in ev] == sorted([e['occurred_at'] for e in ev], reverse=True)       # newest first
    blob = json.dumps([b, ev])
    for secret in ('cs_test', 'pi_', 'SECRET', 'private staff note', 'admin@example.com'):
        assert secret not in blob
    assert len(client.get(f"/support/v1/users/{ids['ann']}/billing/events?type=refunded", headers=H(key)).get_json()['items']) == 1
    assert client.get(f"/support/v1/users/{ids['ann']}/billing/events?since=garbage", headers=H(key)).status_code == 400
    none = client.get(f"/support/v1/users/{ids['bob']}/billing", headers=H(key)).get_json()
    assert none['plan_status'] == 'none' and none['payment_method_type'] == 'none' and none['billing_period'] == 'none'


def test_billing_and_activity_are_read_only(client):
    ids = seed()
    key, _ = make_key()
    for path in (f"/support/v1/users/{ids['ann']}/billing", f"/support/v1/users/{ids['ann']}/billing/events",
                 f"/support/v1/users/{ids['ann']}/activity", f"/support/v1/users/{ids['ann']}/sections"):
        for method in ('post', 'put', 'patch', 'delete'):
            assert getattr(client, method)(path, headers=H(key), json={}).status_code in (404, 405)


def test_history_limit_is_enforced_and_configurable(client):
    ids = seed()
    key, _ = make_key()
    with app.app_context():
        db.session.add(UserActivity(user_id=ids['ann'], event_type='login', detail='Logged in',
                                    created_at=datetime.utcnow() - timedelta(days=400)))
        db.session.commit()
    all_ = client.get(f"/support/v1/users/{ids['ann']}/activity?limit=100", headers=H(key)).get_json()['items']
    oldest = min(e['occurred_at'] for e in all_)
    assert oldest > (datetime.utcnow() - timedelta(days=366)).strftime('%Y-%m-%dT%H:%M:%SZ')   # nothing past 12 months
    with app.app_context():
        support_api._config().history_days = 3
        db.session.commit()
    short = client.get(f"/support/v1/users/{ids['ann']}/activity?limit=100", headers=H(key)).get_json()['items']
    assert 0 < len(short) < len(all_)


# ------------------------------------------------------------------ activity
def test_activity_timeline_is_filtered_and_private(client):
    ids = seed()
    key, _ = make_key()
    ev = client.get(f"/support/v1/users/{ids['ann']}/activity?limit=100", headers=H(key)).get_json()['items']
    assert set(ev[0]) >= {'id', 'type', 'occurred_at', 'summary', 'area', 'outcome', 'device', 'country'}
    types = {e['type'] for e in ev}
    assert types <= {'signup', 'sign_in', 'sign_in_failed', 'action', 'error', 'plan_change', 'payment', 'ticket', 'other'}
    assert 'sign_in' in types and 'sign_in_failed' in types and 'ticket' in types and 'plan_change' in types
    summaries = ' | '.join(e['summary'] for e in ev)
    assert 'Home' not in summaries and 'Reached module' not in summaries                       # page views / lesson progress left out
    assert 'admin@example.com' not in json.dumps(ev) and '203.0.113.9' not in json.dumps(ev)  # no staff identities, never an IP
    assert all(len(e['summary']) <= 200 for e in ev)
    failed = next(e for e in ev if e['type'] == 'sign_in_failed')
    assert failed['outcome'] == 'failed' and failed['country'] is None
    assert next(e for e in ev if e['type'] == 'sign_in')['device'] == 'Chrome on Windows (Desktop)'
    assert [e['occurred_at'] for e in ev] == sorted([e['occurred_at'] for e in ev], reverse=True)
    assert all(e['type'] == 'sign_in' for e in client.get(f"/support/v1/users/{ids['ann']}/activity?type=sign_in", headers=H(key)).get_json()['items'])
    page1 = client.get(f"/support/v1/users/{ids['ann']}/activity?limit=2", headers=H(key)).get_json()
    page2 = client.get(f"/support/v1/users/{ids['ann']}/activity?limit=2&cursor={page1['next_cursor']}", headers=H(key)).get_json()
    assert page1['items'][0]['id'] != page2['items'][0]['id']


# ------------------------------------------------------------------ sections
def test_sections_follow_the_standard_layouts(client):
    ids = seed()
    key, _ = make_key()
    man = client.get('/support/v1/manifest', headers=H(key)).get_json()['sections']
    sec = client.get(f"/support/v1/users/{ids['ann']}/sections", headers=H(key)).get_json()['sections']
    assert [(s['id'], s['title'], s['layout']) for s in sec] == [(m['id'], m['title'], m['layout']) for m in man]
    for s in sec:
        if s['layout'] == 'summary':
            assert all(set(i) == {'label', 'value'} for i in s['items'])
        else:
            keys = {c['key'] for c in s['columns']}
            assert len(s['rows']) <= 50
            for row in s['rows']:
                assert set(row) - {'status'} == keys and row.get('status') in ('ok', 'warning', 'error', 'info')
        blob = json.dumps(s)
        assert all(len(v) <= 200 for v in __import__('re').findall(r'"([^"]*)"', blob))
        assert 'cs_test' not in blob and 'HASHED' not in blob
    courses = next(s for s in sec if s['id'] == 'courses')
    assert {r['course'] for r in courses['rows']} == {'AI for HR', 'Prompt Analytics'}
    results = next(s for s in sec if s['id'] == 'results')
    assert results['rows'][0]['result'] == 'Passed' and '"b"' not in json.dumps(results)      # answers are never shown
    assert client.get(f"/support/v1/users/{ids['gone']}/sections", headers=H(key)).status_code == 404


# ------------------------------------------------------------------ webhooks
class FakeResp:
    def __init__(self, code):
        self.status_code = code


def configure_webhook(url='https://nexus.example.com/hooks/aicoursehubpro'):
    with app.app_context():
        cfg = support_api._config()
        cfg.webhook_url, cfg.webhook_secret = url, 'whsec_test'
        db.session.commit()


def test_webhook_is_signed_and_has_the_standard_body(monkeypatch):
    calls = []
    monkeypatch.setattr(support_api.requests, 'post', lambda url, **kw: calls.append((url, kw)) or FakeResp(200))
    configure_webhook()
    seed()                                      # creating a ticket from the contact form fires ticket.created
    (url, kw) = calls[0]
    body = json.loads(kw['data'])
    assert url == 'https://nexus.example.com/hooks/aicoursehubpro'
    assert body['event'] == 'ticket.created' and body['app'] == 'AICourseHubPro' and body['id'] and body['timestamp'].endswith('Z')
    expect = 'sha256=' + hmac.new(b'whsec_test', kw['data'], hashlib.sha256).hexdigest()
    assert kw['headers']['X-Signature'] == expect and kw['allow_redirects'] is False
    with app.app_context():
        assert NexusWebhookDelivery.query.first().status == 'delivered'


def test_all_four_events_fire(client, monkeypatch):
    events = []
    monkeypatch.setattr(support_api.requests, 'post', lambda url, **kw: events.append(json.loads(kw['data'])['event']) or FakeResp(204))
    ids = seed()
    configure_webhook()
    key, _ = make_key()
    client.post(f"/support/v1/tickets/{ids['ticket']}/messages", headers=H(key), json={'type': 'note', 'body_text': 'n'})
    client.patch(f"/support/v1/tickets/{ids['ticket']}", headers=H(key), json={'priority': 'urgent'})
    client.patch(f"/support/v1/tickets/{ids['ticket']}", headers=H(key), json={'priority': 'urgent'})     # no change -> no event
    with app.app_context():
        token = create_access_token(identity=str(ids['admin']))
    r = client.delete(f"/api/users/{ids['bob']}/delete", headers={'Authorization': f'Bearer {token}'})
    assert r.status_code == 200
    assert events == ['message.created', 'ticket.updated', 'user.deleted']


def test_failed_webhooks_are_retried_with_growing_delays(monkeypatch):
    monkeypatch.setattr(support_api.requests, 'post', lambda url, **kw: FakeResp(500))
    configure_webhook()
    with app.app_context():
        did = support_api.fire_event('ticket.updated', 5)
        row = db.session.get(NexusWebhookDelivery, did)
        assert row.status == 'pending' and row.attempts == 1 and row.last_status_code == 500
        waits = []
        for i in range(len(support_api.WEBHOOK_RETRY_DELAYS)):
            waits.append(round((row.next_attempt_at - datetime.utcnow()).total_seconds()))
            row.next_attempt_at = datetime.utcnow() - timedelta(seconds=1)      # pretend the wait has passed
            db.session.commit()
            support_api.process_due_deliveries()
            row = db.session.get(NexusWebhookDelivery, did)
        assert waits == sorted(waits) and sum(support_api.WEBHOOK_RETRY_DELAYS) >= 24 * 3600
        assert row.status == 'failed' and row.attempts == len(support_api.WEBHOOK_RETRY_DELAYS) + 1


def test_retry_job_delivers_after_the_nexus_recovers(monkeypatch):
    state = {'code': 503}
    monkeypatch.setattr(support_api.requests, 'post', lambda url, **kw: FakeResp(state['code']))
    configure_webhook()
    with app.app_context():
        did = support_api.fire_event('ticket.created', 9)
        row = db.session.get(NexusWebhookDelivery, did)
        assert row.status == 'pending'
        state['code'] = 200
        row.next_attempt_at = datetime.utcnow() - timedelta(seconds=1)
        db.session.commit()
        assert support_api.process_due_deliveries() == (1, 1)
        assert db.session.get(NexusWebhookDelivery, did).status == 'delivered'


def test_cron_endpoint_needs_the_secret(client, monkeypatch):
    monkeypatch.setenv('CRON_SECRET', 'cron-s')
    assert client.post('/api/nexus/cron/webhooks').status_code == 403
    assert client.post('/api/nexus/cron/webhooks', headers={'X-Cron-Secret': 'cron-s'}).status_code == 200


def test_no_webhook_is_sent_until_one_is_configured(monkeypatch):
    calls = []
    monkeypatch.setattr(support_api.requests, 'post', lambda *a, **k: calls.append(1) or FakeResp(200))
    seed()
    assert calls == []


# ------------------------------------------------------------------ admin endpoints
def admin_headers():
    with app.app_context():
        admin = User.query.filter_by(email='admin@example.com').first()
        return {'Authorization': 'Bearer ' + create_access_token(identity=str(admin.id))}


def test_admin_endpoints_need_an_admin(client):
    seed()
    with app.app_context():
        ann = User.query.filter_by(email='ann@example.com').first()
        tok = create_access_token(identity=str(ann.id))
    assert client.get('/api/admin/nexus').status_code == 401
    assert client.get('/api/admin/nexus', headers={'Authorization': f'Bearer {tok}'}).status_code == 403
    assert client.post('/api/admin/nexus/keys', headers={'Authorization': f'Bearer {tok}'}, json={'label': 'x', 'scopes': ['support']}).status_code == 403


def test_admin_key_lifecycle(client):
    seed()
    ah = admin_headers()
    r = client.post('/api/admin/nexus/keys', headers=ah, json={'label': 'Nexus - staging', 'scopes': ['support', 'billing:read', 'activity:read']})
    assert r.status_code == 201
    key = r.get_json()['key']
    assert key.startswith('nxk_') and client.get('/support/v1/health', headers=H(key)).status_code == 200
    ov = client.get('/api/admin/nexus', headers={**ah, 'X-Forwarded-Host': 'api.example.com', 'X-Forwarded-Proto': 'https'}).get_json()
    assert key not in json.dumps(ov) and ov['keys'][0]['label'] == 'Nexus - staging' and ov['keys'][0]['status'] == 'active'
    assert ov['support_api_url'] == 'https://api.example.com/support/v1'
    assert client.post('/api/admin/nexus/keys', headers=ah, json={'label': '', 'scopes': ['support']}).status_code == 400
    assert client.post('/api/admin/nexus/keys', headers=ah, json={'label': 'x', 'scopes': ['delete_everything']}).status_code == 400
    kid = ov['keys'][0]['id']
    # rotate: both keys work during the grace period (no downtime), then the old one is gone
    rot = client.post(f'/api/admin/nexus/keys/{kid}/rotate', headers=ah, json={'grace_hours': 24}).get_json()
    new_key = rot['key']
    assert new_key != key and rot['old_key']['status'] == 'expiring' and rot['record']['scopes'] == ['support', 'billing:read', 'activity:read']
    assert client.get('/support/v1/health', headers=H(key)).status_code == 200
    assert client.get('/support/v1/health', headers=H(new_key)).status_code == 200
    with app.app_context():
        k = db.session.get(NexusApiKey, kid)
        k.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.session.commit()
    assert client.get('/support/v1/health', headers=H(key)).status_code == 401
    new_id = rot['record']['id']
    assert client.post(f'/api/admin/nexus/keys/{new_id}/revoke', headers=ah).status_code == 200
    assert client.get('/support/v1/health', headers=H(new_key)).status_code == 401
    with app.app_context():
        actions = [a.action for a in AuditLog.query.all()]
        assert {'Nexus API Key Created', 'Nexus API Key Rotated', 'Nexus API Key Revoked'} <= set(actions)
        assert key not in ' '.join(a.details or '' for a in AuditLog.query.all())      # secrets never reach the audit log


def test_admin_config_webhook_and_secret(client, monkeypatch):
    seed()
    ah = admin_headers()
    for bad in ('http://nexus.example.com/h', 'https://localhost/h', 'https://10.0.0.5/h', 'https://user:pw@nexus.example.com/h', 'ftp://x.com'):
        assert client.put('/api/admin/nexus/config', headers=ah, json={'webhook_url': bad}).status_code == 400
    assert client.put('/api/admin/nexus/config', headers=ah, json={'ip_allowlist': 'not-an-ip'}).status_code == 400
    assert client.put('/api/admin/nexus/config', headers=ah, json={'history_days': 4000}).status_code == 400
    ok = client.put('/api/admin/nexus/config', headers=ah, json={'webhook_url': 'https://nexus.example.com/hooks/x', 'ip_allowlist': '198.51.100.7, 203.0.113.0/24',
                                                                  'history_days': 180})
    assert ok.status_code == 200 and ok.get_json()['config']['has_webhook_secret'] is True
    secret = client.get('/api/admin/nexus/webhook-secret', headers=ah).get_json()['secret']
    assert secret.startswith('whsec_') and client.get('/api/admin/nexus/webhook-secret', headers=ah).get_json()['secret'] == secret
    assert secret not in json.dumps(client.get('/api/admin/nexus', headers=ah).get_json())
    new_secret = client.post('/api/admin/nexus/webhook-secret/regenerate', headers=ah).get_json()['secret']
    assert new_secret != secret
    calls = []
    monkeypatch.setattr(support_api.requests, 'post', lambda url, **kw: calls.append(kw) or FakeResp(200))
    t = client.post('/api/admin/nexus/webhook-test', headers=ah).get_json()['delivery']
    assert t['status'] == 'delivered' and json.loads(calls[0]['data'])['event'] == 'webhook.test'
    assert calls[0]['headers']['X-Signature'] == 'sha256=' + hmac.new(new_secret.encode(), calls[0]['data'], hashlib.sha256).hexdigest()
    assert len(client.get('/api/admin/nexus/deliveries', headers=ah).get_json()['items']) == 1


def test_admin_can_set_the_nexus_signing_secret(client, monkeypatch):
    seed()
    ah = admin_headers()
    client.put('/api/admin/nexus/config', headers=ah, json={'webhook_url': 'https://nexus.example.com/hooks/x'})
    for bad in ('short', 'has a space in the middle of it', 'x' * 300):
        assert client.put('/api/admin/nexus/config', headers=ah, json={'webhook_secret': bad}).status_code == 400
    given = 'test-secret-from-the-nexus-0123456789abcdef'
    assert client.put('/api/admin/nexus/config', headers=ah, json={'webhook_secret': ' ' + given + ' '}).status_code == 200
    assert client.get('/api/admin/nexus/webhook-secret', headers=ah).get_json()['secret'] == given
    calls = []
    monkeypatch.setattr(support_api.requests, 'post', lambda url, **kw: calls.append(kw) or FakeResp(200))
    client.post('/api/admin/nexus/webhook-test', headers=ah)
    assert calls[0]['headers']['X-Signature'] == 'sha256=' + hmac.new(given.encode(), calls[0]['data'], hashlib.sha256).hexdigest()


def test_admin_call_log(client):
    seed()
    key, _ = make_key()
    client.get('/support/v1/tickets', headers=H(key))
    log = client.get('/api/admin/nexus/calls', headers=admin_headers()).get_json()
    assert log['total'] >= 1 and log['items'][0]['agent'] == 'agent-7' and log['items'][0]['path'] == '/support/v1/tickets'


# ------------------------------------------------------------------ guests (spec v4.2) and billing detail (spec v4.1)
def _write_in(email, name='Zed', subject='Course Support', message='Cannot open lesson 2'):
    with app.app_context():
        cm = ContactMessage(name=name, email=email, subject=subject, message=message)
        db.session.add(cm)
        db.session.commit()
        return support_api.create_ticket_from_contact(cm).id


def test_guest_who_only_wrote_in_is_a_user_with_an_id(client):
    seed()
    key, _ = make_key()
    tid = _write_in('zed@example.com')
    t = client.get(f'/support/v1/tickets/{tid}', headers=H(key)).get_json()
    gid = t['user_id']
    assert gid.startswith('g-') and t['user_email'] == 'zed@example.com'
    u = client.get(f'/support/v1/users/{gid}', headers=H(key)).get_json()
    assert u['id'] == gid and u['account_type'] == 'guest' and u['email'] == 'zed@example.com' and u['name'] == 'Zed'
    assert u['email_verified'] is False and u['account_status'] == 'active' and u['previous_ids'] == []
    found = client.get('/support/v1/users?email=ZED@example.com', headers=H(key)).get_json()['items']
    assert [x['id'] for x in found] == [gid]
    # An address used as the id (what the Nexus falls back to when a ticket has no id) works too.
    assert client.get('/support/v1/users/zed%40example.com', headers=H(key)).get_json()['id'] == gid
    assert [x['id'] for x in client.get(f'/support/v1/users/{gid}/tickets', headers=H(key)).get_json()['items']] == [str(tid)]
    bill = client.get(f'/support/v1/users/{gid}/billing', headers=H(key))
    assert bill.status_code == 200
    b = bill.get_json()
    assert b['user_id'] == gid and b['plan_status'] == 'none' and b['items'] == [] and b['total_paid'] == '0.00' and b['last_payment_at'] is None
    assert client.get(f'/support/v1/users/{gid}/billing/events', headers=H(key)).get_json()['items'] == []
    act = client.get(f'/support/v1/users/{gid}/activity', headers=H(key)).get_json()['items']
    assert [e['type'] for e in act] == ['ticket']
    sec = client.get(f'/support/v1/users/{gid}/sections', headers=H(key))
    assert sec.status_code == 200 and sec.get_json()['user_id'] == gid
    assert {x['id'] for x in sec.get_json()['sections']} == {'account', 'courses', 'results', 'certificates'}
    for bad in ('g-999999', 'abc', 'g-', '999999'):
        assert client.get(f'/support/v1/users/{bad}', headers=H(key)).status_code == 404


def test_guest_search_and_deleted_people(client):
    ids = seed()
    key, _ = make_key()
    _write_in('zed@example.com')
    _write_in('gone@example.com')              # an address that belonged to a deleted account is never a guest
    names = {x['email'] for x in client.get('/support/v1/users?q=example.com', headers=H(key)).get_json()['items']}
    assert 'zed@example.com' in names and 'gone@example.com' not in names
    assert client.get('/support/v1/users?email=gone@example.com', headers=H(key)).get_json()['items'] == []
    assert client.get('/support/v1/users/gone%40example.com', headers=H(key)).status_code == 404
    assert client.get(f"/support/v1/users/{ids['gone']}", headers=H(key)).status_code == 404


def test_guest_who_registers_keeps_their_history(client):
    seed()
    key, _ = make_key()
    tid = _write_in('yan@example.com', name='Yan')
    gid = client.get(f'/support/v1/tickets/{tid}', headers=H(key)).get_json()['user_id']
    assert gid.startswith('g-')
    with app.app_context():
        yan = User(email='yan@example.com', password='HASHED', name='Yan')
        db.session.add(yan)
        db.session.commit()
        new_id = str(yan.id)
    assert client.get(f'/support/v1/tickets/{tid}', headers=H(key)).get_json()['user_id'] == new_id
    for path in (gid, new_id):
        u = client.get(f'/support/v1/users/{path}', headers=H(key)).get_json()
        assert u['id'] == new_id and u['account_type'] == 'registered' and u['previous_ids'] == [gid]
    assert [x['id'] for x in client.get(f'/support/v1/users/{new_id}/tickets', headers=H(key)).get_json()['items']] == [str(tid)]


def test_guest_checkout_account_is_a_guest_until_it_is_set_up(client):
    seed()
    key, _ = make_key()
    with app.app_context():
        u = User(email='pat@example.com', password='x', name='Pat', signup_source='guest_checkout', account_setup_complete=False)
        db.session.add(u)
        db.session.commit()
        uid = u.id
    assert client.get(f'/support/v1/users/{uid}', headers=H(key)).get_json()['account_type'] == 'guest'
    with app.app_context():
        db.session.get(User, uid).account_setup_complete = True
        db.session.commit()
    u = client.get(f'/support/v1/users/{uid}', headers=H(key)).get_json()
    assert u['account_type'] == 'registered' and u['id'] == str(uid)


def test_billing_summary_items_and_totals(client):
    ids = seed()
    key, _ = make_key()
    b = client.get(f"/support/v1/users/{ids['ann']}/billing", headers=H(key)).get_json()
    assert {i['name'] for i in b['items']} == {'AI for HR', 'Prompt Analytics'}
    by = {i['name']: i for i in b['items']}
    assert by['AI for HR']['price'] == '29.00' and by['Prompt Analytics']['price'] == '0.00'
    assert all(i['type'] == 'course' and i['status'] == 'active' and i['period'] == 'one_time' and i['expires_at'] is None for i in b['items'])
    assert b['total_paid'] == '29.00' and b['last_payment_at'] is not None     # 29 + 29 duplicate - 29 refunded
    assert 'SECRET' not in json.dumps(b)


def test_billing_event_receipts_and_privacy(client):
    ids = seed()
    key, _ = make_key()
    with app.app_context():
        e1 = Enrollment.query.filter_by(user_id=ids['ann'], course_id=ids['c1']).first()
        db.session.add(UserActivity(user_id=ids['ann'], event_type='purchase_email', detail='sent', course_id=ids['c1'],
                                    created_at=e1.enrolled_at + timedelta(seconds=4)))
        db.session.commit()
        enr_id = e1.id
    ev = {e['id']: e for e in client.get(f"/support/v1/users/{ids['ann']}/billing/events", headers=H(key)).get_json()['items']}
    paid = ev[f'enr-{enr_id}']
    assert paid['receipt_status'] == 'sent' and paid['receipt_sent_at'] and paid['sent_to'] == 'a***@example.com'
    assert paid['item_name'] == 'AI for HR' and paid['item_type'] == 'course' and paid['payment_method_type'] == 'other'
    assert paid['document_number'] is None and paid['invoice_sent_at'] is None
    granted = next(e for e in ev.values() if e['type'] == 'plan_changed')
    assert granted['receipt_status'] == 'not_applicable' and granted['sent_to'] is None and granted['payment_method_type'] is None
    assert 'ann@example.com' not in json.dumps(list(ev.values()))
    with app.app_context():                                       # a failed send is reported as failed, without a sent time
        UserActivity.query.filter_by(event_type='purchase_email').update({'detail': 'failed'})
        db.session.commit()
    paid = {e['id']: e for e in client.get(f"/support/v1/users/{ids['ann']}/billing/events", headers=H(key)).get_json()['items']}[f'enr-{enr_id}']
    assert paid['receipt_status'] == 'failed' and paid['receipt_sent_at'] is None
    act = client.get(f"/support/v1/users/{ids['ann']}/activity", headers=H(key)).get_json()['items']
    assert not any('purchase' in e['summary'].lower() and e['type'] == 'other' for e in act)


def test_purchase_email_helper_records_whether_it_went_out(monkeypatch):
    import app as app_module
    ids = seed()
    with app.test_request_context('/'):
        user = db.session.get(User, ids['ann'])
        monkeypatch.setattr(app_module, 'send_email', lambda *a, **k: True)
        assert app_module._send_purchase_email(user, ids['c1'], 'Welcome', '<p>hi</p>') is True
        monkeypatch.setattr(app_module, 'send_email', lambda *a, **k: False)
        assert app_module._send_purchase_email(user, None, 'Welcome', '<p>hi</p>') is False
        rows = UserActivity.query.filter_by(user_id=ids['ann'], event_type='purchase_email').order_by(UserActivity.id).all()
        assert [(r.detail, r.course_id) for r in rows] == [('sent', ids['c1']), ('failed', None)]
        assert 'ann@example.com' not in ' '.join(r.detail for r in rows)


# ------------------------------------------------------------------ contact form + existing behaviour
def test_contact_form_creates_ticket_and_still_works(client, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, 'send_email', lambda *a, **k: True)
    r = client.post('/api/contact', json={'firstName': 'Zed', 'email': 'zed@example.com', 'subject': 'Course Support', 'message': 'Cannot open lesson 2'})
    assert r.status_code == 200
    with app.app_context():
        assert ContactMessage.query.count() == 1
        t = SupportTicket.query.one()
        assert t.subject == 'Course Support' and t.status == 'open' and t.channel == 'form' and t.user_id is None
        assert SupportMessage.query.filter_by(ticket_id=t.id).one().body_text == 'Cannot open lesson 2'


def test_contact_form_survives_a_ticket_failure(client, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, 'send_email', lambda *a, **k: True)
    monkeypatch.setattr(support_api, 'create_ticket_from_contact', lambda c: 1 / 0)
    r = client.post('/api/contact', json={'firstName': 'Zed', 'email': 'zed@example.com', 'subject': 'x', 'message': 'hi'})
    assert r.status_code == 200
    with app.app_context():
        assert ContactMessage.query.count() == 1
