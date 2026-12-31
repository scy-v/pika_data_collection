<h1 align="center">Pika 机器人数据采集与验证平台</h1>

<p align="center">
  <a href="README.md"><img src="assets/languages/en.svg" alt="English" width="64" height="23"></a>&nbsp;
  <a href="README_zh.md"><img src="assets/languages/zh-active.svg" alt="中文" width="50" height="23"></a><br>
  <img src="assets/pika_overview.gif" width="100%" alt="Pika 机器人数据采集与验证流程概览"><br>
  <em>数据采集与验证流程概览</em>
</p>

## 1. 安装 uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
```

## 2. 克隆仓库并进入项目目录

```bash
git clone https://github.com/scy-v/pika_data_collection.git
cd pika_data_collection
```

## 3. 安装项目依赖

- 自动安装并配置 Docker，在 Ubuntu 20.04 容器中构建 ROS1 Noetic 运行环境，并安装项目所需的全部依赖。

```bash
uv run pika install
```

## 4. 配置 Pika Sense 设备

- 按[设备指南](https://agilexsupport.yuque.com/staff-hso6mo/peoot3/iqg1ce6s8rfnfr01)接入 USB 3.0 并上电，按终端提示连接设备。
- `bind` 和 `trackers` 会分别将 USB 绑定信息和左右定位器编号写入 `configs/devices.yaml`。

```bash
uv run pika bind --single       # 一个 Pika Sense
uv run pika bind --multi        # 两个 Pika Sense

uv run pika trackers            # 绑定后接回两个 Pika Sense 再运行
```

- 若需通过移动识别左右手，请先完成第 5 节基站校准。

## 5. 基站校准

### 5.1 连接定位器并部署基站

- 按[基站指南](https://agilexsupport.yuque.com/staff-hso6mo/peoot3/hnucmoa1c1ti96rx)连接定位器并部署基站，确保定位器静止且无遮挡。
- 建议将两个基站左右对称地布置在操作区域前方，也可根据实际场地灵活调整。

### 5.2 执行校准

- 运行命令后，按[基站校准规则](docs/calibration_zh.md)摆放参考 Pika Sense，保持静止，按 **Y** 校准或 **N** 取消。
- 以桌沿为参考进行基站校准，便于后续开展运动学检查。请确保 Pika Sense 的校准高度低于后续数据采集过程中的最低操作高度，以降低自动地面修正导致世界坐标系偏移的风险。

```bash
uv run pika calibrate --force   # 首次校准、增减基站或切换频道
uv run pika calibrate           # 定位漂移或移动过基站
```

- 看到桌沿角度已写入 [calibrate.yaml](configs/calibrate.yaml) 的提示后，在网页或终端按 **Ctrl+C** 退出。

<p align="center">
  <img src="assets/base_station_calibration.gif" width="640" alt="基站校准可视化"><br>
  <em>基站校准可视化</em>
</p>

## 6. 测试 Pika Sense

- 移动并开合夹爪，确认 RViz 中的 Pika Sense 模型与 TCP 坐标系平稳跟随。按 **Ctrl+C** 结束测试。

```bash
uv run pika sensor              # 一个 Pika Sense
uv run pika sensor --multi      # 两个 Pika Sense
```

<p align="center">
  <img src="assets/pika_sense_test.gif" width="880" alt="Pika Sense 测试可视化"><br>
  <em>Pika Sense 测试可视化</em>
</p>

## 7. 采集数据

### 7.1 开始采集

- 传感器就绪后，双击任意一只 Pika Sense 夹爪开始采集，再次双击任意一只夹爪停止并保存。

```bash
uv run pika capture
```

- [默认配置](configs/capture.yaml)为两个 Pika Sense 连续采集并打开 Rerun 预览。设置 `visualize: false` 可关闭预览。详见[数采配置参数](docs/capture_zh.md)。
- 默认新建任务目录。续采时，将配置中的 `resume` 设为已有任务目录（如 `data/pick_up_the_cup_20261229_143000`），再运行同一命令。程序从最大编号加 1 开始。

<p align="center">
  <img src="assets/data_collection.gif" width="880" alt="数据采集可视化"><br>
  <em>数据采集可视化</em>
</p>

### 7.2 检查数据集

- 在 [capture.yaml](configs/capture.yaml) 中将 `checkDir` 设为采集任务目录。程序根据时间戳检查每个 `episode` 中的图像、位姿和夹爪开度数据是否丢帧。

```bash
uv run pika check-data
```

## 8. 数据同步

- 在 [sync.yaml](configs/sync.yaml) 中将 `datasetDir` 设为采集任务目录。[同步参数](docs/sync_zh.md)

```bash
uv run pika sync
```

- 按时间戳将图像、位姿和夹爪数据对齐成帧。同步帧率受采样频率最低的传感器限制，当前约为 **30 Hz**。生成的 `sync.txt` 索引用于数据回放和 LeRobot 转换。

## 9. LeRobot 数据集转换与可视化

### 9.1 转换为 LeRobot v3.0

- 在 [lerobot.yaml](configs/lerobot.yaml) 中将 `datasetDir` 设为已同步的双 Pika Sense 任务目录。[转换参数](docs/lerobot_zh.md)
- `observation.state`（20 维）表示当前帧双臂末端的绝对位姿、右手相对左手的位姿及两侧夹爪开度。
- `action`（14 维）表示下一帧双臂末端的绝对位姿及两侧夹爪的开合状态。

```bash
uv run pika lerobot
```

- 默认保存至 `data/lerobot/任务目录名_depth/` 或 `data/lerobot/任务目录名_fisheye/`。

### 9.2 Rerun 可视化

- 在 [visualize.yaml](configs/visualize.yaml) 中设置 LeRobot 数据集目录 `datasetDir` 和记录编号 `episodeIndex`（从 0 开始）。

```bash
uv run pika visualize
```

<p align="center">
  <img src="assets/lerobot_visualization.gif" width="880" alt="LeRobot 数据集可视化"><br>
  <em>LeRobot 数据集可视化</em>
</p>

## 10. 以操作空间为中心的运动学检查

- 在 [kinematics.yaml](configs/kinematics.yaml) 中将 `datasetDir` 设为第 8 步已同步的单个 `episode` 目录。
- 按[运动学检查与坐标转换规则](docs/kinematics_zh.md)配置机器人模型、参考坐标系和位姿。

```bash
uv run pika kinematics
```

<p align="center">
  <img src="assets/kinematics_check.gif" width="880" alt="运动学检查可视化"><br>
  <em>运动学检查可视化</em>
</p>
