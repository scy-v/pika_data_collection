"""Run in scripts/kinematics/.venv, independently of ROS and the capture environment."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from pika_data_collection.kinematics.ik_check import main

if __name__ == "__main__":
    sys.exit(main())
