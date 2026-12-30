"""Task-local abstract translations. Neither imports nor screening records are modified."""
import json
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from fastapi import Body, Depends, HTTPException
from coscreen import review_workflow
from custom_backend import abstract_channels as channels, ai_keys
from custom_backend.abstract_offline import Offline
from custom_backend.screening_read_service import authorized_queue_projection


def checked(body, old, record):
    target = body.get("target")
    if not isinstance(target, str) or target not in channels.LANGUAGES:
        raise ValueError
    cfg = {"target": target, "enabled": body.get("enabled") is True,
           "offline": body.get("offline") is True, "online": body.get("online") is True}
    cfg["paid"] = body.get("paid", "") if cfg["online"] else ""
    cfg["llm"] = cfg["online"] and body.get("llm") is True
    if cfg["llm"] and not record:
        raise HTTPException(409, "Missing general model")
    cfg["binding"] = channels.binding(record) if cfg["llm"] else ""
    for name, limit in channels.LIMITS.items():
        data = body.get(name, {})
        if not isinstance(data, dict):
            raise ValueError
        secret = data.get("key") or old.get(name, {}).get("key", "")
        cap = data.get("cap", 0)
        if type(cap) is not int or not 0 <= cap <= limit:
            raise ValueError
        auth = {"key": "" if data.get("clear") is True else secret, "region": data.get("region", ""),
                "appid": data.get("appid", "")}
        if any(not isinstance(v, str) or len(v) > 512 or (v and (not v.isascii() or not v.isprintable()))
               for v in auth.values()):
            raise ValueError
        if name == "baidu" and auth["key"] and not auth["appid"].isdigit():
            raise ValueError
        cfg[name] = {**auth, "cap": cap}
    if cfg["paid"] and (cfg["paid"] not in channels.LIMITS or not cfg[cfg["paid"]]["key"]):
        raise ValueError
    return cfg


def identity(ctx):
    return channels.fingerprint([ctx.info.task_id, ctx.info.created_at,
                                 ctx.owner["owner_user_id"] if ctx.owner else ctx.user["user_id"]])


def cache_file(ctx):
    return ctx.info.dir / ".abstract-translations.sqlite3"


def abstract_rows(ctx, keys):
    if not keys or not ctx.owner_db.is_file():
        return {}
    with closing(review_workflow.connect(ctx.owner_db, read_only=True)) as conn:
        return {key: text.strip() for key, text in conn.execute(
            "SELECT zotero_key,abstract FROM articles WHERE is_duplicate_of IS NULL "
            "AND zotero_key IN (SELECT value FROM json_each(?))", (json.dumps(keys),))
            if text and text.strip()}


def cache_read(ctx, target, key, source):
    if not cache_file(ctx).is_file():
        return None
    with closing(sqlite3.connect(cache_file(ctx).as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT translated_abstract,channel FROM abstracts "
                          "WHERE article_id=? AND target=? AND source_version=?",
                          (key, target, channels.fingerprint(source))).fetchone()


class TranslationService:
    def __init__(self, app, root, server):
        self.app = app
        self.root = root.resolve()
        self.path = ai_keys.keys_dir(self.root) / "translations.sqlite3"
        self.offline = Offline(self.root, server)
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.status = {}
        self.retry = {}

    @property
    def runtime(self):
        return self.app.state.review_workflow

    @contextmanager
    def database(self):
        self.path.parent.mkdir(exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.path.chmod(0o600)
            db.execute("CREATE TABLE IF NOT EXISTS settings (id TEXT PRIMARY KEY,task TEXT,uid INTEGER,"
                       "username TEXT,config TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS usage (account TEXT,month TEXT,chars INTEGER,"
                       "PRIMARY KEY(account,month))")
            yield db

    def config(self, token):
        if self.path.exists():
            with self.database() as db:
                row = db.execute("SELECT config FROM settings WHERE id=?", (token,)).fetchone()
                if row:
                    return json.loads(row[0])
        return {}

    def budget(self, provider, auth, count=0):
        # One ledger per credential across tasks. Reserve BEFORE sending, even on timeout.
        account = channels.fingerprint([provider, auth["appid"] if provider == "baidu" else auth["key"]])
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT chars FROM usage WHERE account=? AND month=?", (account, month)).fetchone()
            used = row[0] if row else 0
            if not count:
                return used
            if count + used > auth["cap"]:
                return False
            db.execute("INSERT OR REPLACE INTO usage VALUES(?,?,?)", (account, month, used + count))
            return True

    def save(self, ctx, body):
        uid = ctx.user["user_id"]
        token = identity(ctx)
        try:
            cfg = checked(body, self.config(token), channels.model_key(self.root, uid))
        except (ValueError, TypeError):
            raise HTTPException(400, "Invalid translation settings") from None
        with self.database() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?,?,?,?)",
                       (token, ctx.info.task_id, uid, ctx.user["username"], json.dumps(cfg)))
        self.status.pop(token, None)
        self.retry.pop(token, None)
        self.wake.set()

    def summary(self, ctx):
        token = identity(ctx)
        cfg = self.config(token)
        for name in channels.LIMITS:
            if name in cfg:
                auth = cfg[name]
                auth["used"] = self.budget(name, auth) if auth["key"] else 0
                auth["configured"] = bool(auth.pop("key"))
        cfg.pop("binding", None)
        return dict(settings=cfg, installation=self.offline.status(), progress=self.status.get(token),
                    model=bool(channels.model_key(self.root, ctx.user["user_id"])))

    def _snapshot(self, task, user, token, target):
        runtime = self.runtime
        with runtime.lock(task):
            ctx = runtime.readonly_context(task, user)
            if identity(ctx) != token or ctx.info.archived or not ctx.can_manage or ctx.info.degraded:
                raise HTTPException(403)
            rows, _ = runtime.eligible(ctx, "screen")
            sources = abstract_rows(ctx, [r["zotero_key"] for r in rows])
            with closing(sqlite3.connect(cache_file(ctx))) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS abstracts (article_id TEXT,target TEXT,"
                           "source_version TEXT, translated_abstract TEXT,channel TEXT,"
                           "PRIMARY KEY(article_id,target))")
                db.execute("DELETE FROM abstracts WHERE article_id NOT IN (SELECT value FROM json_each(?))",
                           (json.dumps(list(sources)),))
                done = dict(db.execute("SELECT article_id,source_version FROM abstracts WHERE target=?", (target,)))
            return sources, [(k, v) for k, v in sources.items() if done.get(k) != channels.fingerprint(v)]

    def process(self, token, task, uid, username, cfg):
        target = cfg["target"]
        user = {"user_id": uid, "username": username}
        sources, pending = self._snapshot(task, user, token, target)
        total = len(sources)
        completed = total - len(pending)
        self.status[token] = dict(done=completed, total=total, state="running" if pending else "done")
        if not pending:
            return False
        now = time.monotonic()
        retries = self.retry.setdefault(token, {})
        batch = [(k, v) for k, v in pending if retries.get(k, (0,))[0] <= now][:16]
        if not batch:
            self.status[token]["state"] = retries[pending[0][0]][1]
            return False
        local = [None] * len(batch)
        if cfg["offline"]:
            try:
                local = self.offline.translate(target, [v for _, v in batch])
            except Exception:
                pass
        for (key, text), value in zip(batch, local):
            def current():
                if self.stop.is_set() or self.config(token) != cfg:
                    return False
                ctx = self.runtime.readonly_context(task, user)
                return (not ctx.info.archived and ctx.can_manage and identity(ctx) == token and
                        abstract_rows(ctx, [key]).get(key) == text)
            if not current():
                return False
            channel = "original" if value == text else "argos"
            if not value:
                value, channel = channels.route(cfg, text, self.budget,
                                                lambda: channels.model_key(self.root, uid), current)
                if cfg["online"] and cfg["baidu"]["key"]:
                    self.stop.wait(1.05)
            if value:
                with self.runtime.lock(task):
                    if not current():
                        return False
                    ctx = self.runtime.readonly_context(task, user)
                    with closing(sqlite3.connect(cache_file(ctx))) as db, db:
                        db.execute("INSERT OR REPLACE INTO abstracts VALUES(?,?,?,?,?)",
                                   (key, target, channels.fingerprint(text), value, channel))
                retries.pop(key, None)
                completed += 1
                self.status[token] = dict(done=completed, total=total, state="running")
            else:
                retries[key] = (time.monotonic() + (300 if channel == "provider" else 90), channel)
        return True

    def run(self):
        while not self.stop.is_set():
            self.wake.clear()
            busy = False
            if self.path.exists():
                try:
                    with self.database() as db:
                        tasks = db.execute("SELECT id,task,uid,username,config FROM settings").fetchall()
                    for token, task, uid, name, raw in tasks:
                        if self.stop.is_set():
                            return
                        try:
                            cfg = json.loads(raw)
                            if cfg["enabled"]:
                                busy |= self.process(token, task, uid, name, cfg)
                        except Exception:
                            self.status[token] = dict(state="error")
                except sqlite3.Error:
                    pass
            self.wake.wait(0.2 if busy else 20)

    @contextmanager
    def lifespan(self):
        self.stop.clear()
        worker = threading.Thread(target=self.run, name="abstract-translation", daemon=True)
        worker.start()
        try:
            yield
        finally:
            self.stop.set()
            self.wake.set()
            worker.join(1)


def register_translations(app, root, server, require_user, require_owner):
    service = TranslationService(app, root, server)
    app.state.abstract_translation = service
    base = "/api/tasks/{task_id}/abstract-translations"

    def owner(task_id, user):
        info = require_owner(task_id, user)
        ctx = service.runtime.readonly_context(info.task_id, user)
        if not ctx.can_manage or info.archived or info.degraded:
            raise HTTPException(403, "Task owner required")
        return ctx

    @app.get(base + "/settings")
    def translation_settings(task_id: str, user: dict = Depends(require_user)):
        return service.summary(owner(task_id, user))

    @app.put(base + "/settings")
    def save_translation_settings(task_id: str, body: dict = Body(...), user: dict = Depends(require_user)):
        ctx = owner(task_id, user)
        with service.runtime.lock(ctx.info.task_id):
            service.save(ctx, body)
        return service.summary(ctx)

    @app.post(base + "/install")
    def install_translation(task_id: str, pair: str, user: dict = Depends(require_user)):
        owner(task_id, user)
        if server and os.getenv("REVIEWFLOW_MT_INSTALL") != "1":
            raise HTTPException(403, "Server installation disabled")
        service.offline.install(pair)
        return service.offline.status()

    @app.get(base + "/item")
    def translated_abstract(task_id: str, key: str, user: dict = Depends(require_user)):
        with authorized_queue_projection(service.runtime, task_id, user, "screen") as (ctx, rows, _):
            if not any(r["zotero_key"] == key for r in rows):
                raise HTTPException(404, "Article not in screening scope")
            token = identity(ctx)
            cfg = service.config(token)
            if not cfg:
                return dict(state="disabled")
            source = abstract_rows(ctx, [key]).get(key)
            if not source:
                return dict(state="empty")
            target = cfg["target"]
            found = cache_read(ctx, target, key, source)
            if found:
                return dict(state="ready", translated_abstract=found[0], channel=found[1], target=target)
            state = service.retry.get(token, {}).get(key, (0, "pending"))[1]
            if service.status.get(token, {}).get("state") == "error":
                state = "error"
            return dict(state=state if cfg["enabled"] else "disabled", target=target)
