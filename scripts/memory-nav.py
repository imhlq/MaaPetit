"""Local desktop bridge for the optional radar service. One preview per run."""
import ctypes
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src/maapetit/radar_client.py").is_file():
    sys.path.insert(0, str(ROOT / "src"))
os.environ["MAAFW_BINARY_PATH"] = str(ROOT / "maafw")
# Navigation handles small frames and vectors. Avoid reserving one BLAS
# workspace per logical CPU before the first NumPy import.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from maapetit.radar_client import sdk

sdk_api = sdk()
geometry = sdk_api.navigation
iter_live = sdk_api.client.iter_live
records = geometry.records
building_boundaries, boundary_layers = geometry.building_boundaries, geometry.boundary_layers
facility_faces, bank_faces, centered_shore = geometry.facility_faces, geometry.bank_faces, geometry.centered_shore
CrossingHistory, walkable_segment = geometry.CrossingHistory, geometry.walkable_segment
IslandPaths, BLOCKING_GROUPS = geometry.IslandPaths, geometry.BLOCKING_GROUPS
from maapetit.agent.navigation.memory_heading import MouseHeading
from maapetit.agent.navigation.memory_flight import Flight
from maapetit.agent.navigation.memory_motion import Travel
from maapetit.agent.navigation.memory_walk import follow, horizontal
from maapetit.agent.navigation.water import flower_catalog
from maapetit.agent.navigation import capture_order
from maapetit.agent.navigation.scene_bag import bag_summary, special_scene


def surface(scan):
    """Compare walkable terrain only if a lost reader has to reconnect."""
    tiles = scan.get("radar",{}).get("navigation",{}).get("tiles",[])
    return (sorted(scan.get("scene",{}).get("maps",[])),
            {(t["x"],t["z"]):hash(repr((t["vertices"],t["faces"]))) for t in tiles
             if t["layer"] == 0 and t["faces"]})


def verify_surface(nav, scan):
    identity = scan["island"]
    if identity.get("sceneKey") and identity["sceneKey"] == nav.island.get("sceneKey"):
        if identity.get("layoutId") and identity["layoutId"] == nav.island.get("layoutId"):
            return
        maps,tiles = surface(scan)
        original,base = nav.surface
        if (maps == original and tiles.keys() == base.keys() and len(base) >= 100
                and sum(tiles[k]!=v for k,v in base.items()) <= max(1,len(base)//500)
                and math.dist(nav.sample(),scan["scene"]["avatarXYZ"]) <= .8):
            return
        raise ValueError("原路线的地形或起点已变化，请刷新地图")
    raise ValueError("无法确认原场景仍在加载，请刷新地图")


def xz(p):
    return [p[0], p[2]]


def window():
    # Use the Windows inbox shell. End users need neither PowerShell 7 nor
    # the development checkout to run the packaged desktop client.
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    value = subprocess.check_output([
        str(shell), "-NoProfile", "-NonInteractive", "-Command",
        "$game = @(Get-Process PetitPlanet -ErrorAction SilentlyContinue); if ($game.Count -eq 1) { $game[0].MainWindowHandle }; exit 0"
    ], creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
    if not value.strip().isdigit() or not int(value):
        raise ValueError("未找到唯一的游戏窗口。请启动星布谷地，进入室外后刷新地图。")
    return int(value)


def focus_game(adapter, hwnd, alive, user):
    """Restore a minimized game and verify the bound window before driving."""
    def check_start():
        if not alive() or user.GetAsyncKeyState(0x77):
            raise ValueError("已取消寻路")
        if adapter.hwnd != hwnd or not adapter.window_alive():
            raise ValueError("游戏窗口已变化，请刷新地图")

    check_start()
    if adapter.minimized():
        user.ShowWindow(ctypes.c_void_p(hwnd), 9)
    if not adapter.foreground():
        check_start()
        adapter._activate_window(hwnd)
    until = time.monotonic() + 1.5
    while True:
        check_start()
        if adapter.foreground() and not adapter.minimized():
            return
        if time.monotonic() >= until:
            raise ValueError("未能自动切换到游戏，已取消寻路")
        time.sleep(.04)


def connect(hwnd, alive, *, camera=False, bind=None):
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum as Input, MaaWin32ScreencapMethodEnum as Capture
    from maa.library import Library
    from maa.tasker import Tasker
    from maapetit.agent.daily.runtime import Runtime

    Library.open(ROOT / "maafw")
    Tasker.set_log_dir(str(ROOT / "logs/navigation"))
    Tasker.set_save_on_error(False)
    controller = Win32Controller(hwnd, Capture.PrintWindow, Input.Seize, Input.Seize)
    if not controller.post_connection().wait().succeeded:
        raise ValueError("无法连接游戏窗口")
    context = SimpleNamespace(tasker=SimpleNamespace(controller=controller, stopping=False),
                              get_node_data=lambda _: {},
                              # Standalone navigation has templates but no Maa OCR pipeline.
                              run_recognition=lambda *_: None, run_task=lambda *_: None)
    runtime = Runtime(context)
    if bind:
        bind(runtime)
    adapter = runtime._foreground_input()
    user = ctypes.windll.user32
    user.GetAsyncKeyState.restype = ctypes.c_short
    user.GetAsyncKeyState(0x77)
    focus_game(adapter, hwnd, alive, user)

    # Fishing also polls Runtime.stopped during the bite and reel loops.
    # Latch a short F8 press so both pollers see it until this connection closes.
    class NavigationTasker(SimpleNamespace):
        halted = False

        @property
        def stopping(self):
            self.halted = self.halted or not alive() or not adapter.foreground() or bool(user.GetAsyncKeyState(0x77))
            return self.halted

    context.tasker = NavigationTasker(controller=controller)
    adapter.stopped = lambda: context.tasker.stopping

    held = set()

    def release():
        adapter.release()
        held.clear()

    landed = -math.inf

    def drive(keys, jump_gap):
        nonlocal landed
        if camera and jump_gap is not None:
            keys = (*keys, "jump")
        wait_left = .38-(time.monotonic()-landed)
        if jump_gap is not None and wait_left > 0:
            adapter.wait(wait_left)
        # Keep common keys down through turns, including diagonal transitions.
        for key in keys:
            if key not in held:
                adapter._down(runtime.game_keys.get(key))
        for key in held.difference(keys):
            adapter.release_key(runtime.game_keys.get(key).code)
        held.clear()
        held.update(keys)
        if jump_gap is not None and not camera:
            adapter.wait(.11 if jump_gap < 1 else .05)
            runtime.hold_key("jump", .08)
            adapter.wait(min(.48, max(.05, jump_gap/4-.13)))
            release()
            adapter.wait(.72)
            landed = time.monotonic()

    adapter.wait(.45)
    def toggle():
        adapter.check()
        if not runtime.press_key("sprint", post_delay=0.):
            raise ValueError("右键冲刺输入失败")

    def turn(dx):
        from maapetit.agent.navigation.controller import relative_camera
        adapter.check()
        if not relative_camera(runtime.controller, dx, 0, humanize=False):
            raise ValueError("水平转镜失败")
        adapter.check()

    if camera:
        return drive, adapter.check, release, toggle, turn
    return drive, adapter.check, release, toggle


def polygon(points):
    return "M" + "L".join(f"{x:.3f},{-z:.3f}" for x, z in points) + "Z"


def own_avatar(row, origin):
    return (row.get("evidence") == "GoodAvatar(Clone)" and not row.get("footprint")
            and math.dist((row["x"], row["y"], row["z"]), origin) < .02)


class Navigator:
    def __init__(self, alive=lambda: True):
        self.alive = alive
        self.mouse_gain = None
        self.working = False
        self.bugs = self.stars = self.fish = False
        self.latest = {}
        self.last_pos = None
        self.target_time = -math.inf
        self.last_mode = ""
        self.drop_observer = None
        self.drop_snapshot = None
        options = {}
        if getattr(sdk_api.client, "DROP_SNAPSHOTS", False):
            options["watch_drops"] = lambda: self.drop_observer is not None
        self.feed = iter_live(tracking=True, working=lambda: self.working or "motion",
                              targets=self.target_mode, **options)
        self.ticket = None

    def load(self, *, render=True):
        self.hwnd = window()
        started = time.perf_counter()
        scan = next(self.feed)
        self.focus_supported = scan.get("focusSupported", False)
        self.inventory_supported = scan.get("taskInventory", False)
        self.drop_supported = scan.get("dropSnapshots", False) and getattr(sdk_api.client, "DROP_SNAPSHOTS", False)
        self.scan_seconds = time.perf_counter() - started
        self.island = scan.get("island", {})
        special = special_scene(scan)
        if special and self.island.get("ownership") != "special":
            self.inventory_supported = False
        self.surface = surface(scan)
        self.origin = scan["scene"]["avatarXYZ"]
        self.last_pos = self.origin
        radar = scan["radar"]
        self.radar_objects = radar["objects"]
        nav = radar["navigation"]
        catalog = sdk_api.client.catalog()
        tables = catalog["tables"]
        self.item_names = {r["id"]: r.get("name") for r in tables["items"]["rows"]}
        profile = sdk_api.client.profile()
        self.species_data = capture_order.catalog(tables, profile, scan.get("catalog")
                                                  if scan.get("catalog")==catalog.get("sha256") else None)
        self.flower_plants, self.flower_variants = flower_catalog(tables)
        self.flower_buds = {r["plant"]:r["bud"] for r in tables["flowers"]["rows"] if r.get("bud")}
        self.bud_models = {r["model"].split("/")[-1]+"(Clone)":r["id"]
                           for r in tables["entities"]["rows"] if r["id"] in self.flower_buds.values()
                           and "_3Flower_" in r.get("model","")}
        self.flower_names = {r["id"]: r.get("name") for r in tables.get("items", {}).get("rows", [])
                             if r["id"] in self.flower_variants}
        self.crop_seeds = {ident: row["seed"] for row in tables.get("crops",{}).get("rows",[])
                           for ident in row["seedlings"]}
        rows = [r for r in records(scan, tables) if not own_avatar(r, self.origin)]
        blocked = building_boundaries(rows, boundary_layers(nav))
        uncertain = [(r["x"], r["z"]) for r in rows
                     if r["group"] in BLOCKING_GROUPS and not r.get("footprint")]
        self.crossings = CrossingHistory()
        self.travel = None
        self.hazards = [(r["x"], r["y"], r["z"]) for r in rows
                        if r["group"] in BLOCKING_GROUPS and r["group"] != "NPC"]
        self.graph = IslandPaths(nav, self.origin, blocked=blocked, uncertain=uncertain, deferred=True,
                                 river=(radar.get("river") or {}).get("cells", []))
        self.top = max(p[1] for face in self.graph.faces for p in face) + 1
        if not render:
            return {}
        faces = [[xz(p) for p in face] for face in self.graph.faces]
        xs, zs = zip(*(p for face in faces for p in face))
        bounds = [min(xs)-1, -max(zs)-1, max(xs)-min(xs)+2, max(zs)-min(zs)+2]
        layers = {key: [] for key in ("river", "bank", "mixed", "unverified", "bridge", "ramp")}
        for row in rows:
            if row["group"] != "River":
                continue
            x,z,w,d = (row[key] for key in ("x","z","halfX","halfZ"))
            layer = {"flat":"river", "mixed":"mixed", "unknown":"unverified"}.get(row.get("surface","unknown"), "bank")
            layers[layer].append(polygon([(x-w,z-d),(x+w,z-d),(x+w,z+d),(x-w,z+d)]))
        for face in bank_faces(radar, rows):
            layers["bank"].append(polygon([point[:2] for point in face]))
        layers.update(shoreLand=[], shoreWater=[])
        for x,z,dry in centered_shore(radar, rows):
            layers["shoreLand" if dry else "shoreWater"].append(f"M{x-.3:.2f},{-z-.3:.2f}h.6v.6h-.6Z")
        for layer, triangle in facility_faces(radar):
            layers[layer].append(polygon(triangle))
        objects = "".join(f"M{x:.2f},{-z:.2f}m-.16,0a.16,.16 0 1,0 .32,0a.16,.16 0 1,0 -.32,0Z"
                          for x,z in uncertain)
        summary = None
        if special:
            try:
                counts = self.task_inventory()
            except (OSError, ValueError, RuntimeError):
                counts = None
            summary = bag_summary(counts, tables["items"]["rows"])
        return dict(sceneOnly=not special and self.island["sceneOnly"] and self.island.get("ownership") != "visit",
                    special=summary,
                    center=xz(self.origin), land="".join(map(polygon, faces)),
                    objects=objects, bounds=bounds, **{k:"".join(v) for k,v in layers.items()})

    def task_inventory(self):
        read = getattr(sdk_api.client, "task_inventory", None)
        if self.inventory_supported and read:
            return read(self.island["sceneId"])
        return None

    def final_drops(self, after):
        receive = getattr(sdk_api.client, "drop_tail", None)
        return receive(self.island["sceneId"], after) if receive else None

    def target_mode(self):
        mode = ("+bugs" if self.bugs else "") + ("+fish" if self.fish else "") + ("+stars" if self.stars else "")
        focus = getattr(self, "focus_key", None)
        if (getattr(self, "focus_supported", False) and focus and self.bugs
                and not self.fish and not self.working):
            self.last_mode = ""
            return f"{mode}+focus:{focus}"
        if mode == self.last_mode and time.monotonic()-self.target_time < .16:
            return ""
        self.last_mode = mode
        return mode

    def sample(self):
        tick = next(self.feed, {})
        if tick.get("wildlife") is not None:
            self.latest = tick
            self.target_time = time.monotonic()
        elif not self.stars and not self.bugs and not self.fish:
            self.latest = {}
            self.target_time = -math.inf
        self.flowers = tick.get("flowers")
        self.flower_forms = tick.get("forms")
        self.crops = tick.get('crops')
        self.sites = tick.get("sites")
        self.soil_pits = tick.get("soilPits", False)
        self.wood_drops = tick.get("woodDrops",False)
        self.trees = tick.get("trees") or []
        self.beach = tick.get("beach")
        self.yaw = tick.get("yaw")
        self.camera_yaw = tick.get("cameraYaw")
        p = tick.get("xyz")
        if not p or len(p) != 3 or not all(map(math.isfinite, p)):
            reason = tick.get("reason", "no-position")
            raise ValueError(f"定位中断（{reason}），请刷新地图")
        self.last_pos = p
        frame = tick.get("dropSnapshot")
        if (self.drop_observer and frame and isinstance(frame.get("sites"), list)
                and (not self.drop_snapshot or frame["stamp"] > self.drop_snapshot["stamp"])):
            self.drop_snapshot = frame
            self.drop_observer(frame)
        if self.travel is not None:
            self.travel.observe(tick["actors"], time.monotonic())
        return p

    def route(self, point, *, origin=None):
        self.ticket = None
        self.travel = None
        pos = self.sample() if origin is None else origin
        if not all(map(math.isfinite, point)):
            raise ValueError("无效坐标")
        target = [point[0], self.top, point[1]]
        plan = self.graph.point_route(pos, target, .12, ground=True)
        if plan["routeStatus"] == "origin-off-mesh":
            raise ValueError("当前地图未覆盖角色位置，请刷新地图")
        if not plan["route"] or plan["distance"] < .35:
            raise ValueError("请点击可到达的地面，距离至少 0.35 米")
        self.crossings.begin()
        if self.crossings.failed and any(
                self.crossings.cost(*plan["route"][j["index"]:j["index"]+2], False) > 3.
                for j in plan["jumps"]):
            alt = self.crossings.alternative(self.graph,pos,plan["route"][-1],[])
            if alt:
                plan = alt
        self.plan = plan
        self.ticket = secrets.token_hex(12)
        self.created = time.monotonic()
        return dict(route=list(map(xz, plan["route"])), distance=plan["distance"],
                    jumps=[j["index"] for j in plan["jumps"]], ticket=self.ticket)

    def controls(self):
        if self.mouse_gain is None:
            return connect(self.hwnd, self.alive)
        drive, check, release, toggle, self.turn = connect(self.hwnd, self.alive, camera=True)
        return drive, check, release, toggle

    def go(self, ticket):
        if not self.ticket or ticket != self.ticket or time.monotonic()-self.created > 60:
            raise ValueError("预览已失效，请重新选点")
        self.ticket = None
        if window() != self.hwnd:
            raise ValueError("游戏窗口已变化，请刷新地图")
        drive, check, release, toggle = self.controls()
        def replan(origin, goal, zones, guard):
            return self.crossings.alternative(self.graph, origin, goal, zones, guard)

        travel = Travel(toggle, replan, self.hazards,
                        grounded=lambda p: bool(self.graph._nearest(p, .18)))
        travel.crossings = self.crossings
        travel.yield_ground = getattr(self,"yield_ground",None)
        travel.visible = lambda a,b,zones: walkable_segment(self.graph,a,b,zones)
        if self.mouse_gain is not None:
            travel.mouse = MouseHeading(self.turn, lambda: self.yaw, self.mouse_gain, lambda: self.camera_yaw)
            travel.flight = Flight(travel.mouse)
        self.travel = travel
        pos = follow(self.plan, self.sample, drive, check, release, travel=self.travel)
        return dict(pos=xz(pos), gap=horizontal(pos, self.plan["route"][-1]),
                    sprints=sum(kind=="sprint" for kind, _ in self.travel.pace.events),
                    replans=[reason for reason, _ in self.travel.replans])


def main():
    # Keep native framework logs out of the line protocol.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    # The desktop owns stdin. Stop even if the parent exits while the game has focus.
    import msvcrt
    import _overlapped  # ty: ignore[import-not-found]  # Windows CPython extension without stubs
    import _winapi
    pipe = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
    name = os.environ.get("MAAPETIT_NAV_STOP_EVENT")
    cancel = _overlapped.CreateEvent(None, True, False, name) if name else None

    def alive():
        if cancel is not None and _winapi.WaitForSingleObject(cancel, 0) != _winapi.WAIT_TIMEOUT:
            return False
        return bool(ctypes.windll.kernel32.PeekNamedPipe(pipe, None, 0, None, None, None))

    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--mouse-gain", type=float, help="实测水平转镜角度/输入单位")
    import runpy
    mission = runpy.run_path(str(Path(__file__).with_name("memory-mission.py")))
    net = runpy.run_path(str(Path(__file__).with_name("memory-insect.py")), init_globals={"mission":mission})
    nav = net["NetNavigator"]()
    nav.alive = alive
    nav.mouse_gain = parser.parse_args().mouse_gain or .0536
    flow = mission["DesktopFlow"](nav,net["DesktopNet"])
    # WebView status can be stale behind the game. Keep the actual step results
    # locally without tickets, coordinates, screenshots or radar payloads.
    from logging import Logger
    from logging.handlers import RotatingFileHandler
    events = Logger("navigation")
    try:
        directory = ROOT / "logs/navigation"
        directory.mkdir(parents=True, exist_ok=True)
        events.addHandler(RotatingFileHandler(directory / "tasks.jsonl", maxBytes=2_000_000,
                                              backupCount=2, encoding="utf8"))
    except OSError:
        pass
    def trace(**row):
        events.info(json.dumps(dict(at=time.strftime("%Y-%m-%d %H:%M:%S"), **row), ensure_ascii=False))
    from maapetit.agent.navigation.broadcast import NavigationBroadcast
    nav.broadcast = NavigationBroadcast(ROOT, trace)
    def report(**row):
        if "selected" in row:
            nav.broadcast.select(row["selected"])
        fields = {k: str(row[k])[:100] for k in ("aim","outcome","fishing","recovery","food","selected","previous","camera","missing",
                  "shovel","snow","ore","rock","burst","resource","attempt","kind","seconds","deferred") if k in row}
        if "bank" in row:
            trace(bank=row["bank"])
        if "resync" in row:
            trace(resync=row["resync"], swing=row["swing"])
        if fields:
            trace(**fields)
    nav.report = report
    monitor = None
    def disarm():
        nonlocal monitor
        if monitor is not None:
            monitor.close()
            monitor = None
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                action = req["action"]
                if action == "star_off":
                    disarm()
                    result = {}
                elif action == "star_on":
                    disarm()
                    ctypes.windll.user32.GetAsyncKeyState(0x77)
                    monitor = net["StarWatch"](nav)
                    assert monitor is not None
                    result = monitor.status()
                elif action in ("star_poll","star_catch"):
                    if monitor is None:
                        raise ValueError("飞流星监测已关闭")
                    if ctypes.windll.user32.GetAsyncKeyState(0x77):
                        raise ValueError("F8 已停止飞流星监测")
                    result = monitor.status() if action == "star_poll" else monitor.catch(flow,req.get("ticket"))
                elif req["action"] in ("survey", "begin", "step", "stop"):
                    ticket = req.get("ticket")
                    if action == "begin":
                        nav.broadcast.begin(ticket)
                    elif action != "step":
                        nav.broadcast.finish()
                    result = flow.request(req["action"], ticket)
                    # Keep cancellation latched until cleanup has released all input.
                    if action == "stop" and cancel is not None:
                        _overlapped.ResetEvent(cancel)
                    if action in ("begin","step"):
                        nav.broadcast.update_result(result)
                        trace(action=action, running=bool(result.get("ticket")),
                              **{k:result[k] for k in ("reason","done","skipped","net","mixed") if k in result})
                elif action == "confirm_home":
                    with sdk_api.client.connect() as client:
                        result = sdk_api.client.rpc(client, op="confirm_home", scene=nav.island["sceneId"])
                    if not result.get("confirmed"):
                        raise ValueError("无法确认当前场景，请刷新地图")
                elif req["action"] == "map":
                    result = nav.load()
                elif req["action"] == "route":
                    nav.broadcast.finish()
                    flow.reset()
                    result = nav.route(req["point"])
                elif req["action"] == "go":
                    result = nav.go(req["ticket"])
                else:
                    raise ValueError("无效的寻路操作")
            except ValueError as exc:
                nav.broadcast.finish("interrupted")
                trace(error=str(exc)[:180])
                disarm()
                flow.reset()
                result = dict(error=str(exc))
            except Exception as exc:
                nav.broadcast.finish("interrupted")
                import traceback
                trace(error=type(exc).__name__,
                      frames=[f"{Path(s.filename).name}:{s.lineno}" for s in traceback.extract_tb(exc.__traceback__)[-6:]])
                disarm()
                flow.reset()
                traceback.print_exc()
                result = dict(error="导航中止，请确认游戏处于室外前台，刷新地图后重试")
            print(json.dumps(result, allow_nan=False), file=out, flush=True)
    finally:
        disarm()
        flow.reset()
        nav.broadcast.finish()
        nav.feed.close()
        if cancel is not None:
            _winapi.CloseHandle(cancel)


if __name__ == "__main__":
    main()
