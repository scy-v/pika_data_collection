# 机器人模型

- [mobile_dual_ur5e](mobile_dual_ur5e/mobile_dual_ur5e.urdf) 用于双臂执行。左右臂各 6 个旋转关节，末端各有 2 个滑动夹指。两指给相同位移即可对称开合，零位开口约 44 mm。
- [pika_sense](pika_sense/pika_sense.urdf) 用于手持采集。通过 `center_joint` 控制开合，其余关节沿用原模型的 `mimic` 关系。双手使用时给两份实例加不同前缀。
- [Lighthouse 2.0](lighthouse_2_0/lighthouse_2_0.urdf) 用于基站校准预览。仅基站模型受 Valve 的 [CC BY-NC-SA 4.0 许可](lighthouse_2_0/README.md)约束，限非商业用途。
- URDF 均使用米和弧度，网格路径相对各自 URDF 所在目录。加载 Pinocchio 几何时将该目录传给 `package_dirs`。

## 网页预览

```bash
uv run pika model  # 内置双臂和 Pika Sense
uv run python tests/manual/view_urdf.py /path/to/robot.urdf  # 指定其他模型
```

- 在浏览器切换模型、视角和坐标轴。点击「关节」调节双臂姿态和夹爪开口。仅在本机预览，不连接真机。
- 在「坐标系」中选择参考系和目标系，查看目标相对参考的 XYZ（mm）和 RPY（°）。红、绿、蓝分别表示 X、Y、Z。双击坐标轴查看名称、父坐标系与关节信息。
- 支持已展开的 URDF、基础几何体及 STL、DAE、OBJ、GLB 网格。找不到 ROS 包时可加 `--package 包名=/path/to/package`。
- 默认地址为 http://127.0.0.1:8765/ 。用 `--port` 修改端口，按 Ctrl+C 关闭服务。

## 安装和坐标系

- 双臂模型以底盘中心的地面投影 `base_footprint` 为根。工作侧为 +X，左侧为 +Y，上方为 +Z。保留原双臂工程的 `base_link`、安装修正及 `left_grasp_tcp`、`right_grasp_tcp`。
- 303 头部和支架的外观、碰撞体绕安装面中心相对旧版旋转 180°，屏幕朝 `base_footprint` 的 +X（`pedestal` 的 −Y）。屏幕及碰撞体绕支架铰点向下俯仰 15°，关节与连杆坐标系保持不变。
- [采集夹爪](https://github.com/agilexrobotics/pika_ros/blob/master/src/pika_sensor_description/urdf/pika_sensor_description.urdf)和[执行夹爪](https://github.com/agilexrobotics/pika_ros/blob/master/src/pika_gripper_description/urdf/pika_gripper_description.urdf)的原始 URDF 使用浅色。此处参考[产品手册第 5 页](https://static.generation-robots.com/media/agilex-pika-user-manual.pdf#page=5)和实物视频，按部件区分石墨灰外壳、夹指、滑轨、紧固件、镜头和标记。夹爪原始 STL 用于碰撞，分材质视觉网格由 [urdf_finishes.py](tools/urdf_finishes.py) 生成。
- 底盘配色、铭牌、接口、网罩和急停按视频近似，新增装饰件仅用于显示。
- 机械臂沿用 `pika_ros1` 的法兰、转接板和 Pika 执行夹爪。TCP 在夹爪基座 +X 方向 190 mm 处。
- 手持模型保留原始 `base_link`。旧工程的 `replay_pose_paths.py` 将它沿采集位姿局部 X 轴平移 −115 mm，用于回放时对齐指尖。该偏移未写入模型。
- 仅用于几何和运动学。底盘、头颈固定，机柜内部做了简化，躯干和平台使用近似碰撞体。未标定本机安装误差或补全动力学参数。

## 从源文件重建

- 使用仓库的 ROS 环境加载原始 xacro。将 `航发双臂平台0619.STEP` 和 `303-横屏头部与颈部-STEP.zip` 放在同一目录，执行以下命令重新生成两份模型。

```bash
uv run --script urdf/tools/build_urdf.py /path/to/cad
```

- `--pika-src` 默认指向 `~/pika_ros1/pika_ros/src`，使用其中的 `pika_data_ik_replay_dual_ur5e`、`pika_gripper_description` 和 `pika_sensor_description`。
- `--ur-description` 默认指向 `~/dual_robot/src/dual_arm/universal_robot/ur_description`，提供 UR5e 关节宏和网格。重建时使用原工程的 `ur5e_kinematics.yaml`。
- 重建时添加 `--original-head` 可恢复旧版头颈水平朝向（`base_footprint` 的 −X），仍保留下俯角。
