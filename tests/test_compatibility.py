import shutil

import pytest
import ufoLib2
from fontTools import designspaceLib

from fontmake.__main__ import main
from fontmake.compatibility import CompatibilityChecker
from fontmake.errors import FontmakeError


def test_compatibility_checker(data_dir, caplog):
    designspace = designspaceLib.DesignSpaceDocument.fromfile(
        data_dir / "IncompatibleSans" / "IncompatibleSans.designspace"
    )
    designspace.loadSourceFonts(opener=ufoLib2.objects.Font.open)

    CompatibilityChecker([s.font for s in designspace.sources]).check()
    assert "differing number of contours in glyph A" in caplog.text
    assert "Incompatible Sans Regular had: 2" in caplog.text

    assert "differing number of points in glyph B, contour 0" in caplog.text

    assert "differing anchors in glyph A" in caplog.text
    assert 'Incompatible Sans Bold had: "foo"' in caplog.text

    assert "Fonts had differing number of components in glyph C" in caplog.text

    assert (
        "Fonts had differing point type in glyph D, contour 0, point 10" in caplog.text
    )

    assert "differing number of contours in glyph space" in caplog.text
    assert "differing number of contours in glyph E" not in caplog.text


def test_compatibility_cli(data_dir, caplog):
    ds = str(data_dir / "IncompatibleSans" / "IncompatibleSans.designspace")
    with pytest.raises(SystemExit):
        main(["-o", "variable", "-m", ds])

    main(["-o", "ttf", "-m", ds])

    with pytest.raises(SystemExit):
        main(["--check-compatibility", "-o", "ttf", "-m", ds])

    # We stopped things before they got to the cu2qu level
    assert "cu2qu.ufo" not in caplog.text

    with pytest.raises(SystemExit):
        main(["--no-check-compatibility", "-o", "variable", "-m", ds])

    # Things got to the cu2qu level (i.e. compatibility checker did not run)
    assert "cu2qu.ufo" in caplog.text


def test_compatibility_fewer_than_two_sources():
    # a single (or zero) source has nothing to interpolate, so the checker must
    # not blow up indexing a (possibly missing) default source.
    # https://github.com/googlefonts/fontmake/issues/1166
    assert CompatibilityChecker([], default_source_idx=None).check()
    assert CompatibilityChecker([object()], default_source_idx=None).check()


def test_compatibility_no_default_source_raises(data_dir):
    # Two or more interpolatable sources with no default source is a hard error:
    # the checker pre-empts the failure varLib would raise later, rather than
    # silently comparing against an arbitrary source.
    # https://github.com/googlefonts/fontmake/issues/1166
    designspace = designspaceLib.DesignSpaceDocument.fromfile(
        data_dir / "IncompatibleSans" / "IncompatibleSans.designspace"
    )
    designspace.loadSourceFonts(opener=ufoLib2.objects.Font.open)
    fonts = [s.font for s in designspace.sources]
    with pytest.raises(FontmakeError, match="no source found at the default"):
        CompatibilityChecker(fonts, default_source_idx=None).check()


def test_no_default_source_static_build(data_dir, tmp_path):
    # The fixture's only source sits at Weight=700 while the axis default is 400,
    # so DesignSpaceDocument.findDefault() returns None. A static build must not
    # raise "Default source not found!".
    # https://github.com/googlefonts/fontmake/issues/1166
    ds = str(data_dir / "NoDefaultSource" / "NoDefaultSource.designspace")
    main(["-o", "ttf", "-m", ds, "--output-dir", str(tmp_path)])
    assert (tmp_path / "IncompatibleSans-Regular.ttf").exists()

    # an explicit compatibility check on the single source is a no-op, not a crash
    main(
        ["--check-compatibility", "-o", "ttf", "-m", ds, "--output-dir", str(tmp_path)]
    )


@pytest.fixture
def mutator_sans_fonts(data_dir):
    designspace = designspaceLib.DesignSpaceDocument.fromfile(
        data_dir / "MutatorSans" / "MutatorSans.designspace"
    )
    designspace.loadSourceFonts(opener=ufoLib2.objects.Font.open)
    return [s.font for s in designspace.sources]


def _rotate_contour(contour, n):
    points = list(contour)
    contour.points[:] = points[n:] + points[:n]


def test_compatibility_start_point_rotation(mutator_sans_fonts, caplog):
    # A closed contour's point list is a cycle with no canonical first entry.
    # Beginning one master's list with the off-curve points that close another's
    # draws the same contour from the same node and compiles to the same point
    # sequence, so it must not be reported.
    contour = mutator_sans_fonts[1]["O"][0]
    assert [p.type for p in contour][-2:] == [None, None]
    _rotate_contour(contour, -2)
    assert [p.type for p in contour][:3] == [None, None, "curve"]

    assert CompatibilityChecker(mutator_sans_fonts).check()
    assert "glyph O" not in caplog.text


def test_compatibility_start_point_rotation_raw_order(mutator_sans_fonts, caplog):
    # ... unless the caller says the raw point order is what gets interpolated,
    # in which case the same rotation is a real incompatibility, reported by
    # glif point index.
    contour = mutator_sans_fonts[1]["O"][0]
    _rotate_contour(contour, -2)

    checker = CompatibilityChecker(mutator_sans_fonts, normalize_start_points=False)
    assert not checker.check()
    assert "differing point type in glyph O, contour 0, point 0:" in caplog.text
    assert "counting from" not in caplog.text


def test_compatibility_different_start_node(mutator_sans_fonts, caplog):
    # Starting at a different on-curve node is a genuine incompatibility;
    # normalizing the rotation must not hide it.
    contour = mutator_sans_fonts[1]["O"][0]
    assert [p.type for p in contour][:2] == ["curve", "line"]
    _rotate_contour(contour, 1)

    assert not CompatibilityChecker(mutator_sans_fonts).check()
    assert (
        "differing point type in glyph O, contour 0, "
        "point 0 (counting from the first on-curve point)" in caplog.text
    )


def test_compatibility_start_point_rotation_cli(data_dir, tmp_path, caplog):
    # Whether the checker normalizes start points follows what the compiler
    # will do to them.
    shutil.copytree(data_dir / "MutatorSansLite", tmp_path / "sources")
    ufo_path = tmp_path / "sources" / "MutatorSansBoldWide.ufo"
    font = ufoLib2.Font.open(ufo_path)
    contour = font["S"][0]
    assert [p.type for p in contour][-2:] == [None, None]
    _rotate_contour(contour, -2)
    font.save(ufo_path, overwrite=True)
    ds = str(tmp_path / "sources" / "MutatorSans_v5_implicit_one_vf.designspace")
    args = ["-m", ds, "--output-dir", str(tmp_path)]

    # By default cu2qu redraws every glyph, rotating it to the first on-curve
    # point, so the glif start point doesn't matter.
    main(args + ["-o", "variable"])
    assert list(tmp_path.glob("*.ttf"))

    # Static builds interpolate through fontMath, which rotates the same way,
    # whatever the TrueType options.
    main(args + ["-o", "ttf", "--check-compatibility", "--keep-direction"])
    assert "glyph S" not in caplog.text

    # But for interpolatable glyf built without cu2qu redrawing the glyphs the
    # raw point order is what gets interpolated, so it is checked as is.
    with pytest.raises(SystemExit, match="Compatibility check failed"):
        main(
            args + ["-o", "variable", "--keep-direction", "--ttf-curves", "keep-cubic"]
        )
    assert "differing point type in glyph S, contour 0, point 0:" in caplog.text


def test_normalize_start_point():
    def contour(*types):
        return ufoLib2.objects.Contour(
            points=[ufoLib2.objects.Point(0, 0, type=t) for t in types]
        )

    def normalized(*types):
        return [
            p.type for p in CompatibilityChecker.normalize_start_point(contour(*types))
        ]

    # a closed contour is rotated to start on its first on-curve point
    assert normalized("line", None, None) == ["line", None, None]
    assert normalized(None, None, "line") == ["line", None, None]
    # open contours, all-off-curve (quadratic) contours and empty contours are
    # not rotated: there is nothing to rotate to
    assert normalized("move", "line") == ["move", "line"]
    assert normalized(None, None, None) == [None, None, None]
    assert normalized() == []


def test_compatibility_opentype_categories_absent(mutator_sans_fonts):
    assert all("public.openTypeCategories" not in f.lib for f in mutator_sans_fonts)
    assert CompatibilityChecker(mutator_sans_fonts).check()


def test_compatibility_opentype_categories_matching(mutator_sans_fonts):
    categories = {"A": "base", "B": "base"}
    for font in mutator_sans_fonts:
        font.lib["public.openTypeCategories"] = dict(categories)
    assert CompatibilityChecker(mutator_sans_fonts).check()


def test_compatibility_opentype_categories_missing_in_some(mutator_sans_fonts, caplog):
    mutator_sans_fonts[0].lib["public.openTypeCategories"] = {"A": "base"}
    assert not CompatibilityChecker(mutator_sans_fonts).check()
    assert "differing presence in public.openTypeCategories" in caplog.text


def test_compatibility_opentype_categories_differing_value(mutator_sans_fonts, caplog):
    for font in mutator_sans_fonts:
        font.lib["public.openTypeCategories"] = {"A": "base"}
    mutator_sans_fonts[1].lib["public.openTypeCategories"]["A"] = "mark"
    assert not CompatibilityChecker(mutator_sans_fonts).check()
    assert "differing OpenType category in public.openTypeCategories, glyph A" in (
        caplog.text
    )


def test_compatibility_opentype_categories_missing_glyph(mutator_sans_fonts, caplog):
    for font in mutator_sans_fonts:
        font.lib["public.openTypeCategories"] = {"A": "base"}
    mutator_sans_fonts[1].lib["public.openTypeCategories"]["B"] = "mark"
    assert not CompatibilityChecker(mutator_sans_fonts).check()
    assert "differing OpenType category in public.openTypeCategories, glyph B" in (
        caplog.text
    )
    assert "None" in caplog.text


def test_compatibility_opentype_categories_skip_export(mutator_sans_fonts):
    for font in mutator_sans_fonts:
        font.lib["public.openTypeCategories"] = {"A": "base", "skipme": "base"}
    mutator_sans_fonts[0].lib["public.skipExportGlyphs"] = ["skipme"]
    mutator_sans_fonts[1].lib["public.openTypeCategories"]["skipme"] = "mark"
    assert CompatibilityChecker(mutator_sans_fonts).check()


def test_compatibility_opentype_categories_glyph_not_in_font(mutator_sans_fonts):
    for font in mutator_sans_fonts:
        assert "removed" not in font
        font.lib["public.openTypeCategories"] = {"A": "base"}
    mutator_sans_fonts[1].lib["public.openTypeCategories"]["removed"] = "mark"
    assert CompatibilityChecker(mutator_sans_fonts).check()


@pytest.mark.parametrize("empty", [False, True])
def test_compatibility_opentype_categories_sparse_glyph(mutator_sans_fonts, empty):
    for font in mutator_sans_fonts:
        font.lib["public.openTypeCategories"] = {"S": "base"}
    sparse = mutator_sans_fonts[1]
    del sparse["S"]
    if empty:
        sparse.newGlyph("S")
    del sparse.lib["public.openTypeCategories"]["S"]
    assert CompatibilityChecker(mutator_sans_fonts).check()
