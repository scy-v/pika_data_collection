"""Express libsurvive poses and its persistent station map in one confirmed world."""
import json
import math
import re
from dataclasses import dataclass

import numpy as np
from scipy.spatial.transform import Rotation


def imu_offset(config):
    """Factory IMU position relative to the head frame emitted in POSE."""
    if "trackref_from_imu" in config:
        head = config.get("trackref_from_head", [0, 0, 0, 1, 0, 0, 0])
        rotation = Rotation.from_quat(head[:4])
        delta = np.subtract(config["trackref_from_imu"][4:], head[4:])
    else:
        head = config.get("head", {})
        x, z = head.get("plus_x", [1, 0, 0]), head.get("plus_z", [0, 0, 1])
        rotation = Rotation.from_matrix(np.column_stack((x, np.cross(z, x), z)))
        delta = np.subtract(config["imu"]["position"], head.get("position", [0, 0, 0]))
    offset = rotation.inv().apply(delta)
    if offset.shape != (3,) or not np.isfinite(offset).all():
        raise ValueError("定位器 IMU 偏移无效。")
    return offset


def orientation(pose):
    return Rotation.from_quat([*pose[4:], pose[3]])


def imu_pose(pose, offset):
    return (*np.add(pose[:3], orientation(pose).apply(offset)), *pose[3:])


# libsurvive writes a stream of named sections. Only the individual lighthouse
# objects are JSON. Preserve OOTX calibration, disabled slots and user options.
STATION = re.compile(r'"lighthouse\d+"\s*:\s*(\{[^{}]*\})')
FLOOR = re.compile(r'"floor-offset"\s*:\s*"[^"]*"')


@dataclass(frozen=True)
class WorldFrame:
    origin: np.ndarray
    rotation: Rotation
    floor: float

    @classmethod
    def confirm(cls, origin, station, heights):
        dx, dy = np.subtract(station[:2], origin[:2])
        if math.hypot(dx, dy) < 0.01:
            raise ValueError("参考基站的水平方向不明确。")
        # Rotate the horizontal bearing onto +Y, retaining gravity as +Z.
        rotation = Rotation.from_euler("z", math.atan2(dx, dy))
        return cls(np.array(origin[:3]), rotation, min(0., min(heights) - origin[2]))

    def apply(self, pose, *, display=True):
        xyz = self.rotation.apply(np.subtract(pose[:3], self.origin))
        # libsurvive applies this once when publishing, never in the stored pose.
        if display:
            xyz[2] -= self.floor
        x, y, z, w = (self.rotation * orientation(pose)).as_quat()
        return (*xyz, w, x, y, z)

    def station_config(self, text, required):
        found = set()

        def transform(match):
            station = json.loads(match[1])
            if str(station.get("PositionSet")) != "1":
                return match[0]
            pose = tuple(map(float, station["pose"]))
            if len(pose) != 7 or not all(map(math.isfinite, pose)):
                raise ValueError("基站位姿无效，未保存。")
            found.add(int(station["id"]))
            values = self.apply(pose, display=False)
            encoded = ",".join(f'"{v:.12f}"' for v in values)
            return re.sub(r'"pose"\s*:\s*\[[^]]*\]', f'"pose":[{encoded}]', match[0])

        sections = re.findall(r'"lighthouse\d+"\s*:', text)
        if not text.rstrip().endswith("}") or len(sections) != len(STATION.findall(text)):
            raise ValueError("基站位姿文件不完整，未保存。")
        try:
            text = STATION.sub(transform, text)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("基站位姿数据无效，未保存。") from exc
        if not required or not required <= found:
            raise ValueError("基站位姿文件缺少参与校准的设备，未保存。")
        field = f'"floor-offset":"{self.floor:.12f}"'
        if FLOOR.search(text):
            return FLOOR.sub(field, text)
        start = STATION.search(text).start()
        options = text[:start].rstrip().rstrip(",")
        return (options + ",\n" if options else "") + field + "\n" + text[start:]
