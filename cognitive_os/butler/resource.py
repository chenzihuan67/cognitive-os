"""Fail-closed admission trial. Has no engine start/stop or inference capability."""
from .owner import log, require, uid


class Reservation:
    def __init__(self, owner):
        self.owner = owner
        with owner.lock, owner.app.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS resource(slot INTEGER PRIMARY KEY CHECK(slot=1),"
                       " state TEXT, ticket TEXT, engine TEXT, observed INTEGER)")
            db.execute("INSERT OR IGNORE INTO resource VALUES(1,'unknown','','',-1)")
            db.execute("UPDATE resource SET state='unknown' WHERE state!='unknown'")
            log(db,"resource_unknown","restart")

    def move(self, action, ticket, observation=None):
        with self.owner.lock, self.owner.app.transaction() as db:
            require(not self.owner.closed, "closed")
            state, current, engine, seen = db.execute("SELECT state,ticket,engine,observed FROM resource").fetchone()
            require(ticket == current, "wrong reservation")
            if action in ("observe","reserve_text","reserve_image","release"):
                require(observation is not None and type(observation[0]) is int and observation[0]>seen,
                        "fresh independent observation required")
                seen, idle = observation
                if idle is not True:
                    state = "unknown"
                elif action=="observe":
                    require(state in ("unknown","free"), "active")
                    state,current,engine = "free","",""
                elif action=="release":
                    require(state=="releasing","active")
                    state,current,engine = "free","",""
                else:
                    require(state=="free" and not self.owner.stopped, "occupied")
                    state,current,engine = "reserved",uid(),action[8:]
            elif action=="start":
                require(state=="reserved" and not self.owner.stopped, "blocked")
                state="running"
            elif action=="finish":
                require(state=="running","not running")
                state="releasing"
            elif action=="timeout":
                state="unknown"
            else:
                raise ValueError("invalid transition")
            db.execute("UPDATE resource SET state=?,ticket=?,engine=?,observed=?", (state,current,engine,seen))
            log(db,state,current,engine)
            return state,current
