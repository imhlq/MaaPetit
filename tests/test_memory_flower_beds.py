import pytest

from maapetit.agent.navigation import water


@pytest.mark.parametrize("ids,kind,ordinary,hybrid,unknown", [
    ([1, 2, 3], "ordinary", 3, 0, 0),
    ([1, 2, 4, 5], "ordinary", 2, 2, 0),
    ([1, 4, 5], "mutant", 1, 2, 0),
    ([4, 5, 99], "mutant", 0, 2, 1),
    ([1, 4, 99], None, 1, 1, 1),
])
def test_bed_majority_includes_watered_buds(ids, kind, ordinary, hybrid, unknown):
    plants, variants = water.flower_catalog({
        "flowers": {"rows": [
            {"plant": 1, "flower": 20, "product": 20, "bud": 2},
            {"plant": 3, "flower": 21, "product": 21},
            {"plant": 4, "flower": 22, "product": 22, "bud": 5},
            {"plant": 6, "product": 23},
        ]},
        "items": {"rows": [
            {"id": 1}, {"id": 3, "tags13": "变异黄"},
            {"id": 4, "tags13": "变异红,杂交花"}, {"id": 6},
        ]},
    })
    assert plants == {1, 3, 4}
    flowers = {(i, i, 0): (ident, int(ident in (2, 5))) for i, ident in enumerate(ids)}
    flowers[(0, 0, 1)] = (4, 0)
    bed, = water.beds(flowers)
    assert water.classify_bed(bed, flowers, variants) == dict(
        bedType=kind, ordinary=ordinary, hybrid=hybrid, unknown=unknown)
