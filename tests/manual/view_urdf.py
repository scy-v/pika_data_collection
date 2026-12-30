"""Open the read-only model viewer for a local URDF."""
import argparse
from pathlib import Path

from pika_data_collection.visualization.model_viewer import serve


def main():
    parser = argparse.ArgumentParser(description="在本机网页查看 URDF 和各连杆坐标系。")
    parser.add_argument("urdf", nargs="?", type=Path, help="URDF 文件路径，默认打开双臂机器人")
    parser.add_argument("--package", action="append", default=[], metavar="NAME=DIR",
                        help="指定 package:// 包目录，可重复传入")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        packages = {}
        for item in args.package:
            name, directory = item.split("=", 1)
            packages[name] = Path(directory).expanduser().resolve(strict=True)
        serve(Path(__file__).resolve().parents[2], args.port, not args.no_browser, args.urdf, packages)
    except (ValueError, OSError, OverflowError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
