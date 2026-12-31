"""A synthetic recovery drill with no inputs. Withdrawals and pauses survive a lost catalog."""

from pathlib import Path
import tempfile
import json

from media_lab.portable import require
from .ephemeral import Grid
from .project import create, head, Project
from .recovery import recover
from .transition_trial import clip


def exercise():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()
        original = base / "original"
        copy = base / "safety"
        fresh = base / "rebuilt"
        create(original)

        def live():
            return Project(original, head(original))

        examples = []
        items = []
        for n in (0, 1, 3, 2, 4):
            film = base / "input.mp4"
            sub = base / "cues.srt"
            film.write_bytes(clip(n))
            sub.write_text(
                f"1\n00:00:00,000 --> 00:00:00,500\nready\n\n2\n00:00:01,000 --> 00:00:01,500\nlabel {n}\n"
            )
            key = live().add([film, sub])
            items.append(key)
            if n in (0, 1, 3):
                live().correct(key, 0, 0, "striped")
                live().correct(key, 1, 0, "dotted")
                examples.append((key, 0, 1, 1, 1))
        gone = base / "discard.txt"
        gone.write_text("do not restore this asset")
        withdrawn = live().add([gone])
        live().withdraw(withdrawn)
        live().trash(items[-1])
        # Preserve a declared common origin without granting another example vote.
        text = []
        for n in range(2):
            p = base / "plain.txt"
            p.write_text(f"side notes {n}")
            text.append(live().add([p]))
        live().relate(text)
        owner = live()
        identity = head(original)
        group = owner.origins(text[0])
        model = Grid()
        require(owner.index(model)["encoded"] == 8)
        rules = [dict(cues=[("subtitle", "ready"), ("subtitle", "ready")])]
        timeline = owner.traces(items[:-1], rules)
        require(timeline["results"][0]["total"] == "6")
        prediction = owner.transition(items[3], 0, 1, model, examples, preview=True)
        require(prediction["before"] == "striped" and prediction["after"] == "dotted")
        verification = owner.recovery_copy(copy, include_paused=True)
        require(verification["paused"] == 1 and verification["denied_payloads"] == 1)
        require(verification == recover(original, identity, copy))
        (original / "catalog.sqlite3").rename(base / "simulated-loss")
        result = recover(original, identity, copy, destination=fresh)
        require(result["materialized"] and head(fresh) == identity)
        back = Project(fresh, identity)
        require(back.origins(text[0]) == group and back.pending() == items[-1:])
        require(back.indexes()["profiles"] == {})
        require(timeline == back.traces(items[:-1], rules))
        try:
            back.transition(items[3], 0, 1, model, examples)
        except ValueError:
            pass
        else:
            raise AssertionError("missing index was accepted")
        require(back.index(model, limit=3)["stop"] == "limit")
        require(back.index(model)["reused"] == 3)
        require(
            prediction == back.transition(items[3], 0, 1, model, examples, preview=True)
        )
        require(model.calls == 16)
        try:
            back.add([gone])
        except ValueError:
            pass
        else:
            raise AssertionError("withdrawn payload")
        (base / "simulated-loss").rename(original / "catalog.sqlite3")
        try:
            head(original)
        except ValueError:
            pass
        else:
            raise AssertionError("old location active")
        back.restore(items[-1])
        require(not Project(fresh, head(fresh)).pending())
    require(not base.exists())
    return dict(
        recovery_drill=True,
        active=verification["active"],
        paused=1,
        withdrawn=1,
        label_revisions=6,
        display_frames=timeline["decoded"],
        ordered_matches=6,
        cold_profiles=0,
        reencoded=8,
        resumed=3,
        identical_prediction=True,
        origins_preserved=True,
        original_inactive=True,
        model_calls=0,
        removed=True,
    )


if __name__ == "__main__":
    print(json.dumps(exercise()))
