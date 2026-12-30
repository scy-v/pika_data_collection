# 测试

## 自动化测试

```bash
uv run python -m unittest discover -s tests                           # 主项目
uv run --cache-dir .cache/uv --project scripts/kinematics python -m unittest discover -s tests/kinematics  # Pinocchio 运动学
```

## 手动测试

```bash
uv run pika smoke                                      # 临时启动 ROS，检查消息收发
uv run pika model                                      # 查看内置模型和坐标系
uv run python tests/manual/view_urdf.py /path/to/robot.urdf  # 查看指定 URDF
```
