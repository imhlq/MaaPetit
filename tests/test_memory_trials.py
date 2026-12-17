from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest


@pytest.fixture
def trials():
    root = Path(__file__).resolve().parents[1]
    from maapetit.radar_client import available
    if not available():
        pytest.skip("需要独立安装 PetitRadar")
    return runpy.run_path(str(root / "scripts/memory-nav-trials.py"))


def test_narrow_and_chain_labels(trials):
    mesh = SimpleNamespace(water={}, _nearest=lambda p, r: [])
    path = [(0,0,0),(0,0,2),(0,.6,2.5),(0,.6,4),(0,1.2,4.5)]
    plan = dict(route=path,
                jumps=[dict(index=1),dict(index=3)], distance=5)
    assert set(trials["labels"](mesh,plan)) == {"chain","complex","narrow"}
    path[3:] = [(0,.6,8), (0,1.2,8.5)]
    assert "chain" not in trials["labels"](mesh,plan)


def test_river_requires_intersection(trials):
    rect = [(-1,0,1),(1,0,1),(1,0,2),(-1,0,2)]
    mesh = SimpleNamespace(water={}, _nearest=lambda p,r: [p])
    path = [(0,0,0),(0,0,2.8)]
    plan = dict(route=path, jumps=[dict(index=0)], distance=2.8)
    labels = trials["labels"]
    assert labels(mesh,plan) == []
    mesh.water = {cell:[rect] for cell in trials["cells"](*path)}
    assert labels(mesh,plan) == ["river"]



def test_self_marker_only(trials):
    own = trials["api"]["own_avatar"]
    p = (27.5,2.41,12.)
    r = dict(x=p[0],y=p[1],z=p[2],evidence="GoodAvatar(Clone)")
    assert own(r,p)
    assert not own(dict(r, evidence="Rock"),p)
    assert not own(dict(r, footprint=[1]),p)
    assert not own(dict(r, y=3.),p)
    assert not own(dict(r, x=27.8),p)
