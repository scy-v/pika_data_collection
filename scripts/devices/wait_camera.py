"""ROS launch prefix for the second D405 loader."""
import os
import sys

import rospy
from sensor_msgs.msg import CameraInfo

from pika_data_collection.common.ui import console


def main():
    topic, *command = sys.argv[1:]
    # Keep the nodelet's ROS name and remappings out of this temporary node.
    rospy.init_node("wait_camera", argv=[sys.argv[0]], anonymous=True)
    console.print("正在等待左手 D405 就绪……", style="bright_blue")
    try:
        rospy.wait_for_message(topic, CameraInfo, timeout=30)
    except rospy.ROSInterruptException:
        return
    except rospy.ROSException:
        console.print("左手 D405 在 30 秒内未出图，右手相机未启动。请检查 USB 连接和设备占用。", style="bright_red")
        sys.exit(1)
    rospy.signal_shutdown("左手 D405 已就绪")
    console.print("左手 D405 已就绪，正在启动右手 D405。", style="bright_green")
    os.execv(command[0], command)


if __name__ == "__main__":
    main()
