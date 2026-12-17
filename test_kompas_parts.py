"""Verify the library's API5 interactions using strict COM substitutes."""

import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch


PACKAGE = Path(__file__).resolve().parent
from build_parts import build_parts
from kompas_parts import BoltDimensions, BracketDimensions, KompasParts


FAKE_MODEL = b"TEST FIXTURE. THIS IS NOT A KOMPAS MODEL."


def make_kompas():
    calls = Mock()
    interfaces = {
        "application": ["Document3D"],
        "document": ["Create", "GetPart", "SaveAs", "close"],
        "part": ["NewEntity", "GetDefaultEntity", "BodyCollection"],
        "bodies": ["GetCount"],
        "sketch": ["GetDefinition", "Create"],
        "profile": ["SetPlane", "BeginEdit", "EndEdit"],
        "drawing": ["ksLineSeg"],
        "extrusion": ["GetDefinition", "Create"],
        "definition": ["directionType", "SetSketch", "SetSideParam", "SetThinParam"],
    }
    interfaces.update({
        "shaft_sketch": interfaces["sketch"],
        "shaft_profile": interfaces["profile"],
        "shaft_drawing": ["ksCircle"],
        "boss": interfaces["extrusion"],
        "boss_definition": interfaces["definition"],
    })
    objects = SimpleNamespace(calls=calls)
    for name, members in interfaces.items():
        proxy = Mock(spec_set=members)
        calls.attach_mock(proxy, name)
        setattr(objects, name, proxy)

    constants = SimpleNamespace(
        pTop_Part=-1, o3d_sketch=5, o3d_planeXOY=1,
        o3d_baseExtrusion=24, o3d_bossExtrusion=25, dtNormal=0, etBlind=0,
    )
    plane = object()
    objects.plane = plane
    objects.application.Document3D.return_value = objects.document
    objects.document.Create.return_value = True
    objects.document.GetPart.return_value = objects.part
    objects.document.close.return_value = True
    entities = {
        constants.o3d_sketch: iter((objects.sketch, objects.shaft_sketch)),
        constants.o3d_baseExtrusion: objects.extrusion,
        constants.o3d_bossExtrusion: objects.boss,
    }

    def new_entity(kind):
        entity = entities[kind]
        return next(entity) if kind == constants.o3d_sketch else entity

    objects.part.NewEntity.side_effect = new_entity
    objects.part.GetDefaultEntity.return_value = plane
    objects.part.BodyCollection.return_value = objects.bodies
    objects.bodies.GetCount.return_value = 1
    objects.sketch.GetDefinition.return_value = objects.profile
    objects.sketch.Create.return_value = True
    objects.profile.SetPlane.return_value = True
    objects.profile.BeginEdit.return_value = objects.drawing
    objects.profile.EndEdit.return_value = True
    objects.drawing.ksLineSeg.return_value = 132
    objects.extrusion.GetDefinition.return_value = objects.definition
    objects.extrusion.Create.return_value = True
    objects.definition.SetSketch.return_value = True
    objects.definition.SetSideParam.return_value = True
    objects.definition.SetThinParam.return_value = True
    objects.shaft_sketch.GetDefinition.return_value = objects.shaft_profile
    objects.shaft_sketch.Create.return_value = True
    objects.shaft_profile.SetPlane.return_value = True
    objects.shaft_profile.BeginEdit.return_value = objects.shaft_drawing
    objects.shaft_profile.EndEdit.return_value = True
    objects.shaft_drawing.ksCircle.return_value = 133
    objects.boss.GetDefinition.return_value = objects.boss_definition
    objects.boss.Create.return_value = True
    objects.boss_definition.SetSketch.return_value = True
    objects.boss_definition.SetSideParam.return_value = True
    objects.boss_definition.SetThinParam.return_value = True

    def save(filename):
        Path(filename).write_bytes(FAKE_MODEL)
        return True

    objects.document.SaveAs.side_effect = save
    api = SimpleNamespace(
        ksDocument3D=lambda value: value,
        ksPart=lambda value: value,
        ksEntity=lambda value: value,
        ksSketchDefinition=lambda value: value,
        ksDocument2D=lambda value: value,
        ksBaseExtrusionDefinition=lambda value: value,
        ksBossExtrusionDefinition=lambda value: value,
        ksBodyCollection=lambda value: value,
    )
    objects.library = KompasParts(objects.application, api, constants)
    return objects


class KompasPartsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="kompas-api-test-")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name) / "результат с пробелами" / "деталь.m3d"
        self.cad = make_kompas()

    def assert_profile_and_extrusion(self, depth, expected_geometry):
        calls = self.cad.calls.mock_calls
        start = calls.index(call.profile.BeginEdit())
        end = calls.index(call.profile.EndEdit())
        self.assertEqual(calls[: start + 1], [
            call.application.Document3D(),
            call.document.Create(False, True),
            call.document.GetPart(-1),
            call.part.NewEntity(5),
            call.sketch.GetDefinition(),
            call.part.GetDefaultEntity(1),
            call.profile.SetPlane(self.cad.plane),
            call.sketch.Create(),
            call.profile.BeginEdit(),
        ])
        self.assertEqual(calls[start + 1 : end], expected_geometry)
        self.assertEqual(calls[end : end + 7], [
            call.profile.EndEdit(),
            call.part.NewEntity(24),
            call.extrusion.GetDefinition(),
            call.definition.SetSketch(self.cad.sketch),
            call.definition.SetSideParam(True, 0, depth, 0.0, False),
            call.definition.SetThinParam(False, 0, 0.0, 0.0),
            call.extrusion.Create(),
        ])
        self.assertEqual(self.cad.definition.directionType, 0)
        self.assertEqual(calls[end + 7][0], "document.SaveAs")
        self.assertEqual(calls[end + 8 :], [call.document.close()])
        self.assertEqual(self.target.read_bytes(), FAKE_MODEL)

    def assert_bracket_profile(self, leg_x, leg_y, wall, depth):
        self.assert_profile_and_extrusion(depth, [
            call.drawing.ksLineSeg(0, 0, leg_x, 0, 1),
            call.drawing.ksLineSeg(leg_x, 0, leg_x, wall, 1),
            call.drawing.ksLineSeg(leg_x, wall, wall, wall, 1),
            call.drawing.ksLineSeg(wall, wall, wall, leg_y, 1),
            call.drawing.ksLineSeg(wall, leg_y, 0, leg_y, 1),
            call.drawing.ksLineSeg(0, leg_y, 0, 0, 1),
        ])

    def test_default_bracket_has_one_closed_l_outline(self):
        self.assertEqual(self.cad.library.create_bracket(self.target), self.target)
        self.assert_bracket_profile(40, 30, 5, 25)

    def test_custom_bracket_updates_both_legs_wall_and_depth(self):
        self.cad.library.create_bracket(
            self.target, leg_x=54.5, leg_y=24.75, wall=7.5, depth=10.25,
        )
        self.assert_bracket_profile(54.5, 24.75, 7.5, 10.25)

    def assert_bolt_profile(self, shank_diameter, shank_length, head_across_flats, head_height):
        calls = self.cad.calls.mock_calls
        start = calls.index(call.profile.BeginEdit())
        end = calls.index(call.profile.EndEdit())
        self.assertEqual(calls[: start + 1], [
            call.application.Document3D(),
            call.document.Create(False, True),
            call.document.GetPart(-1),
            call.part.NewEntity(5),
            call.sketch.GetDefinition(),
            call.part.GetDefaultEntity(1),
            call.profile.SetPlane(self.cad.plane),
            call.sketch.Create(),
            call.profile.BeginEdit(),
        ])
        edges = calls[start + 1 : end]
        self.assertEqual(len(edges), 6)
        vertices = [edge.args[:2] for edge in edges]
        for index, edge in enumerate(edges):
            self.assertEqual(edge[0], "drawing.ksLineSeg")
            self.assertEqual(edge.args[-1], 1)
            x1, y1 = vertices[index]
            x2, y2 = vertices[(index + 1) % 6]
            self.assertEqual(edge.args[2:4], (x2, y2))
            self.assertAlmostEqual(math.hypot(x1, y1), head_across_flats / math.sqrt(3))
            self.assertAlmostEqual(math.hypot(x2 - x1, y2 - y1), head_across_flats / math.sqrt(3))
            self.assertAlmostEqual(math.hypot((x1 + x2) / 2, (y1 + y2) / 2), head_across_flats / 2)
            self.assertGreater(x1 * y2 - x2 * y1, 0, "Hexagon edges must run counterclockwise")

        self.assertEqual(calls[end:-2], [
            call.profile.EndEdit(),
            call.part.NewEntity(24),
            call.extrusion.GetDefinition(),
            call.definition.SetSketch(self.cad.sketch),
            call.definition.SetSideParam(True, 0, head_height, 0.0, False),
            call.definition.SetThinParam(False, 0, 0.0, 0.0),
            call.extrusion.Create(),
            call.part.NewEntity(5),
            call.shaft_sketch.GetDefinition(),
            call.part.GetDefaultEntity(1),
            call.shaft_profile.SetPlane(self.cad.plane),
            call.shaft_sketch.Create(),
            call.shaft_profile.BeginEdit(),
            call.shaft_drawing.ksCircle(0, 0, shank_diameter / 2, 1),
            call.shaft_profile.EndEdit(),
            call.part.NewEntity(25),
            call.boss.GetDefinition(),
            call.boss_definition.SetSketch(self.cad.shaft_sketch),
            call.boss_definition.SetSideParam(True, 0, shank_length + head_height, 0.0, False),
            call.boss_definition.SetThinParam(False, 0, 0.0, 0.0),
            call.boss.Create(),
            call.part.BodyCollection(),
            call.bodies.GetCount(),
        ])
        self.assertEqual(self.cad.definition.directionType, 0)
        self.assertEqual(self.cad.boss_definition.directionType, 0)
        self.assertEqual(calls[-2][0], "document.SaveAs")
        self.assertEqual(calls[-1], call.document.close())
        self.assertEqual(self.target.read_bytes(), FAKE_MODEL)

    def test_default_bolt_joins_cylinder_to_hexagonal_head(self):
        self.assertEqual(self.cad.library.create_bolt(self.target), self.target)
        self.assert_bolt_profile(8, 30, 13, 5)

    def test_custom_bolt_updates_shank_diameter_head_size_and_both_depths(self):
        self.cad.library.create_bolt(
            self.target, shank_diameter=10.5, shank_length=32.5,
            head_across_flats=17.5, head_height=6.25,
        )
        self.assert_bolt_profile(10.5, 32.5, 17.5, 6.25)

    def test_mathematical_default_volumes_for_cli_check(self):
        self.assertAlmostEqual(BracketDimensions().volume_mm3, 8125)
        self.assertAlmostEqual(BoltDimensions().volume_mm3, 422.5 * math.sqrt(3) + 480 * math.pi)

    def test_invalid_dimension_types_and_values_are_rejected_before_com(self):
        for invalid in (False, "30", None, math.inf, math.nan, 0, -1):
            for method_name, dimension in (
                ("create_bracket", "leg_x"),
                ("create_bracket", "leg_y"),
                ("create_bracket", "wall"),
                ("create_bracket", "depth"),
                ("create_bolt", "shank_diameter"),
                ("create_bolt", "shank_length"),
                ("create_bolt", "head_across_flats"),
                ("create_bolt", "head_height"),
            ):
                method = getattr(self.cad.library, method_name)
                with self.subTest(method=method_name, dimension=dimension, invalid=invalid):
                    with self.assertRaises((ValueError, TypeError)):
                        method(self.target, **{dimension: invalid})
        self.cad.application.Document3D.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_bracket_wall_cannot_fill_entire_leg(self):
        for dimensions in ({"leg_x": 5}, {"leg_y": 4}, {"wall": 30}):
            with self.subTest(dimensions=dimensions), self.assertRaises(ValueError):
                self.cad.library.create_bracket(self.target, **dimensions)
        self.cad.application.Document3D.assert_not_called()

    def test_bolt_shank_must_fit_inside_head_across_flats(self):
        for dimensions in ({"shank_diameter": 13}, {"shank_diameter": 14}, {"head_across_flats": 7}):
            with self.subTest(dimensions=dimensions), self.assertRaises(ValueError):
                self.cad.library.create_bolt(self.target, **dimensions)
        self.cad.application.Document3D.assert_not_called()

    def test_wrong_extension_is_rejected_before_com(self):
        with self.assertRaises(ValueError):
            self.cad.library.create_bracket(self.target.with_suffix(".step"))
        self.cad.application.Document3D.assert_not_called()

    def test_existing_m3d_is_preserved_before_com(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"existing user's model")
        for method in (self.cad.library.create_bracket, self.cad.library.create_bolt):
            with self.assertRaises(FileExistsError):
                method(self.target)
        self.assertEqual(self.target.read_bytes(), b"existing user's model")
        self.cad.application.Document3D.assert_not_called()

    def test_drawing_status_error_cleans_up_without_extrusion_or_save(self):
        self.cad.drawing.ksLineSeg.side_effect = [132, 0]
        with self.assertRaises(RuntimeError):
            self.cad.library.create_bracket(self.target)
        self.cad.profile.EndEdit.assert_called_once_with()
        self.cad.extrusion.Create.assert_not_called()
        self.cad.document.SaveAs.assert_not_called()
        self.cad.document.close.assert_called_once_with()
        self.assertFalse(self.target.exists())

    def test_drawing_python_exception_still_ends_editing(self):
        self.cad.shaft_drawing.ksCircle.side_effect = OSError("COM failure")
        with self.assertRaises((OSError, RuntimeError)):
            self.cad.library.create_bolt(self.target)
        self.cad.profile.EndEdit.assert_called_once_with()
        self.cad.shaft_profile.EndEdit.assert_called_once_with()
        self.cad.boss.Create.assert_not_called()
        self.cad.document.SaveAs.assert_not_called()
        self.cad.document.close.assert_called_once_with()

    def test_failed_shank_extrusion_prevents_entire_bolt_from_being_saved(self):
        self.cad.boss.Create.return_value = False
        with self.assertRaises(RuntimeError):
            self.cad.library.create_bolt(self.target)
        self.cad.extrusion.Create.assert_called_once_with()
        self.cad.boss.Create.assert_called_once_with()
        self.cad.document.SaveAs.assert_not_called()
        self.cad.document.close.assert_called_once_with()
        self.assertFalse(self.target.exists())

    def test_bolt_with_separate_head_and_shank_is_not_saved(self):
        self.cad.bodies.GetCount.return_value = 2
        with self.assertRaises(RuntimeError):
            self.cad.library.create_bolt(self.target)
        self.cad.boss.Create.assert_called_once_with()
        self.cad.document.SaveAs.assert_not_called()
        self.cad.document.close.assert_called_once_with()
        self.assertFalse(self.target.exists())

    def test_failed_com_stage_stops_before_save(self):
        for owner, method in (
            ("document", "Create"),
            ("profile", "SetPlane"),
            ("sketch", "Create"),
            ("profile", "BeginEdit"),
            ("profile", "EndEdit"),
            ("definition", "SetSketch"),
            ("definition", "SetSideParam"),
            ("definition", "SetThinParam"),
            ("extrusion", "Create"),
        ):
            cad = make_kompas()
            getattr(getattr(cad, owner), method).return_value = False
            with self.subTest(owner=owner, method=method), self.assertRaises(RuntimeError):
                cad.library.create_bracket(self.target)
            cad.document.SaveAs.assert_not_called()
            self.assertFalse(self.target.exists())

    def test_failed_save_is_reported(self):
        self.cad.document.SaveAs.side_effect = None
        self.cad.document.SaveAs.return_value = False
        with self.assertRaises(RuntimeError):
            self.cad.library.create_bracket(self.target)
        self.assertFalse(self.target.exists())

    def test_successful_save_status_without_file_is_reported(self):
        self.cad.document.SaveAs.side_effect = None
        self.cad.document.SaveAs.return_value = True
        with self.assertRaises(RuntimeError):
            self.cad.library.create_bolt(self.target)
        self.assertFalse(self.target.exists())

    def test_file_appearing_during_a_build_is_preserved(self):
        save_to_staging = self.cad.document.SaveAs.side_effect

        def save_and_fill_target(filename):
            self.assertNotEqual(Path(filename), self.target)
            self.target.write_bytes(b"Another process finished first.")
            return save_to_staging(filename)

        self.cad.document.SaveAs.side_effect = save_and_fill_target
        with self.assertRaises(FileExistsError):
            self.cad.library.create_bracket(self.target)
        self.assertEqual(self.target.read_bytes(), b"Another process finished first.")
        self.cad.document.close.assert_called_once_with()


class BuildScriptTests(unittest.TestCase):
    def test_check_runs_without_com_in_russian_windows_encoding(self):
        run = subprocess.run(
            [sys.executable, PACKAGE / "build_parts.py", "--check"],
            text=True,
            encoding="cp1251",
            env={**os.environ, "PYTHONIOENCODING": "cp1251"},
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("8125.000", run.stdout)
        self.assertIn("2239.756", run.stdout)
        self.assertIn(".m3d", run.stdout)

    def test_full_build_is_published_only_after_both_models_are_saved(self):
        temporary = tempfile.TemporaryDirectory(prefix="kompas-cli-test-")
        self.addCleanup(temporary.cleanup)
        destination = Path(temporary.name) / "results"

        def fake_build(path, **dimensions):
            self.assertFalse(destination.exists())
            path.write_bytes(FAKE_MODEL)
            return path

        library = Mock(spec_set=["create_bracket", "create_bolt"])
        library.create_bracket.side_effect = fake_build
        library.create_bolt.side_effect = fake_build
        with patch.object(KompasParts, "connect", return_value=library) as connect:
            self.assertEqual(build_parts(destination, BracketDimensions(), BoltDimensions()), destination)
        connect.assert_called_once_with()
        self.assertEqual({file.name for file in destination.iterdir()}, {"angle_bracket.m3d", "hex_bolt.m3d"})
        self.assertEqual({file.read_bytes() for file in destination.iterdir()}, {FAKE_MODEL})

    def test_second_model_failure_keeps_output_unpublished(self):
        temporary = tempfile.TemporaryDirectory(prefix="kompas-cli-test-")
        self.addCleanup(temporary.cleanup)
        destination = Path(temporary.name) / "results"
        library = Mock(spec_set=["create_bracket", "create_bolt"])
        library.create_bracket.side_effect = lambda path, **sizes: path.write_bytes(FAKE_MODEL)
        library.create_bolt.side_effect = RuntimeError("Bolt creation failed")
        with patch.object(KompasParts, "connect", return_value=library):
            with self.assertRaises(RuntimeError):
                build_parts(destination, BracketDimensions(), BoltDimensions())
        self.assertFalse(destination.exists())
        self.assertEqual(list(destination.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
