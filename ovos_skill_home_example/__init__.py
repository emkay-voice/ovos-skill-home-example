# My home – made with Emkay Blocks (https://blocks.emkay.ai).
# The blocks are in blocks.json in the repository; open it in Emkay Blocks to change them.
from ovos_workshop.decorators import intent_handler
from ovos_workshop.skills import OVOSSkill


def _home(skill, what, data, timeout=10):
    """Ask the home (ovos-PHAL-plugin-home, here or lent by another device): its answer, or {} when nobody answers."""
    from ovos_bus_client.message import Message, dig_for_message
    heard = dig_for_message()
    asked = Message(f"ovos.home.{what}", data, dict(heard.context) if heard else {})
    answer = skill.bus.wait_for_response(asked, f"ovos.home.{what}.response", timeout=timeout)
    # peers answers for a lender it can't reach: {"ok": false, "error": {"code", "message", "peer"}}
    error = (answer.data.get("error") or "") if answer else {"code": "no_answer", "message":
             "nobody answered – is ovos-PHAL-plugin-home here, or on a device this one borrows it from?"}
    error = error if isinstance(error, dict) else {"code": str(error)}
    code = error.get("code")
    if code in ("no_answer", "peer_unavailable", "peer_timeout", "not_allowed"):
        skill.log.warning(f"The home: {code} {error.get('peer') or ''} – {error.get('message') or ''}")
        # once per question, and only to someone who asked out loud
        if heard and (heard.data or {}).get("utterance") and getattr(skill, "_home_told", None) is not heard:
            skill._home_told = heard
            skill.speak_dialog("home_not_allowed" if code == "not_allowed" else "home_unreachable")
    return answer.data if answer else {}


def _home_find(skill, name, kind=None):
    """What a name is in the home: ("device" | "room" | "scene", its id), or (None, None).
    An empty name is the room the device stands in."""
    from ovos_bus_client.message import dig_for_message
    from ovos_bus_client.session import SessionManager
    site = SessionManager.get(dig_for_message()).site_id
    found = _home(skill, "find", {"text": str(name or "").strip(), "kind": kind, "site_id": site})
    if found.get("match"):
        return found.get("type"), found["match"]
    skill.log.warning(f"The home has no {name!r}" + (" – more than one fits" if found.get("candidates") else ""))
    return None, None


def _home_set(skill, name, set_=None, change=None, room_kind=None):
    """Set (or change by) values on a device, or on a room's devices (of a kind) – True when it went."""
    what, ident = _home_find(skill, name)
    if what == "scene":
        return bool(_home(skill, "scene.activate", {"id": ident}).get("ok"))
    if what not in ("device", "room"):
        return False
    target = {"devices": [ident]} if what == "device" else {"rooms": [ident], **({"kind": room_kind} if room_kind else {})}
    asked = {"target": target}
    if set_:
        asked["set"] = set_
    if change:
        asked["change"] = change
    answer = _home(skill, "set", asked)
    if not answer.get("ok"):
        skill.log.warning(f"The home couldn't do it for {name!r}: {answer.get('error') or answer.get('results')}")
    return bool(answer.get("ok"))


def _home_devices(skill, name):
    """The devices a name means: the device, or a room's devices ([] for none)."""
    what, ident = _home_find(skill, name)
    if what == "device":
        found = _home(skill, "device.get", {"id": ident})
        return [found["device"]] if found.get("device") else []
    if what == "room":
        return _home(skill, "room.get", {"id": ident}).get("devices") or []
    return []


def _home_event_is(skill, message, event, name):
    """Whether a home event is this one ("button.pressed:double"), from the device or room a name means (empty: anywhere)."""
    data = (message.data if message else None) or {}
    kind, _, action = event.partition(":")
    if data.get("type") != kind:
        return False
    if action and ((data.get("data") or {}).get("action") or "press") != action:
        return False
    if not str(name or "").strip():
        return True
    what, ident = _home_find(skill, name)
    return ident is not None and ident in (data.get("device"), data.get("room"))


def _now(skill, what):
    """The hour, minute, weekday (1 = Monday), day, month or year now – where the device is."""
    from ovos_utils.time import now_local
    now = now_local()
    return now.isoweekday() if what == "weekday" else getattr(now, what)


def _home_scene(skill, name):
    """Start a scene by its name – True when it went."""
    what, ident = _home_find(skill, name, "scene")
    if what != "scene":
        skill.log.warning(f"The home has no scene {name!r}")
        return False
    return bool(_home(skill, "scene.activate", {"id": ident}).get("ok"))


def _home_crossed(skill, message, key, reading, name, above, limit):
    """Whether a reading of what a name means just went above (or below) a limit."""
    seen = skill.__dict__.setdefault("_home_seen", {})
    ids, crossed = None, False
    for d in ((message.data if message else None) or {}).get("devices") or []:
        value = (d.get("state") or {}).get(reading)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        if ids is None:
            ids = {x["id"] for x in _home_devices(skill, name)} if str(name or "").strip() else None
        if ids is not None and d.get("id") not in ids:
            continue
        before = seen.get((key, d.get("id")))
        seen[(key, d.get("id"))] = value
        over = value > limit if above else value < limit
        was = before is not None and (before > limit if above else before < limit)
        crossed = crossed or (over and not was)
    return crossed


def _sun_time(skill, which, day):
    """Sunrise or sunset on a day where the device is – an aware datetime, or None (the sun doesn't rise or set)."""
    import math
    from datetime import datetime, timedelta, timezone
    coordinate = ((skill.location or {}).get("coordinate") or {})
    lat, lon = float(coordinate.get("latitude") or 0), float(coordinate.get("longitude") or 0)
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(math.radians(lat)) * math.cos(decl))
              - math.tan(math.radians(lat)) * math.tan(decl))
    if abs(cos_ha) > 1:
        return None
    ha = math.degrees(math.acos(cos_ha))
    minutes = 720 - 4 * (lon + (ha if which == "sunrise" else -ha)) - eqtime
    midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return (midnight + timedelta(minutes=minutes)).astimezone(day.tzinfo)


def _sun_next(skill, which, offset):
    """The next sunrise or sunset (with an offset in minutes) from now."""
    from datetime import timedelta
    from ovos_utils.time import now_local
    now = now_local()
    for days in range(0, 400):
        at = _sun_time(skill, which, now + timedelta(days=days))
        if at and at + timedelta(minutes=offset) > now + timedelta(seconds=30):
            return at + timedelta(minutes=offset)
    return None


def _sun_schedule(skill, handler, which, offset):
    """Run handler at the next sunrise or sunset, and after it set the one after."""
    def run(message=None):
        try:
            handler(message)
        finally:
            _sun_schedule(skill, handler, which, offset)
    at = _sun_next(skill, which, offset)
    if at:
        skill.schedule_event(run, at, name=f"{handler.__name__}_{which}")


def _home_lights_on(skill):
    """The names of the lights that are on, with commas ("" for none)."""
    from ovos_bus_client.message import Message
    answer = skill.bus.wait_for_response(Message("ovos.home.get"), "ovos.home.get.response", timeout=10)
    devices = (answer.data.get("devices") or []) if answer else []
    return ", ".join(d["name"] for d in devices if d.get("kind") == "light" and (d.get("state") or {}).get("on"))


class MyHomeSkill(OVOSSkill):
    def initialize(self):
        # the skill's variables: there between sentences while the skill runs
        self.lights = None
        self.add_event("ovos.home.event", self._when_home)   # the home (ovos-PHAL-plugin-home)
        self.add_event("ovos.home.event", self._when_home_2)   # the home (ovos-PHAL-plugin-home)
        self.add_event("ovos.home.changed", self._when_home_reading)   # the home's readings (ovos-PHAL-plugin-home)
        _sun_schedule(self, self._every_sun, "sunset", 0)   # and again after each time: the sun moves

    @intent_handler("which_lights_are_on.intent")
    def handle_which_lights_are_on(self, message):
        self.lights = _home_lights_on(self)
        if not len(self.lights):
            self.speak_dialog("say_4")
        else:
            self.speak_dialog("say_5", {"lights": self.lights})

    def _when_home(self, message=None):
        if not _home_event_is(self, message, "contact.opened", "front door"):
            return
        if _now(self, "hour") >= 17 or _now(self, "hour") < 7:
            _home_set(self, "hallway", {"on": True}, room_kind="light")
        self.speak_dialog("say_1")

    def _when_home_2(self, message=None):
        if not _home_event_is(self, message, "button.pressed:double", "remote"):
            return
        _home_scene(self, "good night")
        self.speak_dialog("say_2")

    def _when_home_reading(self, message=None):
        if not _home_crossed(self, message, "humidity bathroom above 70", "humidity", "bathroom", True, 70):
            return
        self.speak_dialog("say_3")

    def _every_sun(self, message=None):
        _home_set(self, "living room", {"on": True}, room_kind="light")
