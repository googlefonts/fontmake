import logging

from fontmake.errors import FontmakeError

logger = logging.getLogger(__name__)

OPENTYPE_CATEGORIES_KEY = "public.openTypeCategories"


class Context:
    def __init__(self, checker, newcontext):
        self.checker = checker
        self.newcontext = newcontext

    def __enter__(self):
        self.checker.context.append(self.newcontext)

    def __exit__(self, type, value, traceback):
        self.checker.context.pop()


class CompatibilityChecker:
    def __init__(self, fonts, default_source_idx=0, normalize_start_points=True):
        self.errors = []
        self.context = []
        self.okay = True
        self.fonts = fonts
        # Defaults to the first source for backwards compatibility. Callers pass
        # None to signal the designspace has no source at the default location,
        # which check() rejects when there are two or more sources to interpolate.
        self.default_source_idx = default_source_idx
        # Rotate closed contours to their first on-curve point before comparing,
        # as the point pen does; False compares raw point indices instead.
        self.normalize_start_points = normalize_start_points

    @staticmethod
    def glyph_is_empty(glyph):
        return (
            len(glyph) == 0 and len(glyph.components) == 0 and len(glyph.anchors) == 0
        )

    def check(self):
        if len(self.fonts) < 2:
            # fewer than two sources: nothing to interpolate, nothing to check
            return self.okay
        if self.default_source_idx is None:
            # With two or more interpolatable sources we need a default to check
            # (and later interpolate) against. If the designspace has no source
            # at the default location, fail now with a clear message instead of
            # later in varLib. https://github.com/googlefonts/fontmake/issues/1166
            raise FontmakeError(
                "Can't check compatibility: no source found at the default "
                "location of the designspace",
                None,
            )
        default = self.fonts[self.default_source_idx]
        skip_export_glyphs = set(default.lib.get("public.skipExportGlyphs", ()))
        self.check_opentype_categories(default, skip_export_glyphs)
        for glyph in default.keys():
            if glyph in skip_export_glyphs:
                continue
            self.current_fonts = [font for font in self.fonts if glyph in font]
            glyphs = [font[glyph] for font in self.current_fonts]
            default_is_empty = self.glyph_is_empty(default[glyph])
            with Context(self, f"glyph {glyph}"):
                self.check_glyph(glyphs, default_is_empty)
        return self.okay

    def check_opentype_categories(self, default, skip_export_glyphs=()):
        if not any(OPENTYPE_CATEGORIES_KEY in font.lib for font in self.fonts):
            return
        self.current_fonts = self.fonts
        with Context(self, OPENTYPE_CATEGORIES_KEY):
            if not self.ensure_all_same(
                lambda font: (
                    "present" if OPENTYPE_CATEGORIES_KEY in font.lib else "missing"
                ),
                self.fonts,
                "presence",
            ):
                return
            all_glyphs = sorted(
                set().union(*(font.lib[OPENTYPE_CATEGORIES_KEY] for font in self.fonts))
            )
            for glyph in all_glyphs:
                # Entries for glyphs that are not in the font have no effect
                if glyph in skip_export_glyphs or glyph not in default:
                    continue
                # Like in check_glyph, a source can leave out a glyph or keep it empty
                default_is_empty = self.glyph_is_empty(default[glyph])
                self.current_fonts = [
                    font
                    for font in self.fonts
                    if glyph in font
                    and (default_is_empty or not self.glyph_is_empty(font[glyph]))
                ]
                with Context(self, f"glyph {glyph}"):
                    self.ensure_all_same(
                        lambda font: font.lib[OPENTYPE_CATEGORIES_KEY].get(glyph),
                        self.current_fonts,
                        "OpenType category",
                    )

    def check_glyph(self, glyphs, default_is_empty=False):
        if not default_is_empty:
            # when the default glyph is NOT empty, skip non-default empty glyphs, so
            # they will be treated as 'sparse' (as if not present)
            glyphs = [g for g in glyphs if not self.glyph_is_empty(g)]

        if self.ensure_all_same(len, glyphs, "number of contours"):
            for ix, contours in enumerate(zip(*glyphs)):
                with Context(self, f"contour {ix}"):
                    self.check_contours(contours)

        anchors = [g.anchors for g in glyphs]
        self.ensure_all_same(
            lambda anchors: '"' + (", ".join(sorted(a.name for a in anchors))) + '"',
            anchors,
            "anchors",
        )
        # Context for contextual anchors
        libs = [g.lib for g in glyphs]
        for each_anchors in zip(*anchors):
            if each_anchors[0].name[0] == "*":
                objectlibs = [
                    libs[font_ix]
                    .get("public.objectLibs", {})
                    .get(anchor.identifier, {})
                    for font_ix, anchor in enumerate(each_anchors)
                ]
                with Context(self, f"anchor {each_anchors[0].name}"):
                    self.ensure_all_same(
                        lambda lib: lib.get("GPOS_Context", "None").strip(),
                        objectlibs,
                        "GPOS context",
                    )

        components = [g.components for g in glyphs]
        if self.ensure_all_same(len, components, "number of components"):
            for ix, component in enumerate(zip(*components)):
                with Context(self, f"component {ix}"):
                    self.ensure_all_same(lambda c: c.baseGlyph, component, "base glyph")

    @staticmethod
    def normalize_start_point(contour):
        """Rotate a closed contour's points to start on its first on-curve point.

        fontTools' point pen rotates contours the same way (ending on that point
        rather than starting on it) before anything interpolates them, so masters
        that differ only by such a rotation compile to the same point sequence:
        https://github.com/fonttools/fonttools/blob/82cd560fd9/Lib/fontTools/pens/pointPen.py#L186-L188
        """
        points = list(contour)
        if not points or points[0].type == "move":
            # An open contour starts where it says it starts.
            return points
        for i, point in enumerate(points):
            if point.type is not None:
                return points[i:] + points[:i]
        # A closed contour with no on-curve point at all (the TrueType
        # quadratic special case) has nothing to rotate to.
        return points

    def check_contours(self, contours):
        if self.normalize_start_points:
            contours = [self.normalize_start_point(c) for c in contours]
            point_label = "point {} (counting from the first on-curve point)"
        else:
            point_label = "point {}"
        if not self.ensure_all_same(len, contours, "number of points"):
            return
        for ix, point in enumerate(zip(*contours)):
            with Context(self, point_label.format(ix)):
                self.ensure_all_same(lambda x: x.type, point, "point type")

    def ensure_all_same(self, func, objs, what):
        values = {}
        context = ", ".join(self.context)
        for obj, font in zip(objs, self.current_fonts):
            values.setdefault(func(obj), []).append(self._name_for(font))
        if len(values) < 2:
            logger.debug(f"All fonts had same {what} in {context}")
            return True
        report = f"\nFonts had differing {what} in {context}:\n"
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        for value, fonts in values.items():
            if debug_enabled or len(fonts) <= 6:
                key = ", ".join(fonts)
            else:
                key = f"{len(fonts)} fonts"
            if len(str(value)) > 20:
                value = "\n    " + str(value)
            report += f" * {key} had: {value}\n"
        logger.error(report)
        self.okay = False
        return False

    def _name_for(self, font):
        names = list(filter(None, [font.info.familyName, font.info.styleName]))
        return " ".join(names)
