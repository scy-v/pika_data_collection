#!/usr/bin/env bash
# Run a child process with just these two catkin prefixes, independent of .bashrc.
set -e
[[ ${PIKA_ROS_CONTAINER:-} == 1 ]] || { echo "请通过 uv run pika 在 Docker 内运行 ROS。" >&2; exit 1; }
root=$(cd "$(dirname "$0")/../.." && pwd)
venv=$root/.venv
native=$venv/native/usr/lib
unset CMAKE_PREFIX_PATH PKG_CONFIG_PATH ROS_PACKAGE_PATH ROS_ROOT ROS_DISTRO ROS_ETC_DIR
unset ROS_IP ROS_LOG_DIR PYTHONHOME LD_LIBRARY_PATH PYTHONPATH CATKIN_SETUP_UTIL_ARGS
export PATH="$root/scripts/ros/bin:/usr/bin:/bin"
export PYTHONPATH="$root/src:$venv/lib/python3.8/site-packages"
export PYTHONNOUSERSITE=1 ROS_HOME="$root/.ros" ROS_HOSTNAME=localhost
export ROS_MASTER_URI="${PIKA_MASTER_URI:-http://localhost:11311}"
source "$venv/native/opt/ros/noetic/local_setup.bash"
source "$venv/install/local_setup.bash"
# local_setup does not re-run Noetic's ROS_PACKAGE_PATH hook for the overlay.
export ROS_PACKAGE_PATH="$root/scripts/ros/pika_rviz:$venv/install/share:$venv/native/opt/ros/noetic/share"
export LD_LIBRARY_PATH="$venv/install/lib/plugins:$native:$native/x86_64-linux-gnu:$LD_LIBRARY_PATH"
export PYTHONPATH="$native/python3/dist-packages:$PYTHONPATH"
exec "$@"
