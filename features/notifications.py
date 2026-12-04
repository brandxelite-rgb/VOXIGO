"""Durable, company-owner inbox. This module never sends external messages."""
import re

from core import Failure, uid, utc, value

BASE = '/api/full/notifications'
DEFAULTS = {'enabled': True, 'job_success': True, 'job_failure': True}
STREAM = 'job_runs'


def init(store):
    with store.tx() as c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS full_notification_settings (
                tenant TEXT NOT NULL REFERENCES tenants(id),
                scope TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                job_success INTEGER NOT NULL CHECK(job_success IN (0,1)),
                job_failure INTEGER NOT NULL CHECK(job_failure IN (0,1)),
                PRIMARY KEY(tenant,scope)
            );
            CREATE TABLE IF NOT EXISTS full_notification_cursor (
                source TEXT PRIMARY KEY,
                last_row INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS full_notifications (
                id TEXT PRIMARY KEY,
                tenant TEXT NOT NULL REFERENCES tenants(id),
                agent TEXT NOT NULL REFERENCES agents(id),
                source TEXT NOT NULL,
                source_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                created INTEGER NOT NULL,
                read_at INTEGER,
                UNIQUE(tenant,source,source_id)
            );
            CREATE INDEX IF NOT EXISTS full_notifications_tenant_time
                ON full_notifications(tenant,created DESC);
            CREATE INDEX IF NOT EXISTS full_notifications_tenant_unread
                ON full_notifications(tenant) WHERE read_at IS NULL;
        """)
        # Do not flood existing installations with historic jobs when enabled.
        c.execute("INSERT OR IGNORE INTO full_notification_cursor SELECT ?,COALESCE(MAX(rowid),0) FROM job_runs", (STREAM,))


def _settings(c, tenant, scope=''):
    def query(s):
        return c.execute("""SELECT enabled,job_success,job_failure FROM full_notification_settings
                            WHERE tenant=? AND scope=?""", (tenant, s)).fetchone()
    global_values = query('')
    effective = query(scope) if scope else global_values
    result = {key: bool(effective[key]) for key in DEFAULTS} if effective else (
        {key: bool(global_values[key]) for key in DEFAULTS} if global_values else dict(DEFAULTS)
    )
    if scope and global_values and not global_values['enabled']:
        result['enabled'] = False
    return result


def write_settings(store, tenant, payload):
    scope = value(payload, 'agent', 32)
    if scope and not re.fullmatch(r'[a-f0-9]{32}', scope):
        raise Failure('Invalid agent')
    changes = {k: payload[k] for k in DEFAULTS if k in payload}
    if (not changes and payload.get('reset') is not True) or any(type(v) is not bool for v in changes.values()):
        raise Failure('Notification settings must be boolean')
    if 'reset' in payload and type(payload['reset']) is not bool:
        raise Failure('Notification reset must be boolean')
    with store.tx(True) as c:
        if scope and not c.execute("SELECT 1 FROM agents WHERE tenant=? AND id=?", (tenant, scope)).fetchone():
            raise Failure('Agent not found', 404)
        if payload.get('reset'):
            c.execute("DELETE FROM full_notification_settings WHERE tenant=? AND scope=?", (tenant, scope))
        else:
            inherited = _settings(c, tenant)
            existing = c.execute("""SELECT enabled,job_success,job_failure FROM full_notification_settings
                                    WHERE tenant=? AND scope=?""", (tenant, scope)).fetchone()
            values = {k: bool(existing[k]) for k in DEFAULTS} if existing else (
                {**inherited, 'enabled': True} if scope else inherited
            )
            values.update(changes)
            c.execute("""INSERT INTO full_notification_settings(tenant,scope,enabled,job_success,job_failure)
                         VALUES(?,?,?,?,?) ON CONFLICT(tenant,scope) DO UPDATE SET
                         enabled=excluded.enabled, job_success=excluded.job_success, job_failure=excluded.job_failure""",
                      (tenant, scope, *(int(values[k]) for k in DEFAULTS)))
        store.log(c, tenant, 'notifications.settings_updated', scope or tenant)
        return _settings(c, tenant, scope)


def inbox(store, tenant):
    with store.tx() as c:
        rows = c.execute("""SELECT n.id,n.agent,a.name AS agent_name,n.kind,n.title,n.message,
                                  n.created,n.read_at,n.source_id
                            FROM full_notifications n INNER JOIN agents a ON a.id=n.agent AND a.tenant=n.tenant
                            WHERE n.tenant=? ORDER BY n.created DESC,n.rowid DESC LIMIT 100""", (tenant,)).fetchall()
        unread = c.execute("""SELECT COUNT(*) FROM full_notifications
                              WHERE tenant=? AND read_at IS NULL""", (tenant,)).fetchone()[0]
        overrides = [dict(r) for r in c.execute("""SELECT scope AS agent,enabled,job_success,job_failure
                        FROM full_notification_settings WHERE tenant=? AND scope!='' ORDER BY scope LIMIT 250""", (tenant,))]
        for override in overrides:
            for key in DEFAULTS:
                override[key] = bool(override[key])
        return {'notifications': [dict(r) for r in rows], 'unread': unread,
                'settings': _settings(c, tenant), 'agent_overrides': overrides}


def acknowledge(store, tenant, notification_id):
    if not re.fullmatch(r'[a-f0-9]{32}', notification_id):
        raise Failure('Notification not found', 404)
    with store.tx(True) as c:
        result = c.execute("""UPDATE full_notifications SET read_at=COALESCE(read_at,?)
                              WHERE tenant=? AND id=?""", (utc(), tenant, notification_id))
        if not result.rowcount:
            raise Failure('Notification not found', 404)


def tick(store, batch_size=100):
    """Read job outcomes and commit notices and cursor in the same transaction."""
    if type(batch_size) is not int or not 1 <= batch_size <= 500:
        raise ValueError('Invalid notification batch size')
    # Idle workers may be polled repeatedly; avoid reserving a write lock when caught up.
    with store.tx() as c:
        waiting = c.execute("""SELECT EXISTS(SELECT 1 FROM job_runs r WHERE r.rowid>
            (SELECT last_row FROM full_notification_cursor WHERE source=?))""", (STREAM,)).fetchone()[0]
    if not waiting:
        return 0
    with store.tx(True) as c:
        cursor = c.execute("SELECT last_row FROM full_notification_cursor WHERE source=?", (STREAM,)).fetchone()[0]
        rows = c.execute("""SELECT r.rowid AS position,r.id,r.status,r.ended,r.tenant,
                                  j.agent,j.kind,j.title,
                                  EXISTS(SELECT 1 FROM locked_tenants l WHERE l.tenant=r.tenant) AS locked
                            FROM job_runs r JOIN jobs j ON j.id=r.job AND j.tenant=r.tenant
                            JOIN agents a ON a.id=j.agent AND a.tenant=r.tenant
                            WHERE r.rowid>? ORDER BY r.rowid LIMIT ?""", (cursor, batch_size)).fetchall()
        count = 0
        for row in rows:
            if row['locked'] or row['status'] not in ('ok', 'failed'):
                continue
            prefs = _settings(c, row['tenant'], row['agent'])
            success = row['status'] == 'ok'
            kind = 'job_success' if success else 'job_failure'
            if not prefs['enabled'] or not prefs[kind]:
                continue
            title = 'Reminder due' if success and row['kind']=='reminder' else ('Scheduled task finished' if success else 'Scheduled task failed')
            # The workspace inbox links to job history; never duplicate result bodies or secrets.
            message = f"{row['title']} — open Tasks & schedules for details."
            cursor_result = c.execute("""INSERT OR IGNORE INTO full_notifications
                (id,tenant,agent,source,source_id,kind,title,message,created) VALUES(?,?,?,?,?,?,?,?,?)""",
                (uid(),row['tenant'],row['agent'],STREAM,row['id'],kind,title,message,row['ended']))
            count += cursor_result.rowcount
        if rows:
            c.execute("UPDATE full_notification_cursor SET last_row=? WHERE source=?", (rows[-1]['position'], STREAM))
        return count


def route(handler, store, method, path):
    routes = {('GET',BASE),('POST',BASE+'/ack'),('POST',BASE+'/settings')}
    if (method,path) not in routes:
        return False
    tenant = handler.auth(True)['tenant']
    if method=='GET':
        handler.reply(data=inbox(store,tenant))
    else:
        payload = handler.json_body(handler.body())
        if path.endswith('/ack'):
            acknowledge(store, tenant, value(payload, 'id', 32))
            handler.reply(data={'acknowledged': True})
        else:
            handler.reply(data={'settings': write_settings(store,tenant,payload)})
    return True
