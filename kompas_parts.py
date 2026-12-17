"""Build two separate parametric-size parts with KOMPAS-3D Automation API5."""

from contextlib import suppress
from dataclasses import dataclass
from math import isfinite, pi, sqrt
from numbers import Real
from pathlib import Path
from tempfile import TemporaryDirectory


_API5_TYPELIB = "{0422828C-F174-495E-AC5D-D31014DBBE87}"
_CONSTANTS_TYPELIB = "{2CAF168C-7961-4B90-9DA2-701419BEEFE3}"
_BASIC_LINE_STYLE = 1


class KompasError(RuntimeError):
    """KOMPAS-3D could not complete an Automation operation."""


def _validate_lengths(**values):
    for name, value in values.items():
        if isinstance(value, bool) or not isinstance(value, Real):
            raise ValueError(f"{name}: требуется положительное число в мм")
        try:
            finite = isfinite(value)
        except OverflowError:
            finite = False
        if not finite or value <= 0:
            raise ValueError(f"{name}: требуется конечное число больше нуля")


@dataclass(frozen=True)
class BracketDimensions:
    leg_x: float = 40.0
    leg_y: float = 30.0
    wall: float = 5.0
    depth: float = 25.0

    def __post_init__(self):
        _validate_lengths(
            leg_x=self.leg_x, leg_y=self.leg_y, wall=self.wall, depth=self.depth,
        )
        if self.wall >= min(self.leg_x, self.leg_y):
            raise ValueError("Толщина стенки уголка должна быть меньше обеих полок")

    @property
    def volume_mm3(self):
        area = self.wall * (self.leg_x + self.leg_y - self.wall)
        return area * self.depth


@dataclass(frozen=True)
class BoltDimensions:
    shank_diameter: float = 8.0
    shank_length: float = 30.0
    head_across_flats: float = 13.0
    head_height: float = 5.0

    def __post_init__(self):
        _validate_lengths(
            shank_diameter=self.shank_diameter, shank_length=self.shank_length,
            head_across_flats=self.head_across_flats, head_height=self.head_height,
        )
        if self.shank_diameter >= self.head_across_flats:
            raise ValueError("Диаметр стержня должен быть меньше размера головки под ключ")

    @property
    def volume_mm3(self):
        radius = self.shank_diameter / 2
        head_area = sqrt(3) / 2 * self.head_across_flats * self.head_across_flats
        return head_area * self.head_height + pi * radius * radius * self.shank_length


def _require(result, action):
    if not result:
        raise KompasError(f"КОМПАС-3D не смог выполнить действие «{action}»")
    return result


class KompasLibrary:
    """Create and save part documents using a KOMPAS-3D Automation session."""

    def __init__(self, application, api, constants, *, com_errors=()):
        self._application = application
        self._api = api
        self._constants = constants
        self._com_errors = com_errors

    @classmethod
    def connect(cls):
        """Connect to registered KOMPAS-3D through pywin32 on Windows."""
        try:
            import pythoncom
            from win32com.client import Dispatch, gencache
        except ImportError as error:
            raise KompasError("Для подключения нужен pywin32. Установите requirements.txt") from error

        try:
            dispatch = Dispatch("KOMPAS.Application.5")
            api = gencache.EnsureModule(_API5_TYPELIB, 0, 1, 0)
            constants = gencache.EnsureModule(_CONSTANTS_TYPELIB, 0, 1, 0)
            if api is None or constants is None:
                raise KompasError("Библиотеки типов API5 КОМПАС-3D недоступны")
            interface = dispatch._oleobj_.QueryInterface(
                api.KompasObject.CLSID, pythoncom.IID_IDispatch
            )
            return cls(
                api.KompasObject(interface), api, constants.constants,
                com_errors=(pythoncom.com_error,),
            )
        except pythoncom.com_error as error:
            code = error.hresult & 0xFFFFFFFF
            if code in (0x800401F3, 0x80040154):
                raise KompasError(
                    f"COM API5 КОМПАС-3D не зарегистрирован в Windows (0x{code:08X})"
                ) from error
            raise KompasError(f"Ошибка подключения к КОМПАС-3D (0x{code:08X}): {error.strerror}") from error
        except (OSError, ImportError) as error:
            raise KompasError(f"Подключение к KOMPAS.Application.5 не удалось: {error}") from error

    def create_bracket(self, path, *, leg_x=40.0, leg_y=30.0, wall=5.0, depth=25.0):
        """Extrude a six-segment L-shaped XY profile."""
        dimensions = BracketDimensions(leg_x, leg_y, wall, depth)
        vertices = (
            (0.0, 0.0), (leg_x, 0.0), (leg_x, wall),
            (wall, wall), (wall, leg_y), (0.0, leg_y),
        )
        lines = self._closed_polygon(vertices)

        def build(part):
            sketch = self._draw_sketch(part, lines=lines)
            self._extrude(part, sketch, dimensions.depth)

        return self._build_part(path, build)

    def create_bolt(
        self, path, *, shank_diameter=8.0, shank_length=30.0,
        head_across_flats=13.0, head_height=5.0,
    ):
        """Create a simplified, unthreaded bolt from two extrusion features."""
        dimensions = BoltDimensions(shank_diameter, shank_length, head_across_flats, head_height)
        radius = dimensions.head_across_flats / sqrt(3)
        apothem = dimensions.head_across_flats / 2
        vertices = (
            (radius, 0.0), (radius / 2, apothem), (-radius / 2, apothem),
            (-radius, 0.0), (-radius / 2, -apothem), (radius / 2, -apothem),
        )
        lines = self._closed_polygon(vertices)
        shank = ((0.0, 0.0, dimensions.shank_diameter / 2),)

        def build(part):
            head_sketch = self._draw_sketch(part, lines=lines)
            self._extrude(part, head_sketch, dimensions.head_height)
            shank_sketch = self._draw_sketch(part, circles=shank)
            # Start on the same plane so the shank overlaps and joins the head.
            depth = dimensions.head_height + dimensions.shank_length
            self._extrude(part, shank_sketch, depth, merge=True)
            bodies = self._api.ksBodyCollection(
                _require(part.BodyCollection(), "получить массив тел болта")
            )
            body_count = bodies.GetCount()
            if body_count != 1:
                raise KompasError(
                    f"Головка и стержень болта должны образовать одно тело. Получено: {body_count}"
                )

        return self._build_part(path, build)

    @staticmethod
    def _closed_polygon(vertices):
        return tuple(start + end for start, end in zip(vertices, vertices[1:] + vertices[:1]))

    def _build_part(self, path, build):
        target = Path(path).expanduser().resolve()
        if target.suffix.lower() != ".m3d":
            raise ValueError("Укажите имя детали с расширением .m3d")
        if target.exists():
            raise FileExistsError(f"Файл уже существует: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)

        with TemporaryDirectory(prefix=".kompas-", dir=target.parent) as temp_dir:
            draft = Path(temp_dir) / target.name
            try:
                self._save_document(draft, build)
            except self._com_errors as error:
                raise KompasError(f"Ошибка COM при построении {target.name}: {error}") from error
            if target.exists():
                raise FileExistsError(f"Файл уже существует: {target}")
            draft.rename(target)
        return target

    def _save_document(self, draft, build):
        api = self._api
        document = api.ksDocument3D(
            _require(self._application.Document3D(), "получить интерфейс документа")
        )
        _require(document.Create(False, True), "создать документ детали")
        try:
            part = api.ksPart(
                _require(document.GetPart(self._constants.pTop_Part), "получить деталь")
            )
            build(part)
            _require(document.SaveAs(str(draft)), "сохранить деталь")
            if not draft.is_file() or draft.stat().st_size == 0:
                raise KompasError("КОМПАС-3D не создал непустой файл .m3d")
        except Exception:
            with suppress(Exception):
                document.close()
            raise
        _require(document.close(), "закрыть сохранённую деталь")

    def _draw_sketch(self, part, *, lines=(), circles=()):
        api, constants = self._api, self._constants
        sketch = api.ksEntity(
            _require(part.NewEntity(constants.o3d_sketch), "получить объект эскиза")
        )
        definition = api.ksSketchDefinition(
            _require(sketch.GetDefinition(), "получить параметры эскиза")
        )
        plane = _require(part.GetDefaultEntity(constants.o3d_planeXOY), "найти плоскость XOY")
        _require(definition.SetPlane(plane), "назначить плоскость эскиза")
        _require(sketch.Create(), "создать эскиз")
        sketch_document = _require(definition.BeginEdit(), "открыть эскиз для редактирования")
        try:
            drawing = api.ksDocument2D(sketch_document)
            for line in lines:
                _require(drawing.ksLineSeg(*line, _BASIC_LINE_STYLE), "построить отрезок эскиза")
            for circle in circles:
                _require(
                    drawing.ksCircle(*circle, _BASIC_LINE_STYLE),
                    "построить окружность эскиза",
                )
        except Exception:
            with suppress(Exception):
                definition.EndEdit()
            raise
        _require(definition.EndEdit(), "завершить эскиз")
        return sketch

    def _extrude(self, part, sketch, depth, *, merge=False):
        api, constants = self._api, self._constants
        if merge:
            operation_type = constants.o3d_bossExtrusion
            definition_type = api.ksBossExtrusionDefinition
        else:
            operation_type = constants.o3d_baseExtrusion
            definition_type = api.ksBaseExtrusionDefinition
        operation = api.ksEntity(
            _require(part.NewEntity(operation_type), "получить объект выдавливания")
        )
        definition = definition_type(
            _require(operation.GetDefinition(), "получить параметры выдавливания")
        )
        definition.directionType = constants.dtNormal
        _require(definition.SetSketch(sketch), "передать эскиз операции выдавливания")
        _require(
            definition.SetSideParam(True, constants.etBlind, depth, 0.0, False),
            "задать глубину выдавливания",
        )
        _require(
            definition.SetThinParam(False, constants.dtNormal, 0.0, 0.0),
            "задать сплошное выдавливание",
        )
        _require(operation.Create(), "выполнить выдавливание")


KompasParts = KompasLibrary
