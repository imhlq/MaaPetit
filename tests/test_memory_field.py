from types import SimpleNamespace as NS

import pytest

from maapetit.agent.navigation import controller, field


def test_nested_scan_restored_on_interrupt():
    nav = NS(working=False)
    with field.scanning(nav,"sites"):
        with pytest.raises(InterruptedError), field.scanning(nav,"resources:sites"):
            assert nav.working == "resources:sites"
            raise InterruptedError
        assert nav.working == "sites"
    assert nav.working is False


def test_pickup_detector_is_local_to_one_navigator():
    first,second = NS(),NS()
    detector = field.pickup_detector(first)
    assert detector.ready and field.pickup_detector(first) is detector
    assert field.pickup_detector(second) is not detector


@pytest.mark.parametrize("mode",["normal","flicker","missing","cancel","failed"])
def test_wheel_requires_confirmation_and_always_releases(monkeypatch,mode):
    frames = iter(["ring","other","ring","ring","tab","other","tab","tab"]
                  if mode=="flicker" else ["ring","ring","tab","tab"])
    events, waits = [],[]
    def capture():
        if mode=="cancel":
            raise InterruptedError
        return None if mode=="missing" else next(frames)
    def move(_,dx,dy,**kw):
        events.append((dx,dy))
        return mode!="failed"
    monkeypatch.setattr(controller,"relative_camera",move)
    runtime = NS(controller=object(),capture=capture,_foreground_input=lambda:NS(wait=waits.append))
    nav = NS(runtime=runtime,controls=lambda:(lambda keys,_:events.extend(keys),lambda:None,
                                             lambda:events.append("release"),None))
    def select():
        return field.select_tool(nav,lambda f:f=="ring",lambda f:f=="tab",(107,-127),.5)
    if mode=="cancel":
        with pytest.raises(InterruptedError):
            select()
    else:
        assert select() == ("tab" if mode in ("normal","flicker") else None)
    assert events == ["tool_ring"] + ([] if mode in ("missing","cancel") else [(107,-127)]) + ["release"]
    if mode=="normal":
        assert sum(waits) == pytest.approx(1.5)
