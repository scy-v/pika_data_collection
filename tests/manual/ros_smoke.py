"""Round-trip one Pika message through a temporary localhost ROS master."""
import os
import signal
import socket
import subprocess
import time

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
os.environ["ROS_MASTER_URI"] = f"http://localhost:{port}"

import rosgraph
import rospy
from data_msgs.msg import Gripper

core = subprocess.Popen(["roscore", "-p", str(port)], stdout=subprocess.DEVNULL)
try:
    for _ in range(100):
        if rosgraph.is_master_online():
            break
        if core.poll() is not None:
            raise SystemExit("roscore 启动过程中退出")
        time.sleep(0.1)
    else:
        raise SystemExit("roscore 启动超时")
    rospy.init_node("pika_test", disable_signals=True)
    publisher = rospy.Publisher("/pika_test/gripper", Gripper, queue_size=1, latch=True)
    publisher.publish(Gripper(distance=0.012))
    value = subprocess.check_output(
        ["rostopic", "echo", "-n", "1", "/pika_test/gripper/distance"],
        timeout=10, text=True,
    )
    if float(value.splitlines()[0]) != 0.012:
        raise SystemExit(f"响应异常：{value}")
    print("本地 roscore 和 data_msgs/Gripper 消息收发检查通过")
finally:
    rospy.signal_shutdown("test complete")
    if core.poll() is None:
        core.send_signal(signal.SIGINT)
    core.wait(timeout=15)
