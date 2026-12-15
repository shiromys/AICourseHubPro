"""
Application Nexus - Support API (v1) for AICourseHubPro.

Implements the "Application Nexus: Integration Spec for App Teams" (v4): a small, standard,
read-mostly API that the Nexus (one support console for all our apps) calls with a scoped key.

  * Base path:  /support/v1            (served from the same backend as /api)
  * Auth:       Authorization: Bearer <key>   +   X-Nexus-Agent: <support person's id>
  * Scopes:     support | billing:read | activity:read   (billing and activity are read-only)
  * Webhooks:   ticket.created, ticket.updated, message.created, user.deleted (HMAC signed, retried)
  * Admin UI:   /api/admin/nexus/*  (used by the "Nexus Integration" tab of the admin dashboard)

Privacy rules from section 7 of the spec are enforced in the serializers below: no passwords,
tokens, card/bank data, payment-provider ids, IP addresses, page-view tracking or content users
created are ever returned.

This module is wired in from app.py with register_support_api(app, ...). Everything it needs from
app.py (email sending, helpers) is passed in, so there is no circular import.
"""
import base64
import hashlib
import hmac
import html as html_lib
import ipaddress
import json
import os
import re
import secrets
import threading
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from functools import wraps
from urllib.parse import quote, urlparse

import requests
from flask import Blueprint, current_app, g, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from database import db
from models import (
    AuditLog, Course, Enrollment, FlaggedPayment, LessonAttempt, NewsletterSubscriber, NexusApiKey,
    NexusApiLog, NexusConfig, NexusIdempotency, NexusWebhookDelivery, SupportMessage, SupportTicket,
    User, UserActivity,
)

APP_NAME = 'AICourseHubPro'
SPEC_VERSION = '1'
USER_LABEL = 'student'
TICKET_CATEGORIES = ['General Inquiry', 'Course Support', 'Billing Question', 'Partnership']

SCOPES = ('support', 'billing:read', 'activity:read')
CAPABILITIES = {'billing': True, 'activity': True, 'sections': True, 'actions': False}

TICKET_STATUSES = ('open', 'pending', 'resolved', 'closed')
TICKET_PRIORITIES = ('low', 'normal', 'high', 'urgent')
WEBHOOK_EVENTS = ('ticket.created', 'ticket.updated', 'message.created', 'user.deleted')

RATE_LIMIT_PER_MINUTE = 240          # spec asks for at least 60 / minute (counted per worker process)
DEFAULT_PAGE, MAX_PAGE = 50, 100
MAX_BODY_CHARS = 20000
MAX_HISTORY_DAYS = 365               # spec: return at most the last 12 months
# Seconds to wait before retry 1, 2, 3 ... (the first attempt is immediate). Spans ~44 hours (spec: at least 24).
WEBHOOK_RETRY_DELAYS = [60, 300, 1800, 7200, 21600, 43200, 86400]

AGENT_RE = re.compile(r'^[A-Za-z0-9_.@:+\-]{1,100}$')
EMAIL_RE = re.compile(r'^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$')

bp = Blueprint('support_api', __name__, url_prefix='/support/v1')
admin_bp = Blueprint('nexus_admin', __name__, url_prefix='/api/admin/nexus')

_deps = {}


# ==========================================================================
# Small helpers
# ==========================================================================

def _now():
    return datetime.utcnow()


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ') if dt else None


def err(status, code, message, **headers):
    resp = jsonify({'error': {'code': code, 'message': message}})
    resp.status_code = status
    for k, v in headers.items():
        resp.headers[k.replace('_', '-')] = str(v)
    return resp


def _like(term):
    t = (term or '').strip().lower()[:100].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{t}%'


def _short(value, n=200):
    s = '' if value is None else str(value)
    s = re.sub(r'\s+', ' ', s).strip()
    return s if len(s) <= n else s[:n - 1] + '…'


def _money(cents):
    return f'{(cents or 0) / 100:.2f}'


def _parse_dt(raw):
    """ISO 8601 date or datetime -> naive UTC datetime. Raises ValueError."""
    txt = str(raw).strip()
    if not txt:
        raise ValueError('empty')
    if len(txt) == 10:
        return datetime.strptime(txt, '%Y-%m-%d')
    dt = datetime.fromisoformat(txt.replace('Z', '+00:00'))
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _encode_cursor(obj):
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(',', ':')).encode()).decode().rstrip('=')


def _decode_cursor(raw):
    try:
        pad = '=' * (-len(raw) % 4)
        return json.loads(base64.urlsafe_b64decode((raw + pad).encode()).decode())
    except Exception:
        return None


def _page_args():
    """(limit, cursor_obj_or_None) or raises ValueError with a message."""
    raw = request.args.get('limit')
    limit = DEFAULT_PAGE
    if raw not in (None, ''):
        try:
            limit = int(raw)
        except ValueError:
            raise ValueError('limit must be a number')
        if limit < 1 or limit > MAX_PAGE:
            raise ValueError(f'limit must be between 1 and {MAX_PAGE}')
    cur = None
    if request.args.get('cursor'):
        cur = _decode_cursor(request.args['cursor'])
        if cur is None:
            raise ValueError('cursor is not valid')
    return limit, cur


def _paginate_list(items, limit, cursor):
    """Offset paging over an already sorted in-memory list (used for per-user lists, which are small)."""
    offset = int(cursor.get('o', 0)) if isinstance(cursor, dict) else 0
    offset = max(offset, 0)
    page = items[offset:offset + limit]
    nxt = _encode_cursor({'o': offset + limit}) if offset + limit < len(items) else None
    return page, nxt


def _list_response(items, next_cursor):
    body = {'items': items}
    if next_cursor:
        body['next_cursor'] = next_cursor
    return jsonify(body), 200


# ==========================================================================
# Configuration, URLs
# ==========================================================================

def _config(create=True):
    cfg = NexusConfig.query.order_by(NexusConfig.id).first()
    if not cfg and create:
        cfg = NexusConfig(history_days=MAX_HISTORY_DAYS, updated_at=_now())
        db.session.add(cfg)
        db.session.commit()
    return cfg


def _history_days():
    cfg = _config(create=False)
    days = cfg.history_days if cfg and cfg.history_days else MAX_HISTORY_DAYS
    return max(1, min(int(days), MAX_HISTORY_DAYS))


def _history_window():
    """(earliest_allowed_datetime). Support can never look further back than this."""
    return _now() - timedelta(days=_history_days())


def _frontend_base():
    return (_deps.get('domain') or os.getenv('FRONTEND_URL', '')).rstrip('/')


def _user_admin_url(user):
    return f"{_frontend_base()}/admin?tab=users&q={quote(user.email or '', safe='')}"


def _support_api_base_url():
    override = os.getenv('SUPPORT_API_BASE_URL', '').strip()
    if override:
        return override.rstrip('/')
    host = (request.headers.get('X-Forwarded-Host') or request.host).split(',')[0].strip()
    proto = (request.headers.get('X-Forwarded-Proto') or request.scheme).split(',')[0].strip()
    if not host.startswith(('localhost', '127.0.0.1')):
        proto = 'https'
    return f'{proto}://{host}/support/v1'


def _parse_allowlist(text):
    """Returns (list_of_network_strings, error_or_None)."""
    out = []
    for part in re.split(r'[\s,;]+', text or ''):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(str(ipaddress.ip_network(part, strict=False)))
        except ValueError:
            return [], f'"{part}" is not a valid IP address or range'
    return out, None


def _ip_allowed(ip, allowlist_text):
    nets, _ = _parse_allowlist(allowlist_text)
    if not nets:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(n) for n in nets)


def _valid_webhook_url(url):
    """Webhook targets must be public https URLs (no credentials, no local/private addresses)."""
    try:
        p = urlparse(url)
    except ValueError:
        return 'That is not a valid URL'
    if p.scheme != 'https':
        return 'The webhook URL must start with https://'
    if not p.hostname or p.username or p.password:
        return 'The webhook URL must be a plain address without a username or password'
    host = p.hostname.lower()
    if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal')):
        return 'The webhook URL must be a public address'
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return 'The webhook URL must be a public address'
    except ValueError:
        pass
    return None


# ==========================================================================
# API keys + authentication
# ==========================================================================

def _hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def _scopes_list(key):
    return [s for s in (key.scopes or '').split(',') if s]


def _key_status(k):
    now = _now()
    if k.revoked_at:
        return 'revoked'
    if k.expires_at and k.expires_at <= now:
        return 'expired'
    if k.expires_at:
        return 'expiring'
    return 'active'


def _new_key(label, scopes, created_by, expires_at=None):
    plain = 'nxk_' + secrets.token_urlsafe(32)
    row = NexusApiKey(label=label[:100], key_prefix=plain[:12], key_hash=_hash_key(plain),
                      scopes=','.join(s for s in SCOPES if s in scopes), created_at=_now(),
                      created_by=created_by, expires_at=expires_at)
    db.session.add(row)
    db.session.commit()
    return row, plain


_bad_attempts = {}          # {ip: [timestamps of recent wrong-key attempts]} (per worker process)
BAD_KEY_MAX, BAD_KEY_WINDOW = 30, 60


def _too_many_bad_keys(ip):
    now = _now().timestamp()
    hits = [t for t in _bad_attempts.get(ip, []) if now - t < BAD_KEY_WINDOW]
    _bad_attempts[ip] = hits
    return len(hits) >= BAD_KEY_MAX


def _note_bad_key(ip):
    _bad_attempts.setdefault(ip, []).append(_now().timestamp())


def _authenticate():
    """Returns (key_row, None) or (None, error_response). Only WRONG keys count towards the guessing limit."""
    ip = _deps['client_ip']()
    if _too_many_bad_keys(ip):
        return None, err(429, 'rate_limited', 'Too many failed attempts. Try again later.', Retry_After=BAD_KEY_WINDOW)
    header = request.headers.get('Authorization', '')
    if not header.lower().startswith('bearer ') or len(header) < 20:
        _note_bad_key(ip)
        return None, err(401, 'invalid_key', 'Send the key as: Authorization: Bearer <key>')
    key = NexusApiKey.query.filter_by(key_hash=_hash_key(header[7:].strip())).first()
    if not key or _key_status(key) in ('revoked', 'expired'):
        _note_bad_key(ip)
        return None, err(401, 'invalid_key', 'The key is not valid, or has been revoked or has expired.')
    cfg = _config(create=False)
    if cfg and cfg.ip_allowlist and not _ip_allowed(ip, cfg.ip_allowlist):
        return None, err(403, 'ip_not_allowed', 'This key cannot be used from this address.')
    # Not on every request: a write per call would be wasteful.
    if not key.last_used_at or (_now() - key.last_used_at).total_seconds() > 60 or key.last_used_ip != ip:
        key.last_used_at, key.last_used_ip = _now(), ip
        db.session.commit()
    return key, None


def nexus_auth(scope=None, agent_required=True):
    """Checks the key, its scope, the X-Nexus-Agent header and the rate limit."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            key, e = _authenticate()
            if e:
                return e
            g.nexus_key = key
            agent = (request.headers.get('X-Nexus-Agent') or '').strip()
            g.nexus_agent = agent or None
            if scope and scope not in _scopes_list(key):
                return err(403, 'forbidden', f'This key does not have the "{scope}" scope.')
            if agent and not AGENT_RE.match(agent):
                return err(400, 'invalid_agent', 'X-Nexus-Agent must be 1-100 characters: letters, digits and _ . @ : + -')
            if agent_required and not agent:
                return err(400, 'agent_required', 'Send the support person\'s ID in the X-Nexus-Agent header.')
            if _deps['throttled']('nexus', str(key.id), RATE_LIMIT_PER_MINUTE, 60):
                return err(429, 'rate_limited', 'Too many requests.', Retry_After=15)
            return fn(*args, **kwargs)
        return wrapper
    return deco


@bp.after_request
def _log_call(resp):
    """Audit log: every call made with a Nexus key, with the acting support person."""
    key = g.get('nexus_key')
    if key is not None:
        try:
            db.session.add(NexusApiLog(key_id=key.id, agent=g.get('nexus_agent'), method=request.method[:8],
                                       path=request.path[:255], status=resp.status_code,
                                       ip=_deps['client_ip'](), created_at=_now()))
            db.session.commit()
        except Exception:
            db.session.rollback()
    resp.headers['Cache-Control'] = 'no-store'
    return resp


# ---- idempotency (POST / PATCH) ---------------------------------------------------------------

def _idem_claim():
    """Returns (idem_row_or_None, early_response_or_None)."""
    k = (request.headers.get('Idempotency-Key') or '').strip()[:120]
    if not k:
        return None, None
    row = NexusIdempotency(key_id=g.nexus_key.id, idem_key=k, method=request.method, path=request.path[:255],
                           status=0, created_at=_now())
    db.session.add(row)
    try:
        db.session.commit()
        return row, None
    except IntegrityError:
        db.session.rollback()
        old = NexusIdempotency.query.filter_by(key_id=g.nexus_key.id, idem_key=k, method=request.method,
                                               path=request.path[:255]).first()
        if old and old.status:
            resp = jsonify(json.loads(old.body or '{}'))
            resp.status_code = old.status
            resp.headers['Idempotent-Replayed'] = 'true'
            return None, resp
        return None, err(409, 'request_in_progress', 'A request with this Idempotency-Key is still being processed.')


def _idem_done(row, resp):
    if row is not None:
        row.status, row.body = resp.status_code, resp.get_data(as_text=True)
        db.session.commit()


def _idem_release(row):
    """The work failed before anything was committed: let the caller retry with the same key."""
    if row is not None:
        try:
            db.session.rollback()
            db.session.delete(db.session.get(NexusIdempotency, row.id))
            db.session.commit()
        except Exception:
            db.session.rollback()


# ==========================================================================
# Serializers (the standard data shapes of spec section 4)
# ==========================================================================

def _user_extras(user_ids):
    """Batch lookups: {uid: last_active_datetime}, {uid: email_verified_bool}."""
    last_active, verified = {}, set()
    if not user_ids:
        return last_active, verified
    for uid, ts in db.session.query(UserActivity.user_id, func.max(UserActivity.created_at)) \
            .filter(UserActivity.user_id.in_(user_ids)).group_by(UserActivity.user_id).all():
        last_active[uid] = ts
    # We never ask users to confirm their address at sign-up. It counts as confirmed only once the person has
    # proven they control it: by using the emailed account-setup link or a password-reset link.
    for (uid,) in db.session.query(UserActivity.user_id).filter(
            UserActivity.user_id.in_(user_ids), UserActivity.event_type.in_(('account_setup', 'password_reset'))
    ).distinct().all():
        verified.add(uid)
    return last_active, verified


def _plans(user_ids):
    """{uid: plan name} derived from what the person bought."""
    plans = {uid: 'No purchase yet' for uid in user_ids}
    if not user_ids:
        return plans
    by_user = {}
    for e in Enrollment.query.filter(Enrollment.user_id.in_(user_ids)).all():
        by_user.setdefault(e.user_id, []).append(e)
    for uid, rows in by_user.items():
        paid = [e for e in rows if e.payment_source in ('stripe', 'stripe_bundle') or e.stripe_session_id]
        if any(e.payment_source == 'stripe_bundle' for e in rows):
            plans[uid] = 'Pro Bundle'
        elif paid:
            plans[uid] = f'Pay per course ({len(paid)} owned)'
        else:
            plans[uid] = f'Granted or free access ({len(rows)})'
    return plans


def _account_status(u):
    if u.is_deleted:
        return 'cancelled'
    if u.ban_expiry and u.ban_expiry > _now():
        return 'suspended'
    return 'active'


def _users_to_dicts(users):
    users = list(users)
    guests = [_guest_dict(u) for u in users if isinstance(u, _Guest)]
    users = [u for u in users if not isinstance(u, _Guest)]
    ids = [u.id for u in users]
    last_active, verified = _user_extras(ids)
    plans = _plans(ids)
    earlier = _unlinked_ticket_ids([u.email for u in users])
    out = []
    for u in users:
        la = max([t for t in (u.last_login, last_active.get(u.id)) if t], default=None)
        old = earlier.get((u.email or '').strip().lower())
        out.append({
            'id': str(u.id), 'name': u.name or '', 'email': u.email or '', 'plan': plans.get(u.id, 'No purchase yet'),
            'account_status': _account_status(u), 'created_at': _iso(u.created_at), 'last_active_at': _iso(la),
            'admin_url': _user_admin_url(u), 'email_verified': u.id in verified,
            # Accounts made at guest checkout stay "guest" until the person sets a password (same id throughout).
            'account_type': 'guest' if (u.signup_source == 'guest_checkout' and not u.account_setup_complete) else 'registered',
            # If this person wrote to support before they had an account, say which guest id those tickets had.
            'previous_ids': [f'g-{old}'] if old else [],
        })
    return out + guests


def _tickets_to_dicts(tickets):
    previews = {}
    ids = [t.id for t in tickets]
    loose = {(t.user_email or '').strip().lower() for t in tickets if not t.user_id}
    owners = {e: i for e, i in db.session.query(func.lower(User.email), User.id).filter(func.lower(User.email).in_(list(loose))).all()} if loose else {}
    guest_ids = _unlinked_ticket_ids(loose)

    def owner_id(t):
        if t.user_id:
            return str(t.user_id)
        e = (t.user_email or '').strip().lower()
        if e in owners:                       # they have registered since: the ticket belongs to the account
            return str(owners[e])
        return f'g-{guest_ids[e]}' if e in guest_ids else f'g-{t.id}'
    if ids:
        for m in SupportMessage.query.filter(SupportMessage.ticket_id.in_(ids)) \
                .order_by(SupportMessage.id.desc()).all():
            previews.setdefault(m.ticket_id, (m.body_text or '')[:200])
    return [{
        'id': str(t.id), 'subject': t.subject, 'status': t.status, 'priority': t.priority, 'channel': t.channel,
        'user_id': owner_id(t), 'user_email': t.user_email, 'assignee': t.assignee,
        'created_at': _iso(t.created_at), 'updated_at': _iso(t.updated_at),
        'last_message_preview': previews.get(t.id, ''),
    } for t in tickets]


def _message_dict(m):
    return {'id': str(m.id), 'ticket_id': str(m.ticket_id), 'type': m.type, 'author': m.author,
            'body_text': m.body_text, 'body_html': m.body_html, 'attachments': [], 'created_at': _iso(m.created_at)}


class _Guest:
    """Someone who has written to support but has no account (spec v4.2). They own no courses, payments or
    activity, so id -1 (which no real user has) makes every lookup by user id come back empty."""
    id = -1
    is_deleted = False
    login_count = 0
    last_login = None
    ban_expiry = None
    signup_source = 'contact_form'
    account_setup_complete = False
    is_guest = True

    def __init__(self, gid, email, name, created_at, last_active):
        self.gid, self.email, self.name = gid, email, name
        self.created_at, self.last_active = created_at, last_active


def _unlinked_ticket_ids(emails):
    """{lowercase email: smallest id of the tickets that address sent without an account}. That id is the guest's id."""
    emails = [e for e in {(x or '').strip().lower() for x in emails} if e]
    if not emails:
        return {}
    rows = db.session.query(func.lower(SupportTicket.user_email), func.min(SupportTicket.id)) \
        .filter(SupportTicket.user_id.is_(None), func.lower(SupportTicket.user_email).in_(emails)) \
        .group_by(func.lower(SupportTicket.user_email)).all()
    return {e: i for e, i in rows}


def _guest_for_email(email):
    """The guest behind this address, or None if the address has (or ever had) an account or never wrote in."""
    email = (email or '').strip().lower()
    if not email or User.query.filter(func.lower(User.email) == email).first():
        return None
    rows = SupportTicket.query.filter(func.lower(SupportTicket.user_email) == email).order_by(SupportTicket.id).all()
    if not rows:
        return None
    first = rows[0]
    who = db.session.query(SupportMessage.author).filter(SupportMessage.ticket_id == first.id, SupportMessage.type == 'user') \
        .order_by(SupportMessage.id).first()
    return _Guest(f'g-{first.id}', first.user_email, (who[0] if who else '') or email.split('@')[0],
                  first.created_at, max(r.updated_at for r in rows))


def _guests_matching(email, term, room):
    """Guests whose address matches, for GET /users. Skips anyone who has (or had) an account."""
    if room <= 0:
        return []
    q = db.session.query(func.lower(SupportTicket.user_email)).filter(SupportTicket.user_id.is_(None))
    if email:
        q = q.filter(func.lower(SupportTicket.user_email) == email)
    if term:
        q = q.filter(func.lower(SupportTicket.user_email).like(_like(term), escape='\\'))
    emails = [e for (e,) in q.distinct().limit(room * 3).all() if e]
    known = {e for (e,) in db.session.query(func.lower(User.email)).filter(func.lower(User.email).in_(emails)).all()} if emails else set()
    out = []
    for e in emails:
        if e in known:
            continue
        g_ = _guest_for_email(e)
        if g_:
            out.append(_guest_dict(g_))
            if len(out) >= room:
                break
    return out


def _guest_dict(g_):
    return {'id': g_.gid, 'name': g_.name or '', 'email': g_.email or '', 'plan': 'No purchase yet',
            'account_status': 'active', 'created_at': _iso(g_.created_at), 'last_active_at': _iso(g_.last_active),
            'admin_url': f'{_frontend_base()}/admin', 'email_verified': False, 'account_type': 'guest', 'previous_ids': []}


def _pid(person):
    """The id the Nexus sees for a person."""
    return person.gid if isinstance(person, _Guest) else str(person.id)


def _load_user_or_404(raw_id):
    """Turns the {id} of a path into a User or a _Guest. Accepts a number (an account), g-<number> (a guest; if that
    person has registered since, the account is returned), or an email address. Deleted accounts are treated as gone:
    the Nexus is told through user.deleted and must hold nothing about them."""
    raw = str(raw_id or '').strip()
    nope = err(404, 'not_found', 'User not found.')
    user = guest = None
    if raw.isdigit() and len(raw) < 10:
        user = db.session.get(User, int(raw))
    elif raw.lower().startswith('g-') and raw[2:].isdigit() and len(raw) < 14:
        t = db.session.get(SupportTicket, int(raw[2:]))
        if t is None or t.user_id:
            return None, nope
        user = User.query.filter(func.lower(User.email) == (t.user_email or '').lower()).first()
        if not user:
            guest = _guest_for_email(t.user_email)
    elif '@' in raw and len(raw) < 255:
        user = User.query.filter(func.lower(User.email) == raw.lower()).first()
        if not user:
            guest = _guest_for_email(raw)
    if user:
        return (None, nope) if user.is_deleted else (user, None)
    return (guest, None) if guest else (None, nope)


# ==========================================================================
# Meta: health, manifest, status
# ==========================================================================

@bp.route('/health', methods=['GET'])
@nexus_auth(agent_required=False)
def health():
    try:
        db.session.execute(db.text('SELECT 1'))
    except Exception:
        db.session.rollback()
        return jsonify({'status': 'error', 'capabilities': CAPABILITIES}), 503
    return jsonify({'status': 'ok', 'capabilities': CAPABILITIES}), 200


SECTION_DEFS = [
    {'id': 'account', 'title': 'Account summary', 'layout': 'summary'},
    {'id': 'courses', 'title': 'Courses and access', 'layout': 'table'},
    {'id': 'results', 'title': 'Quiz and simulation results', 'layout': 'table'},
    {'id': 'certificates', 'title': 'Certificates', 'layout': 'table'},
]


@bp.route('/manifest', methods=['GET'])
@nexus_auth(agent_required=False)
def manifest():
    return jsonify({
        'app_name': APP_NAME, 'user_label': USER_LABEL, 'spec_version': SPEC_VERSION,
        'capabilities': CAPABILITIES, 'sections': SECTION_DEFS, 'ticket_categories': TICKET_CATEGORIES,
        'admin_url': f'{_frontend_base()}/admin', 'status_page_url': None,
    }), 200


@bp.route('/status', methods=['GET'])
@nexus_auth(agent_required=False)
def status():
    state, message = 'operational', ''
    try:
        db.session.execute(db.text('SELECT 1'))
        on, until = _deps['maintenance_state']()
        if on:
            state = 'degraded'
            message = 'Planned maintenance is in progress.' + (f' Expected back by {_iso(until)}.' if until else '')
    except Exception:
        db.session.rollback()
        state, message = 'outage', 'The database is not responding.'
    return jsonify({'state': state, 'message': message, 'updated_at': _iso(_now())}), 200


# ==========================================================================
# Tickets
# ==========================================================================

@bp.route('/tickets', methods=['GET'])
@nexus_auth('support')
def list_tickets():
    try:
        limit, cur = _page_args()
    except ValueError as e:
        return err(400, 'bad_request', str(e))
    q = SupportTicket.query
    statuses = [s.strip() for s in (request.args.get('status') or '').split(',') if s.strip()]
    if statuses:
        if any(s not in TICKET_STATUSES for s in statuses):
            return err(400, 'bad_request', f'status must be one of: {", ".join(TICKET_STATUSES)}')
        q = q.filter(SupportTicket.status.in_(statuses))
    assignee = (request.args.get('assignee') or '').strip()
    if assignee:
        q = q.filter(SupportTicket.assignee.is_(None)) if assignee == 'none' else q.filter(SupportTicket.assignee == assignee)
    if request.args.get('updated_since'):
        try:
            q = q.filter(SupportTicket.updated_at >= _parse_dt(request.args['updated_since']))
        except ValueError:
            return err(400, 'bad_request', 'updated_since must be an ISO 8601 date or time')
    term = (request.args.get('q') or '').strip()
    if term:
        pat = _like(term)
        msg_hit = db.session.query(SupportMessage.ticket_id).filter(func.lower(SupportMessage.body_text).like(pat, escape='\\'))
        conds = [func.lower(SupportTicket.subject).like(pat, escape='\\'),
                 func.lower(SupportTicket.user_email).like(pat, escape='\\'), SupportTicket.id.in_(msg_hit)]
        if term.isdigit() and len(term) < 10:
            conds.append(SupportTicket.id == int(term))
        q = q.filter(or_(*conds))
    if cur:
        try:
            ts, tid = datetime.fromisoformat(cur['u']), int(cur['i'])
        except (KeyError, ValueError, TypeError):
            return err(400, 'bad_request', 'cursor is not valid')
        q = q.filter(or_(SupportTicket.updated_at < ts, (SupportTicket.updated_at == ts) & (SupportTicket.id < tid)))
    rows = q.order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc()).limit(limit + 1).all()
    more = len(rows) > limit
    rows = rows[:limit]
    nxt = _encode_cursor({'u': rows[-1].updated_at.isoformat(), 'i': rows[-1].id}) if more and rows else None
    return _list_response(_tickets_to_dicts(rows), nxt)


@bp.route('/tickets/<int:ticket_id>', methods=['GET'])
@nexus_auth('support')
def get_ticket(ticket_id):
    t = db.session.get(SupportTicket, ticket_id)
    if not t:
        return err(404, 'not_found', 'Ticket not found.')
    body = _tickets_to_dicts([t])[0]
    msgs = SupportMessage.query.filter_by(ticket_id=t.id).order_by(SupportMessage.created_at, SupportMessage.id).all()
    body['messages'] = [_message_dict(m) for m in msgs]
    return jsonify(body), 200


def _reply_email_html(text, ticket_id):
    body = html_lib.escape(text).replace('\r\n', '\n').replace('\n', '<br>')
    return (f'<div style="font-family:Arial,sans-serif;font-size:15px;line-height:1.6;color:#222;max-width:600px">{body}'
            f'<hr style="border:none;border-top:1px solid #e5e7eb;margin:28px 0 12px">'
            f'<p style="font-size:12px;color:#777;margin:0">AICourseHubPro Support &middot; Ticket #{ticket_id}. '
            f'Reply to this email to continue the conversation.</p></div>')


@bp.route('/tickets/<int:ticket_id>/messages', methods=['POST'])
@nexus_auth('support')
def post_message(ticket_id):
    t = db.session.get(SupportTicket, ticket_id)
    if not t:
        return err(404, 'not_found', 'Ticket not found.')
    data = _json_body()
    if data is None:
        return err(400, 'bad_request', 'Send a JSON body.')
    mtype = data.get('type')
    text = data.get('body_text')
    if mtype not in ('reply', 'note'):
        return err(400, 'bad_request', 'type must be "reply" or "note".')
    if not isinstance(text, str) or not text.strip():
        return err(400, 'bad_request', 'body_text is required.')
    if len(text) > MAX_BODY_CHARS:
        return err(400, 'bad_request', f'body_text is too long (maximum {MAX_BODY_CHARS} characters).')
    if mtype == 'reply' and not EMAIL_RE.match((t.user_email or '').strip()):
        return err(422, 'no_valid_recipient', 'This ticket has no valid email address to reply to.')

    idem, early = _idem_claim()
    if early is not None:
        return early
    try:
        msg = SupportMessage(ticket_id=t.id, type=mtype, author=g.nexus_agent, body_text=text.strip(), body_html=None,
                             created_at=_now())
        db.session.add(msg)
        db.session.flush()   # gives msg.id; nothing is committed until the email has actually gone out
        if mtype == 'reply':
            subject = t.subject if t.subject.lower().startswith('re:') else f'Re: {t.subject}'
            root = f'<ticket-{t.id}@aicoursehubpro.com>'
            sent = _deps['send_email'](
                t.user_email.strip(), f'{subject} [Ticket #{t.id}]', _reply_email_html(msg.body_text, t.id),
                'AICourseHubPro Support', os.getenv('SUPPORT_SENDER_EMAIL', 'info@aicoursehubpro.com'),
                headers={'In-Reply-To': root, 'References': root, 'X-Entity-Ref-ID': f'ticket-{t.id}-msg-{msg.id}'},
                reply_to=os.getenv('SUPPORT_REPLY_TO', 'support@shirotechnologies.com'))
            if not sent:
                _idem_release(idem)
                return err(502, 'email_failed', 'The email could not be sent. Nothing was recorded; you can retry.')
        t.updated_at = _now()
        if t.source_contact_id:   # keep the admin dashboard's Support Inbox badge in step
            contact = db.session.get(_deps['ContactMessage'], t.source_contact_id)
            if contact is not None:
                contact.is_read = True
        if mtype == 'reply' and t.user_id:
            db.session.add(UserActivity(user_id=t.user_id, event_type='ticket', created_at=_now(),
                                        detail=f'Support replied to ticket #{t.id}'))
        db.session.commit()
    except Exception as e:
        current_app.logger.exception('support_api post_message failed')
        _idem_release(idem)
        return err(500, 'server_error', 'Something went wrong. Nothing was recorded; you can retry.')
    resp = jsonify(_message_dict(msg))
    resp.status_code = 201
    _idem_done(idem, resp)
    fire_event('message.created', msg.id)
    return resp


@bp.route('/tickets/<int:ticket_id>', methods=['PATCH'])
@nexus_auth('support')
def patch_ticket(ticket_id):
    t = db.session.get(SupportTicket, ticket_id)
    if not t:
        return err(404, 'not_found', 'Ticket not found.')
    data = _json_body()
    if not data or not any(k in data for k in ('status', 'priority', 'assignee')):
        return err(400, 'bad_request', 'Send at least one of: status, priority, assignee.')
    if 'status' in data and data['status'] not in TICKET_STATUSES:
        return err(400, 'bad_request', f'status must be one of: {", ".join(TICKET_STATUSES)}')
    if 'priority' in data and data['priority'] not in TICKET_PRIORITIES:
        return err(400, 'bad_request', f'priority must be one of: {", ".join(TICKET_PRIORITIES)}')
    if 'assignee' in data:
        a = data['assignee']
        if a is not None and (not isinstance(a, str) or not AGENT_RE.match(a)):
            return err(400, 'bad_request', 'assignee must be a support person\'s ID, or null to unassign.')
    idem, early = _idem_claim()
    if early is not None:
        return early
    try:
        changed = False
        for field in ('status', 'priority', 'assignee'):
            if field in data and getattr(t, field) != data[field]:
                setattr(t, field, data[field])
                changed = True
        if changed:
            t.updated_at = _now()
            if t.status in ('resolved', 'closed') and t.source_contact_id:
                contact = db.session.get(_deps['ContactMessage'], t.source_contact_id)
                if contact is not None:
                    contact.is_read = True
        db.session.commit()
    except Exception:
        current_app.logger.exception('support_api patch_ticket failed')
        _idem_release(idem)
        return err(500, 'server_error', 'Something went wrong. Nothing was changed; you can retry.')
    resp = jsonify(_tickets_to_dicts([t])[0])
    resp.status_code = 200
    _idem_done(idem, resp)
    if changed:
        fire_event('ticket.updated', t.id)
    return resp


# ==========================================================================
# Users
# ==========================================================================

@bp.route('/users', methods=['GET'])
@nexus_auth('support')
def list_users():
    try:
        limit, cur = _page_args()
    except ValueError as e:
        return err(400, 'bad_request', str(e))
    q = User.query.filter((User.is_deleted == False) | (User.is_deleted.is_(None)))  # noqa: E712
    email = (request.args.get('email') or '').strip().lower()
    term = (request.args.get('q') or '').strip()
    if email:
        q = q.filter(func.lower(User.email) == email)
    if term:
        pat = _like(term)
        q = q.filter(or_(func.lower(User.email).like(pat, escape='\\'), func.lower(User.name).like(pat, escape='\\')))
    if cur:
        try:
            q = q.filter(User.id < int(cur['i']))
        except (KeyError, ValueError, TypeError):
            return err(400, 'bad_request', 'cursor is not valid')
    rows = q.order_by(User.id.desc()).limit(limit + 1).all()
    more = len(rows) > limit
    rows = rows[:limit]
    items = _users_to_dicts(rows)
    if not cur and (email or term):           # people who only wrote to support (guests) are users too
        items += _guests_matching(email, term, limit - len(items))
    return _list_response(items, _encode_cursor({'i': rows[-1].id}) if more and rows else None)


@bp.route('/users/<user_id>', methods=['GET'])
@nexus_auth('support')
def get_user(user_id):
    u, e = _load_user_or_404(user_id)
    if e:
        return e
    return jsonify(_users_to_dicts([u])[0]), 200


@bp.route('/users/<user_id>/tickets', methods=['GET'])
@nexus_auth('support')
def user_tickets(user_id):
    u, e = _load_user_or_404(user_id)
    if e:
        return e
    try:
        limit, cur = _page_args()
    except ValueError as ex:
        return err(400, 'bad_request', str(ex))
    rows = SupportTicket.query.filter(or_(SupportTicket.user_id == u.id,
                                          func.lower(SupportTicket.user_email) == (u.email or '').lower())) \
        .order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc()).all()
    page, nxt = _paginate_list(rows, limit, cur)
    return _list_response(_tickets_to_dicts(page), nxt)


# ==========================================================================
# Activity timeline (the digital footprint)
# ==========================================================================

# Which tracked events support may see, and how they are described. Page views, lesson-by-lesson progress and
# similar high-volume tracking are left out on purpose ("every click is not an event" - spec section 4).
# Events whose stored text can contain staff names or notes get a fixed sentence instead.
ACTIVITY_MAP = {
    'signup': ('signup', None), 'login': ('sign_in', None), 'login_failed': ('sign_in_failed', None),
    'payment': ('payment', None), 'duplicate_payment_flagged': ('payment', None),
    'duplicate_payment_resolved': ('payment', 'A duplicate payment was reviewed and a decision recorded'),
    'course_granted': ('plan_change', 'Course access was granted by our team'),
    'ban_change': ('other', 'Account suspension status was changed by our team'),
    'certificate_issued': ('action', None), 'quiz_attempt': ('action', None), 'simulation_graded': ('action', None),
    'profile_update': ('action', None), 'password_reset': ('action', None), 'account_setup': ('action', None),
    'newsletter': ('action', None), 'course_upgrade_email': ('other', None), 'ticket': ('ticket', None),
}


def _activity_events(user, since, until, types):
    titles = {}

    def course_title(cid):
        if cid is None:
            return None
        if cid not in titles:
            c = db.session.get(Course, cid)
            titles[cid] = c.title if c else None
        return titles[cid]

    lo = max(since or datetime.min, _history_window())
    hi = until or (_now() + timedelta(days=1))
    rows = UserActivity.query.filter(UserActivity.user_id == user.id, UserActivity.event_type.in_(list(ACTIVITY_MAP)),
                                     UserActivity.created_at >= lo, UserActivity.created_at <= hi) \
        .order_by(UserActivity.created_at.desc(), UserActivity.id.desc()).limit(2000).all()
    events = []
    for r in rows:
        etype, fixed = ACTIVITY_MAP[r.event_type]
        if types and etype not in types:
            continue
        summary = fixed or re.sub(r'\s*\(by [^)]*\)\s*$', '', r.detail or '') or r.event_type.replace('_', ' ').capitalize()
        outcome = 'failed' if r.event_type == 'login_failed' else ('success' if etype in ('sign_in', 'signup', 'payment') else None)
        if r.event_type == 'quiz_attempt' and 'not passed' in (r.detail or ''):
            outcome = 'failed'
        elif r.event_type in ('quiz_attempt', 'simulation_graded') and 'passed' in (r.detail or ''):
            outcome = 'success'
        events.append({
            'id': f'a{r.id}', 'type': etype, 'occurred_at': _iso(r.created_at), '_t': r.created_at,
            'summary': _short(summary), 'area': course_title(r.course_id), 'outcome': outcome,
            'device': _deps['summarize_user_agent'](r.user_agent) if r.event_type in ('login', 'login_failed', 'signup') else None,
            'country': None,   # we do not record location, and never return an IP address
        })
    if not types or 'ticket' in types:
        for t in SupportTicket.query.filter(or_(SupportTicket.user_id == user.id,
                                                func.lower(SupportTicket.user_email) == (user.email or '').lower()),
                                            SupportTicket.created_at >= lo, SupportTicket.created_at <= hi).all():
            events.append({'id': f't{t.id}', 'type': 'ticket', 'occurred_at': _iso(t.created_at), '_t': t.created_at,
                           'summary': _short(f'Opened support ticket #{t.id}: {t.subject}'), 'area': 'Support',
                           'outcome': None, 'device': None, 'country': None})
    events.sort(key=lambda ev: (ev['_t'], ev['id']), reverse=True)
    for ev in events:
        ev.pop('_t')
    return events


def _window_args():
    """(since, until, types) from the query string; raises ValueError."""
    since = until = None
    if request.args.get('since'):
        since = _parse_dt(request.args['since'])
    if request.args.get('until'):
        until = _parse_dt(request.args['until'])
    types = {t.strip() for t in (request.args.get('type') or '').split(',') if t.strip()}
    return since, until, types


@bp.route('/users/<user_id>/activity', methods=['GET'])
@nexus_auth('activity:read')
def user_activity(user_id):
    u, e = _load_user_or_404(user_id)
    if e:
        return e
    try:
        limit, cur = _page_args()
        since, until, types = _window_args()
    except ValueError as ex:
        return err(400, 'bad_request', f'Invalid filter: {ex}')
    page, nxt = _paginate_list(_activity_events(u, since, until, types), limit, cur)
    return _list_response(page, nxt)


# ==========================================================================
# Billing (read-only; one-time course purchases, no card or bank details)
# ==========================================================================

def _mask_email(email):
    """j***@gmail.com - never the full address."""
    local, _, domain = (email or '').partition('@')
    return f'{local[:1]}***@{domain}' if local and domain else None


def _billing_events(user, since, until, types, lifetime=False):
    # lifetime=True ignores the history window; it is only used to add up totals, never to list events.
    lo = datetime.min if lifetime else max(since or datetime.min, _history_window())
    hi = until or (_now() + timedelta(days=1))
    titles = {c.id: c.title for c in Course.query.all()}
    events = []
    # The purchase-confirmation email is our receipt: app.py records whether it reached the mail provider.
    mails = UserActivity.query.filter(UserActivity.user_id == user.id, UserActivity.event_type == 'purchase_email').all()

    def receipt_for(enr):
        best = None
        for m in mails:
            if m.course_id not in (None, enr.course_id) or not enr.enrolled_at or not m.created_at:
                continue
            if enr.enrolled_at - timedelta(minutes=2) <= m.created_at <= enr.enrolled_at + timedelta(days=1):
                if best is None or abs(m.created_at - enr.enrolled_at) < abs(best.created_at - enr.enrolled_at):
                    best = m
        return best

    def add(eid, etype, at, cents, currency, status_, desc, failure=None, item=None, receipt=None):
        if at is None or at < lo or at > hi or (types and etype not in types):
            return
        paid_kind = etype in ('payment_succeeded', 'payment_failed', 'refunded')
        sent = (receipt.detail or '').strip().lower().startswith('sent') if receipt else None
        events.append({'id': eid, 'type': etype, 'occurred_at': _iso(at), '_t': at, 'amount': _money(cents),
                       'currency': (currency or 'USD').upper()[:3], 'status': status_, 'invoice_number': None,
                       'description': _short(desc), 'failure_reason': failure,
                       'item_name': _short(item, 200) if item else None, 'item_type': 'course' if item else None,
                       # Stripe Checkout lets the buyer pay by card or wallet and we do not keep which: type "other".
                       'payment_method_type': 'other' if paid_kind else None, 'document_number': None,
                       'receipt_status': ('sent' if sent else 'failed') if receipt else 'not_applicable',
                       'receipt_sent_at': _iso(receipt.created_at) if receipt and sent else None,
                       'invoice_sent_at': None,
                       'sent_to': _mask_email(user.email) if receipt else None})

    for e in Enrollment.query.filter_by(user_id=user.id).all():
        title = titles.get(e.course_id, 'a course')
        if e.payment_source in ('stripe', 'stripe_bundle') or (e.stripe_session_id and e.payment_source != 'admin_grant'):
            cents = e.amount_paid_cents
            note = ''
            if cents is None:
                course = db.session.get(Course, e.course_id)
                cents, note = int(round((course.price or 0) * 100)) if course else 0, ' (list price, amount not recorded)'
            elif e.amount_estimated:
                note = ' (estimated from list price)'
            kind = 'Pro Bundle' if e.payment_source == 'stripe_bundle' else 'Course'
            add(f'enr-{e.id}', 'payment_succeeded', e.enrolled_at, cents, e.currency, 'paid', f'{kind} purchase: {title}{note}',
                item=title, receipt=receipt_for(e))
        else:
            why = 'granted by our team' if e.payment_source == 'admin_grant' else 'free'
            add(f'enr-{e.id}', 'plan_changed', e.enrolled_at, 0, e.currency, 'paid', f'Course access {why}: {title}', item=title)
    for f in FlaggedPayment.query.filter_by(user_id=user.id).all():
        title = titles.get(f.course_id, 'a course')
        tail = {'credit_given': ' - credit given', 'declined': ' - no refund'}.get(f.outcome, '')
        add(f'flag-{f.id}', 'payment_succeeded', f.created_at, f.amount_cents, f.currency, 'paid',
            f'Duplicate payment for {title} (flagged for review{tail})', item=title)
        if f.resolved and f.outcome == 'refunded':
            add(f'flag-{f.id}-refund', 'refunded', f.resolved_at or f.created_at, f.amount_cents, f.currency, 'refunded',
                f'Duplicate payment refunded: {title}', item=title)
    events.sort(key=lambda ev: (ev['_t'], ev['id']), reverse=True)
    for ev in events:
        ev.pop('_t')
    return events


@bp.route('/users/<user_id>/billing', methods=['GET'])
@nexus_auth('billing:read')
def user_billing(user_id):
    u, e = _load_user_or_404(user_id)
    if e:
        return e
    plan = _plans([u.id])[u.id]
    rows = Enrollment.query.filter_by(user_id=u.id).order_by(Enrollment.enrolled_at.desc()).all()
    paid = [r for r in rows if r.payment_source in ('stripe', 'stripe_bundle') or r.stripe_session_id]
    currency = next((r.currency for r in paid if r.currency), None) or 'USD'
    events = _billing_events(u, None, None, set(), lifetime=True)
    by_id = {ev['id']: ev for ev in events}
    titles = {c.id: c.title for c in Course.query.filter(Course.id.in_([r.course_id for r in rows])).all()} if rows else {}
    payments = [ev for ev in events if ev['type'] == 'payment_succeeded']       # newest first
    total = sum((Decimal(ev['amount']) for ev in payments), Decimal('0')) \
        - sum((Decimal(ev['amount']) for ev in events if ev['type'] == 'refunded'), Decimal('0'))
    items = []
    for r in rows[:100]:
        ev = by_id.get(f'enr-{r.id}')
        items.append({'name': _short(titles.get(r.course_id, f'Course #{r.course_id}')), 'type': 'course', 'status': 'active',
                      'price': ev['amount'] if ev and ev['type'] == 'payment_succeeded' else '0.00',
                      'currency': (r.currency or currency or 'USD').upper()[:3], 'period': 'one_time',
                      'purchased_at': _iso(r.enrolled_at), 'expires_at': None})
    return jsonify({
        'user_id': _pid(u), 'plan': plan,
        # Courses are bought once and kept for life, so nothing renews, is "due" or can go past due.
        'plan_status': 'active' if rows else 'none', 'billing_period': 'one_time' if paid else 'none',
        'next_renewal_at': None, 'current_period_end': None, 'amount_due': '0.00', 'currency': currency.upper()[:3],
        # Stripe Checkout lets the buyer pay by card or wallet and we do not keep which, so we only say "other".
        'payment_method_type': 'other' if paid else 'none',
        'billing_admin_url': _user_admin_url(u),
        'items': items, 'last_payment_at': payments[0]['occurred_at'] if payments else None,
        'total_paid': f'{max(total, Decimal("0")):.2f}',
    }), 200


@bp.route('/users/<user_id>/billing/events', methods=['GET'])
@nexus_auth('billing:read')
def user_billing_events(user_id):
    u, e = _load_user_or_404(user_id)
    if e:
        return e
    try:
        limit, cur = _page_args()
        since, until, types = _window_args()
    except ValueError as ex:
        return err(400, 'bad_request', f'Invalid filter: {ex}')
    page, nxt = _paginate_list(_billing_events(u, since, until, types), limit, cur)
    return _list_response(page, nxt)


# ==========================================================================
# Sections: this app's own data about one user (read-only, no content the user created)
# ==========================================================================

def _cell(v):
    return _short(v, 200)


@bp.route('/users/<user_id>/sections', methods=['GET'])
@nexus_auth('support')
def user_sections(user_id):
    u, e = _load_user_or_404(user_id)
    if e:
        return e
    admin_url = _user_admin_url(u)
    courses = {c.id: c for c in Course.query.all()}
    enrs = Enrollment.query.filter_by(user_id=u.id).order_by(Enrollment.enrolled_at.desc()).all()
    attempts = LessonAttempt.query.filter_by(user_id=u.id).order_by(LessonAttempt.created_at.desc()).limit(50).all()
    sub = NewsletterSubscriber.query.filter(func.lower(NewsletterSubscriber.email) == (u.email or '').lower()).first()
    d = lambda dt: dt.strftime('%d %b %Y') if dt else ''  # noqa: E731

    summary = [
        {'label': 'Courses owned', 'value': str(len(enrs))},
        {'label': 'Courses completed', 'value': str(sum(1 for r in enrs if r.status == 'completed' or r.certificate_id))},
        {'label': 'Certificates issued', 'value': str(sum(1 for r in enrs if r.certificate_id))},
        {'label': 'Logins', 'value': str(u.login_count or 0)},
        {'label': 'Last login', 'value': d(u.last_login) or 'Never'},
        {'label': 'Sign-up route', 'value': ('No account (has only written to support)' if isinstance(u, _Guest) else
                                            'Guest checkout' if u.signup_source == 'guest_checkout' else 'Normal sign-up')},
        {'label': 'Password set', 'value': 'Yes' if u.account_setup_complete else 'No (guest has not finished account setup)'},
        {'label': 'Weekly digest', 'value': (sub.status.capitalize() if sub else 'Not subscribed')},
    ]
    course_rows = []
    for r in enrs:
        c = courses.get(r.course_id)
        access = ('Pro Bundle' if r.payment_source == 'stripe_bundle' else 'Stripe payment'
                  if (r.payment_source == 'stripe' or r.stripe_session_id) else 'Granted by team'
                  if r.payment_source == 'admin_grant' else 'Free')
        note = 'Retired course' if c and c.is_legacy else ''
        if r.legacy_access_until:
            note = (note + '; ' if note else '') + f'extended to {d(r.legacy_access_until)}'
        course_rows.append({'course': c.title if c else f'Course #{r.course_id}', 'access': access,
                            'learning': (r.status or 'in-progress').replace('-', ' '), 'progress': f'{r.progress or 0}%',
                            'enrolled': d(r.enrolled_at), 'note': note, 'status': 'info' if note else 'ok'})
    result_rows = []
    for a in attempts:
        c = courses.get(a.course_id)
        result_rows.append({'course': c.title if c else f'Course #{a.course_id}',
                            'lesson': f'Module {a.module_idx + 1}, lesson {a.lesson_idx + 1}',
                            'kind': 'Quiz' if a.kind == 'quiz' else 'Simulation', 'score': f'{a.score:g}%',
                            'result': 'Passed' if a.passed else 'Not passed', 'date': d(a.created_at),
                            'status': 'ok' if a.passed else 'warning'})
    cert_rows = [{'course': r.certificate_course_title or (courses[r.course_id].title if r.course_id in courses else ''),
                  'certificate_id': r.certificate_id, 'issued': d(r.completion_date), 'status': 'ok'}
                 for r in enrs if r.certificate_id]

    def table(sid, title, cols, rows):
        """A 'table' section: every value is plain text of at most 200 characters, at most 50 rows."""
        return {'id': sid, 'title': title, 'layout': 'table', 'admin_url': admin_url,
                'columns': [{'key': k, 'label': lab} for k, lab in cols],
                'rows': [{**{k: _cell(r.get(k, '')) for k, _ in cols}, 'status': r['status']} for r in rows[:50]]}

    sections = [
        {'id': 'account', 'title': 'Account summary', 'layout': 'summary', 'admin_url': admin_url,
         'items': [{'label': i['label'], 'value': _cell(i['value'])} for i in summary]},
        table('courses', 'Courses and access',
              (('course', 'Course'), ('access', 'Access'), ('learning', 'Status'), ('progress', 'Progress'),
               ('enrolled', 'Enrolled'), ('note', 'Note')), course_rows),
        table('results', 'Quiz and simulation results',
              (('course', 'Course'), ('lesson', 'Lesson'), ('kind', 'Type'), ('score', 'Score'), ('result', 'Result'),
               ('date', 'Date')), result_rows),
        table('certificates', 'Certificates',
              (('course', 'Course'), ('certificate_id', 'Certificate ID'), ('issued', 'Issued')), cert_rows),
    ]
    return jsonify({'user_id': _pid(u), 'sections': sections}), 200


# ==========================================================================
# Not-found handler for anything else under /support/v1 (JSON, in the standard error shape)
# ==========================================================================

@bp.route('/<path:rest>', methods=['GET', 'POST', 'PATCH', 'PUT', 'DELETE'])
def _unknown(rest):
    return err(404, 'not_found', 'There is no such endpoint.')


@bp.errorhandler(405)
def _bad_method(_e):
    return err(405, 'method_not_allowed', 'That method is not allowed on this endpoint.')


@bp.errorhandler(500)
def _server_error(_e):
    return err(500, 'server_error', 'Something went wrong on our side.')


# ==========================================================================
# Webhooks: signed, queued, retried
# ==========================================================================

def sign_body(secret, body_bytes):
    return 'sha256=' + hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()


def _deliver(delivery_id):
    """One delivery attempt (claims the row first, so a thread and the retry job never both send it)."""
    now = _now()
    claimed = NexusWebhookDelivery.query.filter(
        NexusWebhookDelivery.id == delivery_id, NexusWebhookDelivery.status == 'pending',
        or_(NexusWebhookDelivery.next_attempt_at.is_(None), NexusWebhookDelivery.next_attempt_at <= now)
    ).update({'next_attempt_at': now + timedelta(seconds=180)}, synchronize_session=False)
    db.session.commit()
    if not claimed:
        return False
    row = db.session.get(NexusWebhookDelivery, delivery_id)
    cfg = _config(create=False)
    row.attempts = (row.attempts or 0) + 1
    ok, code, error = False, None, None
    if not cfg or not cfg.webhook_url or not cfg.webhook_secret:
        error = 'No webhook URL and secret are configured'
        row.status = 'failed'
    else:
        bad = _valid_webhook_url(cfg.webhook_url)
        if bad:
            error = bad
        else:
            body = row.payload.encode()
            try:
                r = requests.post(cfg.webhook_url, data=body, timeout=10, allow_redirects=False, headers={
                    'Content-Type': 'application/json', 'User-Agent': f'{APP_NAME}-Support-API/{SPEC_VERSION}',
                    'X-Signature': sign_body(cfg.webhook_secret, body), 'X-Nexus-Event': row.event,
                    'X-Nexus-Delivery': str(row.id)})
                code = r.status_code
                ok = 200 <= code < 300
                error = None if ok else f'HTTP {code}'
            except requests.RequestException as ex:
                error = _short(f'{type(ex).__name__}: {ex}', 250)
        if ok:
            row.status, row.delivered_at, row.next_attempt_at = 'delivered', _now(), None
        elif row.status != 'failed':
            if row.attempts > len(WEBHOOK_RETRY_DELAYS):
                row.status, row.next_attempt_at = 'failed', None
            else:
                row.next_attempt_at = _now() + timedelta(seconds=WEBHOOK_RETRY_DELAYS[row.attempts - 1])
    row.last_status_code, row.last_error = code, error
    db.session.commit()
    return ok


def _deliver_in_thread(app, delivery_id):
    with app.app_context():
        try:
            _deliver(delivery_id)
        except Exception:
            db.session.rollback()
            app.logger.exception('nexus webhook delivery crashed')


def fire_event(event, object_id):
    """Queues (and immediately tries to send) a webhook. Never raises: support plumbing must not break a request."""
    try:
        cfg = _config(create=False)
        if not cfg or not cfg.webhook_url or not cfg.webhook_secret:
            return None
        payload = {'event': event, 'app': APP_NAME, 'timestamp': _iso(_now()), 'id': str(object_id),
                   'event_id': uuid.uuid4().hex}
        row = NexusWebhookDelivery(event=event, object_id=str(object_id)[:40], payload=json.dumps(payload, separators=(',', ':')),
                                   status='pending', attempts=0, next_attempt_at=_now(), created_at=_now())
        db.session.add(row)
        db.session.commit()
        if os.getenv('NEXUS_WEBHOOKS_SYNC') == '1':
            _deliver(row.id)
        else:
            threading.Thread(target=_deliver_in_thread, args=(current_app._get_current_object(), row.id), daemon=True).start()
        return row.id
    except Exception:
        db.session.rollback()
        print('nexus fire_event failed', flush=True)
        return None


def create_ticket_from_contact(contact):
    """Called by the public contact form: mirrors the new ContactMessage as a ticket the Nexus can see."""
    email = (contact.email or '').strip()
    user = User.query.filter(func.lower(User.email) == email.lower()).first() if email else None
    now = contact.created_at or _now()
    t = SupportTicket(subject=_short(contact.subject or 'General Inquiry', 200) or 'General Inquiry', status='open',
                      priority='normal', channel='form', user_id=user.id if user else None,
                      user_email=email or 'unknown', source_contact_id=contact.id, created_at=now, updated_at=now)
    db.session.add(t)
    db.session.flush()
    db.session.add(SupportMessage(ticket_id=t.id, type='user', author=_short(contact.name or 'User', 100) or 'User',
                                  body_text=contact.message or '', created_at=now))
    db.session.commit()
    fire_event('ticket.created', t.id)
    return t


def notify_user_deleted(user_id):
    """Called when an account is deleted: tells the Nexus to wipe everything it holds about that user."""
    fire_event('user.deleted', user_id)


def process_due_deliveries(limit=50):
    ids = [r.id for r in NexusWebhookDelivery.query.filter(
        NexusWebhookDelivery.status == 'pending', NexusWebhookDelivery.next_attempt_at <= _now())
        .order_by(NexusWebhookDelivery.id).limit(limit).all()]
    sent = sum(1 for i in ids if _deliver(i))
    return len(ids), sent


def _purge_old():
    now = _now()
    NexusApiLog.query.filter(NexusApiLog.created_at < now - timedelta(days=90)).delete(synchronize_session=False)
    NexusIdempotency.query.filter(NexusIdempotency.created_at < now - timedelta(days=7)).delete(synchronize_session=False)
    NexusWebhookDelivery.query.filter(NexusWebhookDelivery.status != 'pending',
                                      NexusWebhookDelivery.created_at < now - timedelta(days=30)).delete(synchronize_session=False)
    db.session.commit()


# ==========================================================================
# Admin endpoints (the "Nexus Integration" tab of the admin dashboard)
# ==========================================================================

def _admin():
    admin, e = _deps['require_admin']()
    return admin, e


def _audit(admin, action, details):
    db.session.add(AuditLog(admin_email=admin.email, action=action, details=_short(details, 400), timestamp=_now()))
    db.session.commit()


def _key_dict(k):
    return {'id': k.id, 'label': k.label, 'prefix': k.key_prefix, 'scopes': _scopes_list(k), 'status': _key_status(k),
            'created_at': _iso(k.created_at), 'created_by': k.created_by, 'expires_at': _iso(k.expires_at),
            'revoked_at': _iso(k.revoked_at), 'last_used_at': _iso(k.last_used_at), 'last_used_ip': k.last_used_ip}


def _parse_scopes(raw):
    if not isinstance(raw, list) or not raw or any(s not in SCOPES for s in raw):
        return None
    return [s for s in SCOPES if s in raw]


@admin_bp.route('', methods=['GET'])
@jwt_required()
def admin_overview():
    admin, e = _admin()
    if e:
        return e
    cfg = _config()
    keys = NexusApiKey.query.order_by(NexusApiKey.id.desc()).all()
    since = _now() - timedelta(hours=24)
    env = (os.getenv('RAILWAY_ENVIRONMENT_NAME') or os.getenv('RAILWAY_ENVIRONMENT') or '').strip()
    last = NexusApiLog.query.order_by(NexusApiLog.id.desc()).first()
    return jsonify({
        'support_api_url': _support_api_base_url(), 'environment': env or None, 'app_name': APP_NAME,
        'capabilities': CAPABILITIES, 'available_scopes': list(SCOPES),
        'keys': [_key_dict(k) for k in keys],
        'config': {'webhook_url': cfg.webhook_url or '', 'has_webhook_secret': bool(cfg.webhook_secret),
                   'ip_allowlist': cfg.ip_allowlist or '', 'history_days': _history_days(), 'max_history_days': MAX_HISTORY_DAYS},
        'webhook': {'events': list(WEBHOOK_EVENTS), 'signature_header': 'X-Signature',
                    'signature_format': 'sha256=<hex HMAC-SHA256 of the raw request body, using the signing secret>',
                    'retry_after_seconds': WEBHOOK_RETRY_DELAYS},
        'stats': {'calls_24h': NexusApiLog.query.filter(NexusApiLog.created_at >= since).count(),
                  'last_call_at': _iso(last.created_at) if last else None,
                  'pending_deliveries': NexusWebhookDelivery.query.filter_by(status='pending').count(),
                  'failed_deliveries': NexusWebhookDelivery.query.filter_by(status='failed').count(),
                  'open_tickets': SupportTicket.query.filter(SupportTicket.status.in_(('open', 'pending'))).count()},
    }), 200


@admin_bp.route('/keys', methods=['POST'])
@jwt_required()
def admin_create_key():
    admin, e = _admin()
    if e:
        return e
    data = _json_body() or {}
    label = _short(data.get('label'), 100)
    scopes = _parse_scopes(data.get('scopes'))
    if not label:
        return jsonify({'msg': 'Give the key a name, for example "Nexus - production".'}), 400
    if not scopes:
        return jsonify({'msg': 'Pick at least one permission.'}), 400
    row, plain = _new_key(label, scopes, admin.email)
    _audit(admin, 'Nexus API Key Created', f'"{label}" ({row.key_prefix}...) with scopes: {", ".join(scopes)}')
    return jsonify({'key': plain, 'record': _key_dict(row),
                    'note': 'Copy this key now. For security it cannot be shown again.'}), 201


@admin_bp.route('/keys/<int:key_id>/rotate', methods=['POST'])
@jwt_required()
def admin_rotate_key(key_id):
    admin, e = _admin()
    if e:
        return e
    old = db.session.get(NexusApiKey, key_id)
    if not old or _key_status(old) in ('revoked', 'expired'):
        return jsonify({'msg': 'That key is not active.'}), 404
    try:
        grace = int((_json_body() or {}).get('grace_hours', 24))
    except (TypeError, ValueError):
        return jsonify({'msg': 'grace_hours must be a number'}), 400
    grace = max(0, min(grace, 168))
    row, plain = _new_key(old.label, _scopes_list(old), admin.email)
    # Zero downtime: the old key keeps working until the grace period ends, so the Nexus can switch over calmly.
    if grace == 0:
        old.revoked_at = _now()
    else:
        soonest = _now() + timedelta(hours=grace)
        old.expires_at = min(old.expires_at, soonest) if old.expires_at else soonest
    db.session.commit()
    _audit(admin, 'Nexus API Key Rotated', f'"{old.label}": {old.key_prefix}... replaced by {row.key_prefix}...; '
           + ('old key revoked now' if grace == 0 else f'old key valid for {grace} more hour(s)'))
    return jsonify({'key': plain, 'record': _key_dict(row), 'old_key': _key_dict(old),
                    'note': 'Copy this key now. For security it cannot be shown again.'}), 201


@admin_bp.route('/keys/<int:key_id>/revoke', methods=['POST'])
@jwt_required()
def admin_revoke_key(key_id):
    admin, e = _admin()
    if e:
        return e
    k = db.session.get(NexusApiKey, key_id)
    if not k:
        return jsonify({'msg': 'Key not found.'}), 404
    if not k.revoked_at:
        k.revoked_at = _now()
        db.session.commit()
        _audit(admin, 'Nexus API Key Revoked', f'"{k.label}" ({k.key_prefix}...)')
    return jsonify({'record': _key_dict(k)}), 200


@admin_bp.route('/config', methods=['PUT'])
@jwt_required()
def admin_update_config():
    admin, e = _admin()
    if e:
        return e
    data = _json_body() or {}
    cfg = _config()
    changes = []
    if 'webhook_url' in data:
        url = (data['webhook_url'] or '').strip()
        if url:
            bad = _valid_webhook_url(url)
            if bad:
                return jsonify({'msg': bad}), 400
        cfg.webhook_url = url or None
        changes.append(f'webhook URL {"set" if url else "cleared"}')
    if data.get('webhook_secret'):
        sec = str(data['webhook_secret']).strip()
        if len(sec) < 16 or len(sec) > 256 or any(ch.isspace() for ch in sec):
            return jsonify({'msg': 'The signing secret must be 16 to 256 characters with no spaces.'}), 400
        cfg.webhook_secret = sec
        changes.append('signing secret replaced with the one given by the Nexus')
    if 'ip_allowlist' in data:
        nets, bad = _parse_allowlist(data['ip_allowlist'] or '')
        if bad:
            return jsonify({'msg': bad}), 400
        cfg.ip_allowlist = '\n'.join(nets) or None
        changes.append(f'IP allowlist {"set to " + ", ".join(nets) if nets else "cleared (any address)"}')
    if 'history_days' in data:
        try:
            days = int(data['history_days'])
        except (TypeError, ValueError):
            return jsonify({'msg': 'History must be a number of days.'}), 400
        if days < 1 or days > MAX_HISTORY_DAYS:
            return jsonify({'msg': f'History must be between 1 and {MAX_HISTORY_DAYS} days.'}), 400
        cfg.history_days = days
        changes.append(f'billing/activity history limit {days} days')
    if cfg.webhook_url and not cfg.webhook_secret:
        cfg.webhook_secret = 'whsec_' + secrets.token_urlsafe(32)
        changes.append('signing secret generated')
    cfg.updated_at = _now()
    db.session.commit()
    if changes:
        _audit(admin, 'Nexus Settings Changed', '; '.join(changes))
    return jsonify({'config': {'webhook_url': cfg.webhook_url or '', 'has_webhook_secret': bool(cfg.webhook_secret),
                               'ip_allowlist': cfg.ip_allowlist or '', 'history_days': _history_days()}}), 200


@admin_bp.route('/webhook-secret', methods=['GET'])
@jwt_required()
def admin_reveal_secret():
    admin, e = _admin()
    if e:
        return e
    cfg = _config()
    if not cfg.webhook_secret:
        cfg.webhook_secret = 'whsec_' + secrets.token_urlsafe(32)
        db.session.commit()
    _audit(admin, 'Nexus Webhook Secret Viewed', 'Signing secret shown to the admin')
    return jsonify({'secret': cfg.webhook_secret}), 200


@admin_bp.route('/webhook-secret/regenerate', methods=['POST'])
@jwt_required()
def admin_regenerate_secret():
    admin, e = _admin()
    if e:
        return e
    cfg = _config()
    cfg.webhook_secret = 'whsec_' + secrets.token_urlsafe(32)
    cfg.updated_at = _now()
    db.session.commit()
    _audit(admin, 'Nexus Webhook Secret Regenerated', 'The Nexus must be given the new secret')
    return jsonify({'secret': cfg.webhook_secret}), 200


@admin_bp.route('/calls', methods=['GET'])
@jwt_required()
def admin_calls():
    admin, e = _admin()
    if e:
        return e
    try:
        page = max(int(request.args.get('page', 1)), 1)
        per_page = min(max(int(request.args.get('per_page', 25)), 1), 100)
    except ValueError:
        return jsonify({'msg': 'page and per_page must be numbers'}), 400
    q = NexusApiLog.query
    total = q.count()
    rows = q.order_by(NexusApiLog.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    labels = {k.id: k.label for k in NexusApiKey.query.all()}
    return jsonify({'total': total, 'items': [{
        'at': _iso(r.created_at), 'key': labels.get(r.key_id, f'key #{r.key_id}'), 'agent': r.agent, 'method': r.method,
        'path': r.path, 'status': r.status} for r in rows]}), 200


def _delivery_dict(d):
    return {'id': d.id, 'event': d.event, 'object_id': d.object_id, 'status': d.status, 'attempts': d.attempts,
            'next_attempt_at': _iso(d.next_attempt_at) if d.status == 'pending' else None,
            'last_status_code': d.last_status_code, 'last_error': d.last_error, 'created_at': _iso(d.created_at),
            'delivered_at': _iso(d.delivered_at)}


@admin_bp.route('/deliveries', methods=['GET'])
@jwt_required()
def admin_deliveries():
    admin, e = _admin()
    if e:
        return e
    rows = NexusWebhookDelivery.query.order_by(NexusWebhookDelivery.id.desc()).limit(50).all()
    return jsonify({'items': [_delivery_dict(d) for d in rows]}), 200


@admin_bp.route('/deliveries/<int:delivery_id>/retry', methods=['POST'])
@jwt_required()
def admin_retry_delivery(delivery_id):
    admin, e = _admin()
    if e:
        return e
    d = db.session.get(NexusWebhookDelivery, delivery_id)
    if not d or d.status == 'delivered':
        return jsonify({'msg': 'Nothing to retry.'}), 404
    d.status, d.attempts, d.next_attempt_at = 'pending', 0, _now()
    db.session.commit()
    _deliver(d.id)
    return jsonify({'delivery': _delivery_dict(db.session.get(NexusWebhookDelivery, delivery_id))}), 200


@admin_bp.route('/webhook-test', methods=['POST'])
@jwt_required()
def admin_webhook_test():
    admin, e = _admin()
    if e:
        return e
    cfg = _config()
    if not cfg.webhook_url or not cfg.webhook_secret:
        return jsonify({'msg': 'Save a webhook URL first.'}), 400
    payload = {'event': 'webhook.test', 'app': APP_NAME, 'timestamp': _iso(_now()), 'id': 'test', 'event_id': uuid.uuid4().hex}
    row = NexusWebhookDelivery(event='webhook.test', object_id='test', payload=json.dumps(payload, separators=(',', ':')),
                               status='pending', attempts=0, next_attempt_at=_now(), created_at=_now())
    db.session.add(row)
    db.session.commit()
    _deliver(row.id)
    row = db.session.get(NexusWebhookDelivery, row.id)
    if row.status == 'pending':        # a test is not retried in the background
        row.status = 'failed'
        db.session.commit()
    _audit(admin, 'Nexus Webhook Test Sent', f'Result: {"delivered" if row.status == "delivered" else (row.last_error or "failed")}')
    return jsonify({'delivery': _delivery_dict(row)}), 200


# ==========================================================================
# Wiring
# ==========================================================================

def register_support_api(app, *, send_email, summarize_user_agent, throttled, client_ip, require_admin,
                         maintenance_state, cron_authorised, domain, ContactMessage):
    _deps.update(send_email=send_email, summarize_user_agent=summarize_user_agent, throttled=throttled,
                 client_ip=client_ip, require_admin=require_admin, maintenance_state=maintenance_state,
                 domain=domain, ContactMessage=ContactMessage)
    app.register_blueprint(bp)
    app.register_blueprint(admin_bp)

    @app.route('/api/nexus/cron/webhooks', methods=['POST'])
    def nexus_cron_webhooks():
        """For a scheduler (e.g. a Railway cron job, every few minutes): re-sends webhooks that failed, and tidies old
        logs. Protected by CRON_SECRET, like the newsletter jobs."""
        if not cron_authorised():
            return jsonify({'msg': 'Forbidden'}), 403
        due, sent = process_due_deliveries()
        _purge_old()
        return jsonify({'due': due, 'delivered': sent}), 200
