"""Drive the local Pika Sense URDF from the locator TCP and encoder topics."""
from math import isfinite
from xml.etree import ElementTree as ET

import rospy
from data_msgs.msg import Gripper
from geometry_msgs.msg import PoseStamped, TransformStamped
from tf.transformations import quaternion_about_axis, quaternion_from_euler, quaternion_multiply
from tf2_ros import TransformBroadcaster


def vector(element, key):
    return tuple(map(float, element.get(key, "0 0 0").split()))


def transform(parent, child):
    msg = TransformStamped()
    msg.header.frame_id = parent
    msg.child_frame_id = child
    msg.transform.rotation.w = 1
    return msg


class Sense:
    def __init__(self, model, prefix, suffix):
        self.pose = None
        self.width = None
        self.tcp = transform("base_link", prefix + "/tcp")
        self.root = transform(prefix + "/tcp", prefix + "/base_link")
        # The locator reports the grasp centre, 115 mm ahead of the CAD root.
        self.root.transform.translation.x = -0.115
        self.joints = []
        for joint in model.findall("joint"):
            tf = transform(prefix + "/" + joint.find("parent").get("link"),
                           prefix + "/" + joint.find("child").get("link"))
            origin = joint.find("origin")
            mimic = joint.find("mimic")
            factor = float(mimic.get("multiplier")) if mimic is not None else 1.0
            self.joints.append((tf, vector(origin, "xyz"), quaternion_from_euler(*vector(origin, "rpy")),
                                vector(joint.find("axis"), "xyz"), joint.get("type"), factor))
        self.frames = [self.tcp, self.root] + [j[0] for j in self.joints]
        self.pose_sub = rospy.Subscriber("/pika_pose" + suffix, PoseStamped, self.on_pose, queue_size=1)
        self.encoder_sub = rospy.Subscriber("/gripper" + suffix + "/data", Gripper, self.on_width, queue_size=1)

    def on_pose(self, msg):
        self.pose = (rospy.Time.now(), msg.pose)

    def on_width(self, msg):
        if isfinite(msg.distance):
            self.width = msg.distance

    def update(self, now):
        sample = self.pose
        if not sample or (now - sample[0]).to_sec() > 0.5:
            return []
        pose = sample[1]
        pos = self.tcp.transform.translation
        pos.x, pos.y, pos.z = pose.position.x, pose.position.y, pose.position.z
        self.tcp.transform.rotation = pose.orientation
        # Same neutral opening and slider travel as the URDF preview.
        width = self.width
        q = 0.0 if width is None else max(-0.5, min(1.2, (0.075531016 - width) / 0.064))
        for tf, xyz, rot, axis, kind, factor in self.joints:
            if kind == "prismatic":
                xyz = tuple(x + q * factor * u for x, u in zip(xyz, axis))
            else:
                rot = quaternion_multiply(rot, quaternion_about_axis(q * factor, axis))
            p, r = tf.transform.translation, tf.transform.rotation
            p.x, p.y, p.z = xyz
            r.x, r.y, r.z, r.w = rot
        for frame in self.frames:
            frame.header.stamp = now
        return self.frames


def main():
    rospy.init_node("pika_sense_view")
    model = ET.fromstring(rospy.get_param("/pika_sense_description"))
    devices = [Sense(model, name, suffix) for name, suffix in rospy.get_param("~devices")]
    broadcaster = TransformBroadcaster()

    def publish(_):
        now = rospy.Time.now()
        frames = [frame for device in devices for frame in device.update(now)]
        if frames:
            broadcaster.sendTransform(frames)

    rospy.Timer(rospy.Duration(1 / 30), publish)
    rospy.spin()
