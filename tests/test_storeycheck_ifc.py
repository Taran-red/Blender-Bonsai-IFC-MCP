"""The check of a new storey: from the old model it works out what has to be where, and names what isn't.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_moves_ifc.py; skipped otherwise.
"""
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402

from test_movecheck_ifc import push  # noqa: E402
from test_moves_ifc import house, named  # noqa: E402
from test_storeys_ifc import add, front_door  # noqa: E402
import storeycheck  # noqa: E402


def said(spoil=None, name="First", make_first=None, **options):
    ifc, make = house(**options)
    if make_first:
        make_first(make)
    old = storeycheck.read(ifc)
    storey, made = add(ifc, name)
    if spoil:
        spoil(ifc)
    return storeycheck.compare(old, storeycheck.read(ifc), {"storey": storey.GlobalId, "copies": made["pairs"], "left": [x["guid"] for x in made["left_out"]]})


@pytest.mark.parametrize("options", [{}, {"storeys": 2}, {"storeys": 2, "roof": "hip"}, {"roof": None}, {"make_first": front_door}, {"version": "IFC2X3"}, {"prefix": None}])
def test_a_good_storey_passes(options):
    found = said(name="Top", **options)
    assert not found["problems"] and found["by"] == pytest.approx(3000)


def drop(ifc, name):
    api.root.remove_product(ifc, product=named(ifc, name))


def level(ifc, name, by):
    st = named(ifc, name)
    st.Elevation += by


@pytest.mark.parametrize("spoil,words", [
    (lambda i: push("gnorth First", [12, 0, 0])(i), "gnorth isn't copied"), (lambda i: push("window First", [30, 0, 0])(i), "window isn't copied"),
    (lambda i: drop(i, "part First"), "part isn't copied"), (lambda i: drop(i, "living First"), "living isn't copied"),
    (lambda i: push("gwest", [0, 0, 15])(i), "gwest"), (lambda i: level(i, "First", 100), "Elevation"),
    (lambda i: api.spatial.assign_container(i, relating_structure=named(i, "Ground"), products=[named(i, "geast First")]), "geast First belongs to 'Ground'")])
def test_what_is_wrong_is_named(spoil, words):
    problems = said(spoil)["problems"]
    assert any(words in p for p in problems), problems


def test_a_roof_that_stayed_or_went_too_far_is_named():
    part = lambda i: next(e for e in i.by_type("IfcSlab") if ue.get_predefined_type(e) == "ROOF").Name  # noqa: E731
    problems = said(lambda i: push(part(i), [0, 0, -3000])(i))["problems"]
    assert any("stayed where it was" in p for p in problems), problems
    problems = said(lambda i: push(part(i), [0, 0, 20])(i))["problems"]
    assert any("20 mm" in p for p in problems), problems


def test_a_storey_at_the_wrong_height_is_named():
    """Everything consistently 100 mm too high: only the joint between walls and floor gives it away."""
    ifc, _ = house(storeys=2)
    old = storeycheck.read(ifc)
    import storeys
    from common import Resolver
    made, was = {}, storeys.NewStorey.sort
    storeys.NewStorey.sort = lambda self: (setattr(self, "by", self.by + 100), was(self))[1]
    try:
        storey = storeys.add_storey(ifc, Resolver(ifc, {}, {}), None, {"name": "Second"}, made)
    finally:
        storeys.NewStorey.sort = was
    problems = storeycheck.compare(old, storeycheck.read(ifc), {"storey": storey.GlobalId, "copies": made["pairs"], "left": []})["problems"]
    assert any("3100 mm above" in p and "3000" in p for p in problems), problems


def test_a_front_door_up_there_is_named_and_so_is_an_inner_door_left_out():
    def upstairs(make):
        front_door(make)
    ifc, make = house()
    upstairs(make)
    old = storeycheck.read(ifc)
    import storeys
    was = storeys.NewStorey.leads_outside
    for wrong, words in ((lambda *a: False, "front First leads outside"), (lambda *a: True, "door isn't copied")):
        storeys.NewStorey.leads_outside = wrong
        try:
            ifc, make = house()
            upstairs(make)
            old = storeycheck.read(ifc)
            storey, made = add(ifc, "First")
        finally:
            storeys.NewStorey.leads_outside = was
        found = storeycheck.compare(old, storeycheck.read(ifc), {"storey": storey.GlobalId, "copies": made["pairs"], "left": [x["guid"] for x in made["left_out"]]})
        assert any(words in p for p in found["problems"]), found["problems"]


def test_it_says_when_no_stair_leads_up():
    assert any("no stair" in w for w in said()["warnings"])
