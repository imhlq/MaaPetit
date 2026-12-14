"""Local desktop bridge for the memory-edition workspace. One preview per run."""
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
sys.path[:0] = [str(ROOT / "src"), str(ROOT.parent)]
os.environ["MAAFW_BINARY_PATH"] = str(ROOT / "maafw")
# Navigation handles small frames and vectors. Avoid reserving one BLAS
# workspace per logical CPU before the first NumPy import.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from tools.live_radar import iter_live, LOCAL  # ty: ignore[import-not-found]
from tools.island_radar import records, building_boundaries, boundary_layers  # ty: ignore[import-not-found]
from tools.island_detour import CrossingHistory, walkable_segment  # ty: ignore[import-not-found]
from maapetit.agent.navigation.memory_heading import MouseHeading
from maapetit.agent.navigation.memory_flight import Flight
from maapetit.agent.navigation.memory_motion import Travel
from tools.island_paths import IslandPaths, BLOCKING_GROUPS  # ty: ignore[import-not-found]
from maapetit.agent.navigation.memory_walk import follow, horizontal


def surface(scan):
    """Compare walkable terrain only if a lost reader has to reconnect."""
    tiles = scan.get("radar",{}).get("navigation",{}).get("tiles",[])
    return (sorted(scan.get("scene",{}).get("maps",[])),
            {(t["x"],t["z"]):hash(repr((t["vertices"],t["faces"]))) for t in tiles
             if t["layer"] == 0 and t["faces"]})


def verify_surface(nav, scan):
    identity = scan["island"]
    if identity.get("landmarkId") == nav.island.get("landmarkId"):
        if identity.get("layoutId") and identity["layoutId"] == nav.island.get("layoutId"):
            return
        if identity.get("landmarkId"):
            maps,tiles = surface(scan)
            original,base = nav.surface
            if (maps == original and tiles.keys() == base.keys() and len(base) >= 100
                    and sum(tiles[k]!=v for k,v in base.items()) <= max(1,len(base)//500)
                    and math.dist(nav.sample(),scan["scene"]["avatarXYZ"]) <= .8):
                return
    raise ValueError("岛屿发生变化，请刷新地图")


def xz(p):
    return [p[0], p[2]]


def window():
    value = subprocess.check_output([
        "pwsh", "-NoProfile", "-Command",
        "$game = @(Get-Process PetitPlanet -ErrorAction SilentlyContinue); if ($game.Count -eq 1) { $game[0].MainWindowHandle }; exit 0"
    ], creationflags=subprocess.CREATE_NO_WINDOW)
    if not value.strip().isdigit() or not int(value):
        raise ValueError("未找到唯一的游戏窗口。请启动星布谷地，进入室外后刷新地图。")
    return int(value)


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
    if adapter.minimized():
        user.ShowWindow(ctypes.c_void_p(hwnd), 9)
    user.SetForegroundWindow(ctypes.c_void_p(hwnd))
    until = time.monotonic() + 8
    while not adapter.foreground():
        if not alive() or time.monotonic() > until or user.GetAsyncKeyState(0x77):
            raise ValueError("未进入游戏前台，已取消")
        time.sleep(.04)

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
        self.feed = iter_live(tracking=True, working=lambda: self.working or "motion", targets=self.target_mode)
        self.ticket = None

    def load(self, *, render=True):
        self.hwnd = window()
        started = time.perf_counter()
        scan = next(self.feed)
        self.scan_seconds = time.perf_counter() - started
        self.island = scan.get("island", {})
        self.surface = surface(scan)
        self.origin = scan["scene"]["avatarXYZ"]
        self.last_pos = self.origin
        radar = scan["radar"]
        self.radar_objects = radar["objects"]
        nav = radar["navigation"]
        tables = json.loads((LOCAL / "tree-catalog.json").read_text(encoding="utf-8-sig"))["tables"]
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
        river = "".join(polygon([(x-w,z-d),(x+w,z-d),(x+w,z+d),(x-w,z+d)])
                        for x,_,z,w,_,d in (radar.get("river") or {}).get("cells", []))
        objects = "".join(f"M{x:.2f},{-z:.2f}m-.16,0a.16,.16 0 1,0 .32,0a.16,.16 0 1,0 -.32,0Z"
                          for x,z in uncertain)
        return dict(center=xz(self.origin), land="".join(map(polygon, faces)),
                    river=river, objects=objects, bounds=bounds)

    def target_mode(self):
        mode = ("+bugs" if self.bugs else "") + ("+fish" if self.fish else "") + ("+stars" if self.stars else "")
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
        self.crops = tick.get('crops')
        self.sites = tick.get("sites")
        self.trees = tick.get("trees") or []
        self.beach = tick.get("beach")
        self.yaw = tick.get("yaw")
        self.camera_yaw = tick.get("cameraYaw")
        p = tick.get("xyz")
        if not p or len(p) != 3 or not all(map(math.isfinite, p)):
            reason = tick.get("reason", "no-position")
            raise ValueError(f"定位中断（{reason}），请刷新地图")
        self.last_pos = p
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
    pipe = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))

    def alive():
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
                    result = flow.request(req["action"], ticket)
                elif req["action"] == "map":
                    result = nav.load()
                elif req["action"] == "route":
                    flow.reset()
                    result = nav.route(req["point"])
                elif req["action"] == "go":
                    result = nav.go(req["ticket"])
                else:
                    raise ValueError("无效的寻路操作")
            except ValueError as exc:
                disarm()
                flow.reset()
                result = dict(error=str(exc))
            except Exception:
                disarm()
                flow.reset()
                import traceback
                traceback.print_exc()
                result = dict(error="导航中止，请确认游戏处于室外前台，刷新地图后重试")
            print(json.dumps(result, allow_nan=False), file=out, flush=True)
    finally:
        disarm()
        flow.reset()
        nav.feed.close()


if __name__ == "__main__":
    main()
