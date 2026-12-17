"""Build an angle bracket and a hex-head bolt in KOMPAS-3D."""

import argparse
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from kompas_parts import BoltDimensions, BracketDimensions, KompasError, KompasLibrary


# Размеры в миллиметрах. Измените значения для нового комплекта.
BRACKET = dict(leg_x=40, leg_y=30, wall=5, depth=25)
BOLT = dict(shank_diameter=8, shank_length=30, head_across_flats=13, head_height=5)


def build_parts(destination, bracket, bolt):
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"Папка уже существует: {destination}")

    library = KompasLibrary.connect()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staging = Path(temporary) / "parts"
        staging.mkdir()
        library.create_bracket(staging / "angle_bracket.m3d", **asdict(bracket))
        library.create_bolt(staging / "hex_bolt.m3d", **asdict(bolt))
        staging.rename(destination)

    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description="Г-образный кронштейн и болт через API5 КОМПАС-3D")
    parser.add_argument("--check", action="store_true", help="проверить размеры и вычислить объёмы без КОМПАС-3D")
    parser.add_argument("--out", type=Path, help="новая папка для файлов .m3d")
    args = parser.parse_args(argv)

    try:
        bracket = BracketDimensions(**BRACKET)
        bolt = BoltDimensions(**BOLT)
        if args.check:
            print(f"Ожидаемый объём кронштейна {bracket.volume_mm3:.3f} мм^3")
            print(f"Ожидаемый объём болта {bolt.volume_mm3:.3f} мм^3")
            print("Размеры проверены расчётом. Для создания .m3d запустите без --check.")
            return 0

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        destination = args.out or (Path(__file__).resolve().parent / "output" / timestamp)
        results = build_parts(destination, bracket, bolt)
    except (KompasError, OSError, TypeError, ValueError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    print(f"Кронштейн: {results / 'angle_bracket.m3d'}")
    print(f"Болт: {results / 'hex_bolt.m3d'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
