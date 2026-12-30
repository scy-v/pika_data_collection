"""Offline dual-arm task-space IK. All transforms here are metres and radians."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pinocchio as pin

SIDES = ("left", "right")
ARM_JOINTS = ("shoulder_pan", "shoulder_lift", "elbow", "wrist_1", "wrist_2", "wrist_3")
# Seed the numerical search in the usual elbow branches. These are not targets.
SEEDS = ((-3.53, -0.62, 1.90, -3.07, 0.81, 0.31), (3.53, -2.50, -1.82, -0.03, -0.84, -0.58))
POSITION_MM = 1.0
ORIENTATION_DEG = 0.5


def transform(xyz, rpy):
    return pin.SE3(pin.rpy.rpyToMatrix(np.asarray(rpy, dtype=float)), np.asarray(xyz, dtype=float))


def pose7(pose):
    return pin.SE3ToXYZQUAT(pose).tolist()


@dataclass
class Solution:
    q: np.ndarray
    mm: float
    deg: float

    @property
    def ok(self):
        return self.mm <= POSITION_MM and self.deg <= ORIENTATION_DEG


class Arm:
    def __init__(self, model, side):
        self.side = side
        tcp = f"{side}_grasp_tcp"
        names = [f"{side}_{joint}_joint" for joint in ARM_JOINTS]
        names += [f"{side}_pika_finger_{finger}_joint" for finger in SIDES]
        if not model.existFrame(tcp, pin.BODY) or not all(model.existJointName(n) for n in names):
            raise ValueError(f"URDF 缺少 {side} 侧 UR5e 关节、夹指或 {tcp}。")
        self.tcp = model.getFrameId(tcp, pin.BODY)
        indices = np.array([model.joints[model.getJointId(n)].idx_q for n in names])
        self.indices, self.fingers = indices[:6], indices[6:]
        self.seed = np.array(SEEDS[SIDES.index(side)])
        self.lower = model.lowerPositionLimit[self.indices]
        self.upper = model.upperPositionLimit[self.indices]
        self.velocity = model.velocityLimit[self.indices]
        self.model = model
        self.data = model.createData()

    def _iterate(self, target, previous, seed):
        """Damped least squares in the local TCP frame, returning the best bounded iterate."""
        q = previous.copy()
        q[self.indices] = seed
        best, cost = None, np.inf
        prior = previous[self.indices]
        for _ in range(70):
            pin.forwardKinematics(self.model, self.data, q)
            current = pin.updateFramePlacement(self.model, self.data, self.tcp)
            delta = current.actInv(target)
            err = pin.log6(delta).vector.copy()
            # Balance angular and translational residuals with a characteristic arm length.
            err[3:] *= 0.26
            score = err @ err
            if score < cost:
                cost = score
                best = Solution(
                    q[self.indices].copy(),
                    float(1000 * np.linalg.norm(delta.translation)),
                    float(np.rad2deg(np.linalg.norm(pin.log3(delta.rotation)))),
                )
            if score < 1e-12:
                break
            jac = pin.computeFrameJacobian(self.model, self.data, q, self.tcp, pin.LOCAL)[:, self.indices]
            jac[3:] *= 0.26
            damping = 1e-5 + min(score * 0.01, 0.003)
            dq = jac.T @ np.linalg.solve(jac @ jac.T + damping * np.eye(6), err)
            current_q = q[self.indices]
            trial = current_q + dq * min(1.0, 0.45 / max(1e-12, np.max(np.abs(dq))))
            # Use the nearest equivalent angle only if it is inside the URDF limits.
            near = trial + 2 * np.pi * np.round((prior - trial) / (2 * np.pi))
            trial = np.where((near >= self.lower) & (near <= self.upper), near, trial)
            q[self.indices] = np.clip(trial, self.lower, self.upper)
            if np.max(np.abs(q[self.indices] - current_q)) < 1e-10:
                break
        return best

    def solve(self, target, previous):
        q = previous[self.indices]
        result = self._iterate(target, previous, q)
        if result.ok:
            return result
        # Try other shoulder, elbow and wrist branches before reporting non-convergence.
        candidates = [result]
        for offset in (
            (0, 0, 0, 0, 0, 0),
            (0, 0, 0, np.pi, 0, np.pi),
            (np.pi, 0, 0, 0, 0, 0),
            (0, 1, -3, 0, 0, 0),
            (np.pi, 1, -3, 0, 0, 0),
        ):
            seed = self.seed + np.array(offset) * np.sign(self.seed[2])
            if offset[3]:
                seed[4] *= -1
            seed = (seed + np.pi) % (2 * np.pi) - np.pi
            candidates.append(self._iterate(target, previous, seed))
        return min(
            candidates, key=lambda s: (not s.ok, np.linalg.norm(s.q - q) if s.ok else s.mm + 5 * s.deg)
        )

    def set_width(self, q, width):
        # 44.044 mm is the gap at zero extension in the execution gripper mesh.
        travel = (width - 0.044044) / 2
        lo = self.model.lowerPositionLimit[self.fingers]
        hi = self.model.upperPositionLimit[self.fingers]
        q[self.fingers] = np.clip(travel, lo, hi)
        return bool(np.any(np.abs(q[self.fingers] - travel) > 1e-8))


class DualArm:
    """Own the robot model. Configuration, file I/O, playback and UI live outside the solver."""

    def __init__(self, urdf):
        self.model = m = pin.buildModelFromUrdf(str(urdf))
        self.data = m.createData()
        self.arms = [Arm(m, side) for side in SIDES]
        self.joints = list(m.names)[1:]
        if m.nq != len(self.joints) or m.nq != 16 or m.nv != m.nq:
            raise ValueError("机器人须包含双 UR5e 和两组滑动夹指。")
        self.geometry = pin.buildGeomFromUrdf(
            m, str(urdf), pin.GeometryType.COLLISION, package_dirs=[str(urdf.parent)]
        )
        self._configure_collisions()
        self.geometry_data = pin.GeometryData(self.geometry)

    def _configure_collisions(self):
        # Fixed joints are collapsed by Pinocchio. Do not discard every pair with
        # parentJoint=0: a shoulder still needs testing against the cabinet/head.
        adjacent = set()
        for side in SIDES:
            chain = [
                "base_link_inertia",
                "shoulder_link",
                "upper_arm_link",
                "forearm_link",
                "wrist_1_link",
                "wrist_2_link",
                "wrist_3_link",
            ]
            for a, b in zip(chain, chain[1:]):
                adjacent.add(frozenset((side + "_" + a, side + "_" + b)))
            for finger in SIDES:
                adjacent.add(frozenset((side + "_pika_gripper_base", side + "_pika_finger_" + finger)))
            # Symmetric fingers touch each other at the URDF's fully closed stop.
            adjacent.add(frozenset((side + "_pika_finger_left", side + "_pika_finger_right")))
        objects = self.geometry.geometryObjects
        self.collision_names = [self.model.frames[obj.parentFrame].name for obj in objects]
        for i, j in combinations(range(len(objects)), 2):
            if objects[i].parentJoint == objects[j].parentJoint:
                continue
            if frozenset((self.collision_names[i], self.collision_names[j])) in adjacent:
                continue
            self.geometry.addCollisionPair(pin.CollisionPair(i, j))

    def collision(self, q):
        if pin.computeCollisions(self.model, self.data, self.geometry, self.geometry_data, q, True):
            # Pinocchio's Python bindings expose the per-pair results. With early
            # exit, only entries up to and including the first hit are current.
            pair = next(
                pair
                for pair, result in zip(self.geometry.collisionPairs, self.geometry_data.collisionResults)
                if result.isCollision()
            )
            return (self.collision_names[pair.first], self.collision_names[pair.second])
        return None

    def fixed_pose(self, reference):
        if not self.model.existFrame(reference, pin.BODY):
            raise ValueError(f"URDF 中找不到参考 link：{reference}")
        index = self.model.getFrameId(reference, pin.BODY)
        if self.model.frames[index].parentJoint != 0:
            raise ValueError(f"{reference} 会随关节运动，请选择固定在底盘上的 link。")
        return self.model.frames[index].placement

    def world_pose(self, reference, xyz_cm, rpy_deg):
        return self.fixed_pose(reference) * transform(np.array(xyz_cm) / 100, np.deg2rad(rpy_deg))

    def registration(self, reference, xyz_cm, rpy_deg, first_xyz, table_edge_angle_deg):
        """Project in the recorded world before applying the robot registration."""
        anchor = self.world_pose(reference, xyz_cm, rpy_deg)
        theta = np.deg2rad(table_edge_angle_deg)
        edge = np.array([-np.sin(theta), np.cos(theta), 0.0])
        distance = float(edge @ np.asarray(first_xyz, dtype=float).mean(axis=0))
        # ^root T_W = ^root T_C * inverse(^W T_C). Fixed for the entire episode.
        world = anchor * transform(-distance * edge, [0.0, 0.0, 0.0])
        return world, anchor, distance

    def initial_guess(self):
        q = pin.neutral(self.model)
        for arm in self.arms:
            q[arm.indices] = arm.seed
        return q

    def solve_pair(self, previous, targets, widths):
        q = previous.copy()
        solutions = []
        clipped = []
        for arm, target, width in zip(self.arms, targets, widths, strict=True):
            solution = arm.solve(target, previous)
            q[arm.indices] = solution.q
            solutions.append(solution)
            clipped.append(arm.set_width(q, width))
        return q, solutions, clipped
