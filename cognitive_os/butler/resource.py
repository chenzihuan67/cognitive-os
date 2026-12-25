"""Fail-closed admission trial. Has no engine start/stop or inference capability."""
from .owner import log, require, uid


class Reservation:
    def __init__(self, owner):
        self.owner = owner

    def inspect(self):
        with self.owner.lock, self.owner.app.transaction(False) as db:
            return dict(db.execute("SELECT * FROM resource").fetchone())

    def plan_capacity(self, capacity, workload, measured, **options):
        """Read-only advisory derived from existing reservation; not a grant."""
        from ..resource_envelope import assess
        with self.owner.lock, self.owner.app.transaction(False) as db:
            state = db.execute("SELECT state FROM resource").fetchone()[0]
            free = state == "free" and not self.owner.closed and not self.owner.stopped
            return assess(capacity, workload, measured, reservation_free=free, **options)

    def plan_recovery(self, ticket, before, observations, *, no_resident, **options):
        """Advisory check of release evidence for the current releasing ticket."""
        from ..resource_envelope import assess_recovery
        with self.owner.lock, self.owner.app.transaction(False) as db:
            state, current = db.execute("SELECT state,ticket FROM resource").fetchone()
            eligible = (state == "releasing" and current == ticket and not self.owner.closed)
            return assess_recovery(before, observations,
                                   no_resident=eligible and no_resident is True, **options)

    def move(self, action, ticket, observation=None):
        with self.owner.lock, self.owner.app.transaction() as db:
            require(not self.owner.closed, "closed")
            state, current, engine, seen = db.execute("SELECT state,ticket,engine,observed FROM resource").fetchone()
            require(ticket == current, "wrong reservation")
            if action in ("observe","reserve_text","reserve_image","release"):
                require(observation is not None and type(observation[0]) is int and observation[0]>seen,
                        "fresh independent observation required")
                seen, idle = observation
                if action=="observe":
                    require(state in ("unknown","free"), "active")
                elif action=="release":
                    require(state=="releasing","active")
                else:
                    require(state=="free" and not self.owner.stopped, "occupied")
                if idle is not True:
                    state = "unknown"
                elif action=="observe":
                    state,current,engine = "free","",""
                elif action=="release":
                    state,current,engine = "free","",""
                else:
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
