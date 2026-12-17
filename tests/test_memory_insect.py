import runpy
import time
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest


@pytest.fixture
def trial():
    root = Path(__file__).resolve().parents[1]
    from maapetit.radar_client import available
    if not available():
        pytest.skip("需要独立安装 PetitRadar")
    return runpy.run_path(str(root / "scripts/memory-insect.py"))


def bug(key=1, x=0., seen=1000):
    return dict(key=key, model="butterfly", xyz=[x, .6, 0.], seen=seen)


def test_fresh_nearby_tracks_only(trial):
    tick = dict(xyz=[0,0,0], wildlife=[bug(2,2),bug(3,11),bug(4,1,599),bug(5,1,1001),
                                      bug(6,1),dict(model="fish")])
    assert [o["key"] for o in trial["targets"](tick, {"butterfly"}, 1000)] == [6,2]


def test_predict_only_same_continuous_track(trial):
    predict = trial["predict"]
    cur = bug(x=.2, seen=1200)
    assert predict(bug(),cur) == pytest.approx([.38,.6,0])
    for old in [None, bug(2), bug(x=2), bug(seen=1200), bug(seen=500), dict(bug(),model="other")]:
        assert predict(old,cur) == cur["xyz"]


def test_net_icons_are_distinct_and_anchored(trial):
    net = trial["Net"]()
    for h in [720,800]:
        f = np.zeros((h,1280,3),dtype=np.uint8)
        assert not net.match(f,"tab")
        f[h-177:h-128,1196:1239] = net.icons["tab"]
        assert net.match(f,"tab")
        assert not net.match(f,"wheel")


def test_no_swing_if_prompt_lost_or_frame_stale(trial):
    net = trial["Net"]()
    f = np.zeros((720,1280,3),dtype=np.uint8)
    f[543:592,1196:1239] = net.icons["tab"]
    nav = NS(runtime=NS(capture=lambda:f),controls=lambda:(None,lambda:None,lambda:None,None))
    assert net.swing(nav) is None
    net.prompt = NS(detect=lambda _:True)
    assert net.swing(nav,seen=0) is None


def test_expired_prompt_never_strikes_or_repeats_detection(trial):
    net = trial["Net"](shore=True)
    f = np.zeros((720,1280,3),dtype=np.uint8)
    h,w = net.icons["tab"].shape[:2]
    f[543:543+h,1196:1196+w] = net.icons["tab"]
    assert net.match(f,"tab")
    nav = NS(runtime=NS(hold_key=lambda *_:pytest.fail("expired input")),
             controls=lambda:(None,lambda:None,lambda:None,None))
    net.prompt = NS(detect=lambda _:pytest.fail("repeated detection"))
    assert net.swing(nav,prompt_frame=f,prompt_hit=NS(icon_score=.98),
                     captured_at=time.perf_counter()-.12) is None


@pytest.mark.parametrize("shore",[True,False])
def test_color_bound_preserves_full_score_across_scales(trial,shore):
    tool = trial["Net"](shore=shore)
    detector = tool.prompt
    reference = type(detector)(trial["ROOT"]/"resource/image/exploration")
    reference._bounds = [(a,b,-1.) for a,b,_ in reference._bounds]
    rng = np.random.default_rng(50)
    frame = np.zeros((720,1280,3),dtype=np.uint8)
    for template,mask in detector._catch_templates:
        h,w = template.shape[:2]
        for noise in (0.,.2,.35,.55,1.):
            crop = frame[220:220+h+12,405:405+w+12]
            crop[:] = rng.integers(0,256,crop.shape,dtype=np.uint8)
            dest = crop[6:6+h,6:6+w]
            dest[:] = np.where(mask!=0,template*(1-noise)+dest*noise,dest)
            boxes = [(165,120,165+w+12,120+h+12)]
            expected = reference.detect(frame,candidates=boxes)
            assert detector.detect(frame,candidates=boxes)==expected
            if not noise:
                assert expected and expected.icon_score>.98


def test_stamina_blocks_execution_and_releases(trial,monkeypatch):
    released = []
    nav = NS(controls=lambda:(None,lambda:None,lambda:released.append(True),None))
    monkeypatch.setattr(trial["field_actions"], "energy", lambda n,inspect_only:"no_stamina")
    result = trial["attempt"](nav,iter([]),NS(equip=lambda n:None),set(),None,0.)
    assert result == {"result":"no_stamina"} and released == [True]


def test_never_switch_to_neighbour_when_target_lost(trial):
    nav = NS(controls=lambda:(None,lambda:None,lambda:None,None),runtime=NS(capture=lambda:None),
             sample=lambda:[0,0,0],turn=lambda _:None,mouse_gain=.0536,camera_yaw=0,yaw=0)
    tool = NS(match=lambda *_:True,prompt=NS(detect=lambda _:None))
    feed = (dict(xyz=[0,0,0],wildlife=[bug(k,.1,time.time_ns()//1000000)]) for k in [1,2])
    assert trial["observe"](nav,feed,tool,{"butterfly"},None)["result"] == "lost"


@pytest.mark.parametrize("recovers",[True,False])
def test_camera_loss_brakes_and_rechecks_without_turning_blind(trial,monkeypatch,recovers):
    clock = [1.]
    events = []
    def wait(dt):
        clock[0] += dt
    monkeypatch.setitem(trial["observe"].__globals__,"time",
                        NS(monotonic=lambda:clock[0],perf_counter=time.perf_counter,time_ns=time.time_ns))
    nav = NS(controls=lambda:(lambda *_:events.append("down"),lambda:None,
                              lambda:events.append("up"),None),
             graph=NS(_nearest=lambda p,r:[(0,p,0)]),sample=lambda:[0,0,0],
             runtime=NS(capture=lambda:None,_foreground_input=lambda:NS(wait=wait)),
             turn=lambda _:pytest.fail("blind steering"),mouse_gain=.0536,camera_yaw=0,yaw=0)
    tool = NS(match=lambda *_:True,prompt=NS(detect=lambda _:None))
    monkeypatch.setitem(trial["api"],"walkable_segment",lambda *_:True)
    def frames():
        for i in range(40):
            nav.camera_yaw=0 if i==0 or (recovers and i>=4) else None
            obj=dict(bug(2 if recovers and i==5 else 1,0,time.time_ns()//1000000),xyz=[0,0,5])
            yield dict(xyz=[0,0,0],wildlife=[obj])
    result=trial["observe"](nav,frames(),tool,{"butterfly"},None)
    assert result["result"]==("lost" if recovers else "camera_unavailable")
    assert events==["down","up"]*(2 if recovers else 1)


def test_continuous_tracking_and_braking():
    from maapetit.agent.navigation.insect import stride, heading_error
    assert stride(4, 12, True, False) == "walk"
    assert stride(4, 12, False, False) == "turn"
    assert stride(1.6, 12, True, False) == "turn"
    assert stride(1.4, 2, True, True) == "trim"
    assert stride(.6, 3, False, True) == "wait"
    assert heading_error(np.radians(1),np.radians(359)) == pytest.approx(2.)


def test_gain_requires_agreement_and_species_match():
    from maapetit.agent.navigation.insect import feedback
    assert feedback([], "A") == ("unconfirmed", None)
    assert feedback(["A","B"], "A") == ("unconfirmed", None)
    assert feedback(["B","B"], "A") == ("other_insect", "B")
    assert feedback(["A","A"], "A") == ("caught", "A")


def test_old_remote_sighting_only_guides_travel(trial):
    from maapetit.agent.navigation.insect import choose
    far = bug(3, 24, 20000)
    tick = dict(xyz=[0,0,0], wildlife=[bug(1,2,60000),bug(2,3,0),far])
    excluded = {(1,"butterfly")}
    assert choose(tick,{"butterfly"},excluded,60000) == far
    assert far not in trial["targets"](tick,{"butterfly"},60000)
    assert choose(tick,{"butterfly"},excluded,71000) is None


def test_retry_requires_same_live_individual(trial):
    for key, age, expected in [(1,0,True),(1,600,False),(2,0,False)]:
        tick = dict(xyz=[0,0,0],wildlife=[bug(key,1,time.time_ns()//1000000-age)])
        assert trial["recovery"](None, iter([tick]), bug(), "unconfirmed") is expected


def test_forward_is_held_until_target_loss(trial,monkeypatch):
    events = []
    positions = iter([[0,0,z] for z in [0,0,0,.02,.35,.8,1.1]])
    nav = NS(controls=lambda:(lambda *_:events.append("down"),lambda:None,
                              lambda:events.append("up"),None),
             graph=NS(_nearest=lambda p,r:[(0,p,0)]),sample=lambda:next(positions),
             runtime=NS(capture=lambda:None),turn=lambda _:None,mouse_gain=.0536,camera_yaw=0,yaw=0)
    tool = NS(match=lambda *_:True,prompt=NS(detect=lambda _:None))
    monkeypatch.setitem(trial["api"],"walkable_segment",lambda *_:True)
    def frames():
        for k in [1,1,1,1,1,2]:
            obj = dict(bug(k,0,time.time_ns()//1000000),xyz=[0,0,5])
            yield dict(xyz=[0,0,0],wildlife=[obj])
    assert trial["observe"](nav,frames(),tool,{"butterfly"},None)["result"] == "lost"
    assert events == ["down","up"]


def test_first_catch_requires_title_and_known_name(monkeypatch):
    from maapetit.agent.navigation.insect import GainReader
    frame = np.zeros((720,1280,3),dtype=np.uint8)
    for title, line, expected in [("网到了！","第一次网到了可爱的蚕蛾。","蚕蛾"),
                                  ("确认？","第一次网到了可爱的蚕蛾。",None),
                                  ("网到了！","还有其他事情吗？",None)]:
        words = iter([title,line])
        reader = object.__new__(GainReader)
        reader.names = {"蚕蛾"}
        monkeypatch.setattr(reader,"line",lambda _:next(words))
        assert GainReader.first_catch(reader,frame) == expected


def test_tight_stance_shortens_but_never_ignores_mesh(trial,monkeypatch):
    graph = NS(_nearest=lambda p,r:[(0,p,0)])
    monkeypatch.setitem(trial["api"],"walkable_segment",lambda g,p,end,z:end[2]<.6)
    assert trial["clear_stride"](graph,[0,0,0],0,.31) == .075
    monkeypatch.setitem(trial["api"],"walkable_segment",lambda *_:False)
    assert trial["clear_stride"](graph,[0,0,0],0,.31) is None


def test_summary_counts_retries_and_unfinished_attempts_once():
    from maapetit.agent.navigation.insect import summarize
    stats = summarize([dict(attempt=1,target="A"),
                       dict(index=1,result="caught",swing=True,initial=dict(swing=True),seconds=3.3),
                       dict(attempt=2,target="A")])["A"]
    assert stats["success_pct"] == 50 and stats["swings"] == 2
    assert stats["failures"] == {"interrupted":1} and stats["mean_seconds"] == 3.3


def test_refresh_rejects_wrong_island(trial,monkeypatch):
    nav = NS(hwnd=1,controls=lambda:(None,lambda:None,None,None),working=False,feed=(x for x in []))
    monkeypatch.setitem(trial["api"],"window",lambda:1)
    monkeypatch.setitem(trial["api"],"iter_live",lambda **_:iter([dict(island=dict(layoutId="other"))]))
    with pytest.raises(ValueError,match="同一地图"):
        trial["refresh_position"](nav,iter([dict(xyz=[0,0,0])]),dict(layoutId="first",sceneKey="home"))


def test_intercept_bounded_and_drops_reversals(trial):
    predict = trial["insect"].intercept
    track = [bug(),bug(x=.2,seen=1200),bug(x=.4,seen=1400)]
    assert predict(track,[-4,0,0]) == pytest.approx([1.04,.6,0])
    assert predict(track,[0,0,0]) == track[-1]["xyz"]
    for last in [bug(x=.1,seen=1400),bug(x=.4,seen=1800),bug(x=2,seen=1400)]:
        assert predict(track[:2]+[last],[-4,0,0]) == last["xyz"]


def test_ground_handoff_requires_clear_new_approach(trial,monkeypatch):
    resume = trial["can_resume"]
    graph = NS(_nearest=lambda p,r:[(1,p)])
    p,goal = [0,0,0],[4,.5,0]
    monkeypatch.setitem(trial["api"],"walkable_segment",lambda *_:False)
    assert not resume(graph,p,goal,[2,.5,0])
    assert resume(graph,p,goal,[.8,.5,0])
    monkeypatch.setitem(trial["api"],"walkable_segment",lambda *_:True)
    assert resume(graph,p,goal,[2,.5,0])
    assert not resume(graph,p,goal,[2,2,0])
    assert not resume(graph,p,goal,goal)


def test_stations_reuse_search_and_avoid_previous_point(trial):
    starts = []
    p,q = [0,0,0],[3,.6,0]
    graph = NS(set_origin=lambda pos,max_cost: starts.append(max_cost),
               _nearest=lambda point,r,ground:[(1,point)],
               route=lambda point,r:dict(route=[p,point],distance=np.linalg.norm(point),jumps=[]))
    station = trial["insect"].station
    _,first,_ = station(graph,0,p,q)
    assert first == pytest.approx([2.44,0,0])
    _,other,_ = station(graph,0,p,q,avoid=[first])
    assert np.linalg.norm(np.subtract(first,other)) >= .45
    assert len(starts) == 2 and max(starts) < 9
    assert station(graph,0,p,[3,4,0]) is None


@pytest.mark.parametrize("length,jumps,ok", [(4.8,2,True),(7.1,2,False),(4.8,3,False)])
def test_two_terraces_only_on_short_approaches(trial,length,jumps,ok):
    p,q = [0,0,0],[2,1.6,0]
    graph = NS(set_origin=lambda *a,**kw:None,
               _nearest=lambda point,r,ground:[(1,point)],
               route=lambda point,r:dict(route=[p,point],distance=length,jumps=[{}]*jumps))
    assert bool(trial["insect"].station(graph,1.2,p,q)) is ok


def test_ground_handoff_disarmed_during_sprint_and_jump(trial,monkeypatch):
    navigator = trial["NetNavigator"]
    monkeypatch.setattr(navigator.__base__,"sample",lambda self:[0,0,0])
    nav = navigator()
    nav.plan = {"jumps":[{}]}
    nav.graph = NS(_nearest=lambda p,r:[(1,p)])
    nav.travel = NS(pace=NS(fast=False))
    nav.watch = iter([dict(xyz=[0,0,0],wildlife=[bug(1,.7,time.time_ns()//1000000)])]),(1,"butterfly"),[2,0,0]
    assert nav.sample() == [0,0,0]
    nav.plan["jumps"] = []
    nav.travel.pace.fast = True
    assert nav.sample() == [0,0,0]
    nav.travel.pace.fast = False
    with pytest.raises(trial["ResumeTracking"]):
        nav.sample()


@pytest.mark.parametrize("kind",["insect","star","shore"])
def test_desktop_net_preview_step_and_reset(trial,monkeypatch,kind,tmp_path):
    name = {"star":"飞流星","shore":"虎纹对虾","insect":"虎斑蝶"}[kind]
    model = {"star":"paper","shore":"shrimp","insect":"butterfly"}[kind]
    scope = trial["DesktopNet"].start.__globals__
    point = [0,0,0]
    identity = dict(layoutId="map",sceneKey="house")
    events = []
    def sample():
        nav.latest = dict(xyz=point,unlocked={"44001":False},wildlife=[dict(bug(k,k,time.time_ns()//1000000),model=m)
                                             for k in (1,2) for m in ("paper","butterfly","opened","shrimp")])
        nav.target_time = time.monotonic()
        return point
    monkeypatch.setitem(trial["api"],"iter_live",lambda **kw:pytest.fail("second radar"))
    monkeypatch.setitem(scope,"catalog",lambda kind:({},{model:name},{name}))
    monkeypatch.setitem(scope,"Net",lambda *,shore:NS(shore=shore,match=lambda *_:True,equip=lambda _:events.append("equip")))
    monkeypatch.setattr(trial["insect"],"GainReader",lambda *_:None)
    monkeypatch.setattr(trial["field_actions"],"energy",lambda nav:"ready")
    monkeypatch.setitem(scope,"observe",lambda *args,**kw:dict(result="caught",caught=name))
    nav = NS(island=identity,sample=sample,daily_stars=trial["DailyStars"](tmp_path),controls=lambda:(None,lambda:None,lambda:None,None),
             runtime=NS(capture=lambda:None))
    flow = trial["mission"]["DesktopFlow"](nav,trial["DesktopNet"])
    nav.species_data = ({44001:3}, {model:{44001}})
    preview = flow.request("survey",kind)
    if kind == "star":
        assert preview["captureCounts"] is None
    else:
        assert preview["captureCounts"] == dict(known=2,identified=2,locked=2,gold=2,purple=0)
    assert {p["kind"] for p in preview["points"]} == {kind}
    assert preview["total"] == 2 and not preview["ticket"] and not events
    token = flow.request("begin",kind+"+food")["ticket"]
    assert nav.allow_food and not events
    one = flow.request("step",token)
    assert one["done"] == 1 and len(one["points"]) == 1 and name in one["net"]["last"]
    assert one["net"]["kind"] == kind
    if kind != "star":
        assert one["captureCounts"]["locked"] == 1
    with pytest.raises(ValueError):
        flow.request("step",token)
    assert flow.net.tool.shore == (kind=="shore")
    if kind=="shore":
        flow.net.tool.restore_after_star = True
    two = flow.request("step",one["ticket"])
    assert two["done"] == 2 and not two["ticket"] and not nav.allow_food
    assert events == ["equip"]*(2 if kind=="shore" else 1) and not nav.bugs
    flow.request("begin",kind)
    flow.request("stop",None)
    assert not nav.bugs and not nav.allow_food


def test_star_catalog_isolation(trial):
    items = {25036:"飞流星",25039:"拆开的飞流星",44001:"虎斑蝶",900001:"飞流星"}
    rows = [dict(id=25036,kind=44,model="Prop/Paper"),dict(id=25036,kind=101),
            dict(id=25039,kind=44,model="Prop/Opened"),dict(id=900001,kind=60,model="FX"),
            dict(id=44001,kind=66,model="Cre/Butterfly")]
    cat = trial["target_catalog"]
    tables = dict(entities=dict(rows=rows))
    _,stars,names = cat(tables,items,"star")
    assert stars == {"Paper(Clone)":"飞流星"}
    assert cat(tables,items,"insect")[1] == {"Butterfly(Clone)":"虎斑蝶"}
    assert names == {"飞流星","虎斑蝶"}
    assert trial["insect"].feedback(["虎斑蝶"]*2,"飞流星")[0] == "other_insect"
    assert trial["insect"].feedback(["飞流星"]*2,"飞流星")[0] == "caught"
    with pytest.raises(ValueError,match="飞流星模型"):
        cat(dict(entities=dict(rows=rows[1:])),items,"star")


def test_priority_refresh_catch_resume_and_duplicate_suppression(trial,monkeypatch,tmp_path):
    scope = trial["StarWatch"].catch.__globals__
    position = [0.,0.,0.]
    identity = dict(layoutId="map",sceneKey="house")
    events = []
    rows = []
    def sample():
        nav.latest = dict(xyz=position,wildlife=rows)
        nav.target_time = time.monotonic()
        return position
    monkeypatch.setitem(trial["api"],"iter_live",lambda **kw:pytest.fail("second radar"))
    monkeypatch.setitem(scope,"catalog",lambda kind:({},{"star":"飞流星"},{"飞流星"}))
    nav = NS(island=identity,sample=sample,allow_food=True,stars=False,daily_stars=trial["DailyStars"](tmp_path),
             controls=lambda:(None,lambda:None,lambda:None,None),
             runtime=NS(capture=lambda:None))
    flow = trial["mission"]["DesktopFlow"](nav)
    flow.token = "paused"
    flow.garden = NS(steps=object())
    original = nav.report
    watch = trial["StarWatch"](nav)
    watch.tool = NS(match=lambda *_:True,equip=lambda _:events.append("equip"))
    monkeypatch.setattr(trial["field_actions"],"energy",lambda nav:"ready")
    def observe(*args,lock):
        assert not nav.priority() and not nav.allow_food and lock==(4,"star")
        return dict(result="caught",caught="飞流星")
    monkeypatch.setitem(scope,"observe",observe)
    assert not nav.priority() and watch.status()["ticket"] is None and not events
    rows.append(dict(bug(3,16,time.time_ns()//1000000),model="star"))
    assert not nav.priority()
    rows.append(dict(bug(4,1,time.time_ns()//1000000),model="star"))
    assert nav.priority()
    token = watch.status()["ticket"]
    result = watch.catch(flow,token)
    assert result["caught"] == result["attempts"] == 1 and events == ["equip"]
    assert not nav.priority() and flow.token == "paused" and flow.garden.steps is None
    assert nav.report is original and nav.allow_food
    with pytest.raises(ValueError):
        watch.catch(flow,token)
    rows.append(dict(bug(5,1,time.time_ns()//1000000),model="star"))
    token = watch.status()["ticket"]
    rows.clear()
    assert watch.catch(flow,token)["attempts"] == 1 and events == ["equip"]
    watch.close()
    assert nav.priority is None


def test_priority_interrupt_only_on_walkable_ground(trial):
    nav = trial["NetNavigator"]()
    nav.priority = lambda:True
    nav.graph = NS(_nearest=lambda p,r:[])
    events = []
    nav.travel = NS(pace=NS(slow=events.append))
    nav.yield_ground([0,0,0],1)
    assert not events
    nav.graph = NS(_nearest=lambda p,r:[p])
    with pytest.raises(trial["mission"]["PriorityTarget"]):
        nav.yield_ground([0,0,0],2)
    assert events == [2] and nav.travel is None


def test_minor_tile_update_requires_matching_session_and_position(trial):
    api = trial["api"]
    vertices = [0]
    scan = dict(island=dict(layoutId="new",sceneKey="same"),
                scene=dict(maps=["home"],avatarXYZ=[0,0,0]),
                radar=dict(navigation=dict(tiles=[dict(x=i,z=0,layer=0,faces=[1],vertices=[i] if i else vertices) for i in range(120)])))
    nav = NS(island=dict(layoutId="old",sceneKey="same"),sample=lambda:[0,0,0],surface=api["surface"](scan))
    vertices[0] = 3
    api["verify_surface"](nav,scan)
    nav.sample = lambda:[2,0,0]
    with pytest.raises(ValueError):
        api["verify_surface"](nav,scan)
    nav.sample = lambda:[0,0,0]
    nav.island["sceneKey"] = "different"
    with pytest.raises(ValueError):
        api["verify_surface"](nav,scan)


def test_stars_saved_by_game_day_and_account(trial,tmp_path):
    from datetime import datetime
    from maapetit.agent.account_state import save_account_state
    before = datetime(2026,12,15,5,59)
    after = datetime(2026,12,15,6,0)
    counter = trial["DailyStars"](tmp_path)
    for success in (True,False,True,True,True):
        counter.record(success,before)
    saved = trial["DailyStars"](tmp_path)
    saved.refresh(before)
    assert (saved.caught,saved.attempts) == (3,4)
    save_account_state({"current_uid":"test-other"},tmp_path)
    other = trial["DailyStars"](tmp_path)
    other.refresh(before)
    assert other.caught == 0
    assert saved.refresh(after) and not saved.caught and not saved.attempts


def test_daily_limit_pauses_and_resumes_shared_stars(trial,monkeypatch,tmp_path):
    from maapetit.agent.daily import clock
    from datetime import datetime
    current = datetime(2026,12,15,5,59)
    monkeypatch.setattr(clock,"server_day_key",lambda now=None:clock.server_day_start(current).date().isoformat())
    day = trial["DailyStars"](tmp_path)
    for _ in range(3):
        day.record(True)
    nav = trial["NetNavigator"]()
    nav.island = {}
    nav.daily_stars = day
    nav.last_pos = [0,0,0]
    modes = []
    def sample():
        modes.append(nav.target_mode())
        nav.latest = dict(xyz=[0,0,0],wildlife=[])
        nav.target_time = time.monotonic()
        return [0,0,0]
    monkeypatch.setattr(nav,"sample",sample)
    monkeypatch.setitem(trial["StarWatch"].__init__.__globals__,"catalog",lambda kind:({},{},set()))
    watch = trial["StarWatch"](nav)
    assert watch.status()["caught"] == 3 and not nav.stars and not nav.priority()
    current = datetime(2026,12,15,6,0)
    assert watch.status()["caught"] == 0 and nav.stars
    assert modes == ["+stars"]
    nav.bugs = True
    assert nav.target_mode() == "+bugs+stars"
    watch.close()
    assert nav.target_mode() == "+bugs"

def test_shore_catalog_and_tool(trial):
    model = "43011_Cre_2biobeach_huwenduixia"
    items = {43011:"虎纹对虾",42014:"贝壳",43050:"赶海沙包",48002:"剧情",44001:"蝴蝶"}
    rows = [dict(id=i,kind=k,model=v) for i,k,v in [
        (48002,26,model),(43011,26,"folder/"+model),(43050,26,"Oth_shabaomanghe"),
        (42014,22,"42014_Cre_2mol_maozhuage"),(44001,66,"44001_Cre_butterfly")]]
    _,names,species = trial["target_catalog"](dict(entities=dict(rows=rows)),items,"shore")
    assert names == {model+"(Clone)":"虎纹对虾"} and species == {"虎纹对虾"}
    tool = trial["Net"](shore=True)
    assert tool.prompt.ready
    for key, x, y in (("wheel",784,444),("tab",1218,572)):
        frame = np.zeros((720,1280,3),dtype=np.uint8)
        frame[y-24:y+24,x-24:x+24] = tool.icons[key]
        assert tool.match(frame,key)
        assert not trial["Net"]().match(frame,key)

def test_shore_rare_dialogue_needs_known_species_and_panel(monkeypatch):
    from maapetit.agent.navigation.insect import GainReader
    frame = np.zeros((720,1280,3),dtype=np.uint8)
    reader = object.__new__(GainReader)
    reader.names = {"海胆","火焰海胆"}
    assert not reader.first_catch(frame,shore=True)
    frame[550:660,350:930] = [208,228,233]
    for title,body,expected in [
        ("呼、哈……抓到了——","是少见的火焰海胆！","火焰海胆"),
        ("抓到了——","不认识！",None),
        ("被火焰海胆扎到，","会感到被火烧一般的剧痛！",None)]:
        words = iter([title,body])
        monkeypatch.setattr(reader,"line",lambda _:next(words))
        assert reader.first_catch(frame,shore=True)==expected

def test_shore_stance_projects_inside_last_strip_and_reuses_one_query(trial):
    calls = []
    origin = [0,0,0]
    def local_routes(pos):
        calls.append(pos)
        return lambda p,r:dict(route=[pos,p],distance=np.linalg.norm(p),jumps=[])
    graph = NS(local_routes=local_routes,
               _nearest=lambda p,r,ground:[(0,p)] if p[0]<2.03 else [])
    station = trial["insect"].station
    plan = station(graph,0,origin,[3,0,0],shore=True)
    assert plan and 1.9 < plan[1][0] < 2.03
    assert calls==[origin]
    assert not station(graph,0,origin,[3,1,0],shore=True)


def test_shore_lead_resets_on_reversal(trial):
    lead = trial["insect"].intercept
    samples = [bug(x=0),bug(x=.5,seen=1200),bug(x=1,seen=1400)]
    assert lead(samples,[-3,0,0],shore=True)[0] == pytest.approx(2.05)
    assert lead(samples,[-3,0,0]) == samples[-1]["xyz"]
    samples.append(bug(x=.5,seen=1600))
    assert lead(samples,[-3,0,0],shore=True)==samples[-1]["xyz"]


def test_recovery_requires_same_track_and_new_reading(trial):
    now = time.time_ns()//1000000
    o = bug(7,1,now-100)
    for key,seen,ok in [(8,now,False),(7,now-100,False),(7,now,True)]:
        feed = iter([dict(xyz=[0,0,0],wildlife=[bug(key,1,seen)])])
        assert trial["recovery"](None,feed,o,"unconfirmed",shore=True) == ok

def test_shore_motion_and_species_policy(trial):
    motion = trial["insect"].shore_motion
    history = [bug(x=x,seen=t) for x,t in ((0,1000),(.35,1200),(.7,1400))]
    assert motion(history)=="fast"
    assert motion(history[:2]+[bug(x=.01,seen=1400)])=="moving"
    assert motion([bug(seen=t) for t in (1000,1200,1400)])=="still"
    assert motion([bug(seen=t) for t in (1000,1200,1900)])=="unknown"
    items = {43004:"螯龙虾",43080:"海螯虾",43007:"寄居蟹"}
    rows = [dict(id=i,kind=26,model=f"{i}_Cre_example") for i in items]
    _,models,names = trial["target_catalog"](dict(entities=dict(rows=rows)),items,"shore")
    assert names=={"海螯虾","寄居蟹"}
    assert "43004_Cre_example(Clone)" not in models


def test_shore_sprint_requires_room_speed_and_braking():
    from maapetit.agent.navigation.memory_motion import Pace
    events = []
    pace = Pace(lambda:events.append("toggle"))
    for t in (0,.25):
        pace.update([t*3,0,0],t,2.56,sprint_room=2.5)
    assert pace.fast
    pace.update([2,0,0],.6,0,sprint_room=2.5)
    assert not pace.fast and len(events)==2
    for t in (2,2.25):
        pace.update([t*3,0,0],t,2.56)
    assert not pace.fast

@pytest.mark.parametrize("case",["ok","other","ambiguous","stale","wrong_prompt","moved"])
def test_shore_uncover_only_under_locked_crab(trial,case):
    actions = []
    pos = [0,0,0]
    model = "43017_Cre_crab" if case!="other" else "43007_Cre_crab"
    obj = dict(model=model,key=1,xyz=[.7,0,0],seen=time.time_ns()//1000000)
    latest = dict(obj,seen=0) if case=="stale" else obj
    beach = [dict(id=42016,xyz=[.42 if case=="moved" else .7,0,0])]
    if case=="ambiguous":
        beach.append(dict(id=42018,xyz=[.2,0,0]))
    nav = NS(beach=beach,latest=dict(xyz=pos,wildlife=[latest]),sample=lambda:pos,
             controls=lambda:(None,lambda:None,None,None),working="motion",
             runtime=NS(capture=lambda:None,press_key=lambda k,**kw:actions.append(k) or True),
             detector=NS(detect=lambda _:NS(label="对话" if case=="wrong_prompt" else "拾取")))
    assert trial["uncover"](nav,obj)==(42016 if case=="ok" else None)
    assert actions==(["interact"] if case=="ok" else []) and nav.working=="motion"

def test_tongs_windup_tracks_age_lateral_motion_and_reversals(trial):
    point = trial["insect"].closing_point
    samples = [bug(x=x,seen=t) for x,t in ((0,1000),(.4,1200),(.8,1400))]
    assert point(samples,1400,windup=.2)==pytest.approx([1.2,.6,0])
    assert point(samples,1500,windup=.2)==pytest.approx([1.4,.6,0])
    assert point(samples,1800) is None
    assert point(samples+[bug(x=.4,seen=1600)],1600) is None
    assert point(samples[:2],1400) is None
    assert point([bug(seen=t) for t in (1000,1200,1400)],1400) is None

def test_escape_requires_same_fresh_mobile_target(trial):
    check = trial["escaped_track"]
    original = bug(x=.8,seen=1000)
    for o,ok in [(bug(x=2,seen=1500),True),(bug(x=.85,seen=1500),False),
                 (bug(2,2,1500),False),(bug(x=2,seen=1210),False),
                 (dict(bug(x=2,seen=1500),model="other"),False)]:
        assert check(dict(xyz=[0,0,0],wildlife=[o]),original,1500)==ok


def test_swing_releases_feedback_at_first_actionable_frame(trial,monkeypatch):
    from maapetit.agent import fishing_vision
    tool = trial["Net"](shore=True)
    frame = np.zeros((720,1280,3),dtype=np.uint8)
    ready = iter([True,False,True])
    waits = []
    monkeypatch.setattr(tool,"match",lambda *_:next(ready))
    monkeypatch.setattr(tool,"prompt",NS(detect=lambda _:NS(icon_score=.98)))
    monkeypatch.setattr(fishing_vision,"score_catch_toast_frame",lambda _:0.)
    rt = NS(capture=lambda:frame,hold_key=lambda *_:True,_foreground_input=lambda:NS(wait=waits.append))
    nav = NS(runtime=rt,controls=lambda:(None,lambda:None,lambda:None,None),
             food_vision=NS(inspect_resident=lambda *a,**k:NS(low_stamina_toast=False)))
    def sample():
        nav.latest = dict(xyz=[0,0,0],wildlife=[bug(x=2,seen=time.time_ns()//1000000)])
    nav.sample = sample
    result = tool.swing(nav,track=bug())
    assert result["result"]=="escaped" and waits==[.075,.075]

def test_contact_rechecked_after_braking(trial):
    ready = trial["crab_contact_ready"]
    history = [dict(bug(x=x,seen=t),model="43095_Cre_test")
               for x,t in [(.3,1000),(.4,1050),(.5,1100)]]
    nav = NS(crab_history=history,last_pos=[0,0,0],yaw=90)
    assert ready(nav,history[-1],1100)
    # 2 m/s: a 50 ms delay shifts contact from 1.26 to 1.36 m.
    assert not ready(nav,history[-1],1150)
    assert not ready(nav,dict(history[-1],key=2),1100)
    nav.yaw = 0
    assert not ready(nav,history[-1],1100)
    nav.yaw = 90
    history[-1]["xyz"][0] = .4
    assert ready(nav,history[-1],1100) is False
    history[0]["xyz"][0] = .4
    assert ready(nav,history[-1],1100)
    assert not ready(nav,history[-1],1206)


def test_fast_feedback_samples_same_target_until_ready(trial,monkeypatch):
    from maapetit.agent import fishing_vision
    tool = trial["Net"](shore=True)
    frame = np.zeros((720,1280,3),dtype=np.uint8)
    ready = iter([True,False,True])
    waits,keys = [],[]
    monkeypatch.setattr(tool,"match",lambda *_:next(ready))
    monkeypatch.setattr(tool,"prompt",NS(detect=lambda _:NS(icon_score=.98)))
    monkeypatch.setattr(fishing_vision,"score_catch_toast_frame",lambda _:0.)
    rt = NS(capture=lambda:frame,hold_key=lambda *_:True,_foreground_input=lambda:NS(wait=waits.append))
    now = time.time_ns()//1000000
    history = [dict(bug(x=.5,seen=now-dt),model="43095_Cre_test") for dt in (120,80,40)]
    nav = NS(runtime=rt,controls=lambda:(None,lambda:None,lambda:None,None),
             last_pos=[0,0,0],yaw=90,crab_history=history,
             food_vision=NS(inspect_resident=lambda *a,**k:NS(low_stamina_toast=False)))
    def sample():
        keys.append(nav.focus_key)
        nav.latest = dict(xyz=nav.last_pos,wildlife=[dict(history[-1],xyz=[1,.6,0],seen=now)])
    nav.sample = sample
    timing = trial["PursuitTiming"]()
    result = tool.swing(nav,track=history[-1],timing=timing)
    assert result["result"]=="escaped" and not waits
    assert keys==[1,1] and nav.focus_key is None
    assert timing.summary()["feedback_cycle"]["count"]==2
    assert {"tool_hidden","tool_return","resume_after_input"} <= timing.values.keys()


def test_escape_retries_exactly_once_without_another_energy_scan(trial,monkeypatch):
    events = []
    tool = NS(shore=True,match=lambda *_:True,equip=lambda nav:None)
    nav = NS(controls=lambda:(None,lambda:None,lambda:None,None),runtime=NS(capture=lambda:None),
             sample=lambda:[0,0,0])
    scope = trial["tour"].__globals__
    def observe(*args,lock):
        events.append(lock)
        return dict(result="escaped",swing=True)
    monkeypatch.setitem(scope,"observe",observe)
    monkeypatch.setattr(trial["field_actions"],"energy",lambda nav:events.append("energy") or "ready")
    tick = dict(xyz=[0,0,0],wildlife=[bug(7,1,time.time_ns()//1000000)])
    args = NS(limit=1,seconds=60,food_limit=0,min_distance=0,evidence=False)
    rows = list(trial["tour"](nav,iter([tick]),tool,{"butterfly":"test"},args,None,{},{}))
    assert len(rows)==1 and rows[0][1]["initial"]["result"]=="escaped"
    assert events==["energy",(7,"butterfly"),(7,"butterfly")]

def test_pursuit_lock_is_temporary_and_compatible_with_older_servers(trial):
    nav = trial["NetNavigator"]()
    nav.bugs = nav.stars = True
    nav.latest = {}
    seen = []
    def sample():
        seen.append(nav.target_mode())
        return [0,0,0]
    nav.sample = sample
    for supported in (False,True,True):
        nav.focus_supported = supported
        trial["pursuit_sample"](nav,trial["Radar"](nav),True,(12,"43095_Cre_crab"))
        assert nav.focus_key is None
    assert seen == ["+bugs+stars","+bugs+stars+focus:12","+bugs+stars+focus:12"]
    assert nav.target_mode() == "+bugs+stars"

def test_pursuit_reads_newest_target_and_player_together(trial):
    calls = []
    nav = NS(target_time=time.monotonic(), latest=dict(xyz=[0,0,0]))
    def sample():
        calls.append(nav.target_time)
        nav.latest = dict(xyz=[1,0,0],wildlife=[bug(7,2)])
        return nav.latest["xyz"]
    nav.sample = sample
    tick,p = trial["pursuit_sample"](nav,trial["Radar"](nav),True)
    assert calls==[-np.inf] and p==tick["xyz"]==[1,0,0]
    assert tick["wildlife"][0]["xyz"][0]==2


def test_crab_aim_follows_contact_and_rejects_turn_and_stale_read(trial):
    solve = trial["insect"].crab_aim
    history = [bug(1,x,seen=t) for x,t in [(0,1000),(.15,1050),(.30,1100)]]
    aim,closing,ok = solve(history,[-4,0,0],1130)
    assert ok and closing==pytest.approx([1.53,.6,0]) and aim[0]>closing[0]
    assert solve(history,[-4,0,0],1300)==(history[-1]["xyz"],None,False)
    history.append(bug(1,.15,seen=1150))
    aim,closing,ok = solve(history,[2,0,0],1150)
    assert not ok and aim[0]<.15 and closing[0]<.15
    history.append(bug(1,0,seen=1200))
    assert solve(history,[2,0,0],1200)[2]


def test_crab_track_deduplicates_samples_and_resets_between_targets(trial):
    remember = trial["remember_crab"]
    h = []
    for seen in (1000,1050,1100,1100,1080,1150):
        remember(h,bug(seen=seen))
    assert [o["seen"] for o in h]==[1050,1100,1150]
    remember(h,bug(2,seen=1200))
    assert h==[bug(2,seen=1200)]
    remember(h,bug(2,seen=1700))
    assert h==[bug(2,seen=1700)]

def test_native_rounding_does_not_drop_a_fresh_crab(trial,monkeypatch):
    now = [1000]
    obj = bug(seen=1001)
    tick = dict(xyz=[0,0,0],wildlife=[obj])
    clock = trial["pursuit_clock"]
    monkeypatch.setitem(clock.__globals__,"time",NS(time_ns=lambda:now[0]*1000000,
                        sleep=lambda _:now.__setitem__(0,now[0]+1)))
    lock = (obj["key"],obj["model"])
    assert trial["targets"](tick,{"butterfly"},clock(tick,lock))==[obj]
    obj["seen"]=2000
    assert not trial["targets"](tick,{"butterfly"},clock(tick,lock))

def test_mixed_camera_wait_requires_consecutive_fresh_frames(trial, monkeypatch):
    clock = [0.]
    env = trial["camera_ready"].__globals__
    monkeypatch.setitem(env, "time", NS(monotonic=lambda: clock[0]))
    frames = iter([None, 15., float("nan"), 0., 1.])
    adapter = NS(wait=lambda dt: clock.__setitem__(0, clock[0]+dt))
    nav = NS(runtime=NS(_foreground_input=lambda:adapter))
    def sample():
        assert nav.target_time == -float("inf")
        nav.target_time = clock[0]
        nav.camera_yaw = next(frames, None)
    nav.sample = sample
    assert trial["camera_ready"](nav, lambda:None) == (True, 2, .24)
    ready, missing, elapsed = trial["camera_ready"](nav, lambda:None)
    assert not ready and missing > 1 and 2 <= elapsed < 2.1
    def cancel():
        raise ValueError("cancel")
    with pytest.raises(ValueError, match="cancel"):
        trial["camera_ready"](nav, cancel)


def test_five_camera_losses_do_not_retire_the_same_target(trial, monkeypatch):
    env = trial["tour"].__globals__
    tick = dict(xyz=[0,0,0],wildlife=[bug(7,1,time.time_ns()//1000000)])
    nav = NS(controls=lambda:(None,lambda:None,lambda:None,None),runtime=NS(capture=lambda:None),
             sample=lambda:tick["xyz"],latest=tick,target_time=time.monotonic())
    tool = NS(shore=True,match=lambda *_:True,equip=lambda nav:None)
    outcomes = iter([dict(result="camera_unavailable")]*5 + [dict(result="caught",caught="test")])
    monkeypatch.setitem(env,"observe",lambda *a,**kw:next(outcomes))
    monkeypatch.setitem(env,"camera_ready",lambda *_:(True,0,.06))
    monkeypatch.setattr(trial["field_actions"],"energy",lambda nav:"ready")
    args = NS(mixed=True,limit=1,seconds=60,food_limit=0,min_distance=0,evidence=False)
    steps = trial["tour"](nav,trial["Radar"](nav),tool,{"butterfly":"test"},args,None,{}, {})
    for _ in range(5):
        attempted,row = next(steps)
        assert not attempted and row["paused"] and row["result"]=="camera_unavailable"
    attempted,row = next(steps)
    assert attempted=={(7,"butterfly")} and row["result"]=="caught"


def test_mixed_pursuit_survives_empty_live_frame(trial,monkeypatch):
    tool = NS(shore=True,match=lambda *_:True,equip=lambda nav:None)
    nav = NS(controls=lambda:(None,lambda:None,lambda:None,None),runtime=NS(capture=lambda:None),
             sample=lambda:[0,0,0])
    monkeypatch.setitem(trial["tour"].__globals__,"observe",lambda *a,**kw:dict(result="caught",caught="test"))
    monkeypatch.setattr(trial["field_actions"],"energy",lambda nav:"ready")
    tick = dict(xyz=[0,0,0],wildlife=[bug(7,1,time.time_ns()//1000000)])
    args = NS(mixed=True,limit=1,seconds=60,food_limit=0,min_distance=0,evidence=False)
    steps = trial["tour"](nav,iter([dict(tick,wildlife=[]),tick]),tool,{"butterfly":"test"},args,None,{},{})
    assert next(steps)[1]["stop"]=="net_empty"
    assert next(steps)[1]["result"]=="caught"
