"""Synthetic only. A pair may agree and still have no valid original extraction."""
import pytest
from server.comsol_checkpoint import differences,read_values


def sample(tmp_path,**changes):
    facts=dict(solver="s1",component="c",geometry="g",mesh="mesh",vector="a",
               dofs="3",coordinates="b",quality="volcircum",entities_tet="{1=3}",
               connectivity_tet="c")
    items={"fact."+k:v for k,v in facts.items()}
    items.update({"recipe.Q":1.0,"recipe.mesh_element_count":3,"recipe.mesh_min_quality":0.2,
                  "volume.mesh_element_count":3,"volume.mesh_cells_tet":3,"volume.mesh_min_quality":0.2})
    items.update(changes)
    p=tmp_path/"fixture.tsv"
    p.write_text("".join(f"{k}\t{v}\n" for k,v in items.items() if v is not None))
    return read_values(p)


@pytest.mark.parametrize("field,value",[
    ("fact.vector","different"),("fact.entities_tet","{2=3}"),("fact.mesh","mesh2"),
    ("fact.coordinates","other"),("fact.connectivity_tet","new"),("fact.quality","skewness"),
    ("recipe.Q",1.000000001),("recipe.mesh_element_count",2),("volume.mesh_min_quality",.201),
])
def test_changed_values_are_visible(tmp_path,field,value):
    a=sample(tmp_path)
    assert differences(a,sample(tmp_path,**{field:value}))=={field:[a[field],value]}
    assert not differences(a,sample(tmp_path,**{"recipe.Q":1.00000000001}))


@pytest.mark.parametrize("field,value",[
    ("fact.vector",None),("volume.mesh_cells_tet",2),("fact.entities_tet",None),
    ("recipe.Q",float("nan")),("recipe.Q",None),("volume.mesh_min_quality",None),
])
def test_incomplete_readback_rejected(tmp_path,field,value):
    with pytest.raises(ValueError):
        sample(tmp_path,**{field:value})
