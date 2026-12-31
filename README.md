<h1 align="center">Pika Data Collection and Validation Platform</h1>

<p align="center">
  <a href="README.md"><img src="assets/languages/en-active.svg" alt="English" width="64" height="23"></a>&nbsp;
  <a href="README_zh.md"><img src="assets/languages/zh.svg" alt="中文" width="50" height="23"></a><br>
  <img src="assets/pika_overview.gif" width="100%" alt="Pika data collection and validation workflow"><br>
  <em>Data Collection and Validation Workflow</em>
</p>

## 1. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
```

## 2. Clone the repository and enter the project directory

```bash
git clone https://github.com/scy-v/pika_data_collection.git
cd pika_data_collection
```

## 3. Install project dependencies

- The installer automatically installs and configures Docker, sets up ROS 1 Noetic in an Ubuntu 20.04 container, and installs all project dependencies.

```bash
uv run pika install
```

## 4. Configure Pika Sense devices

- Connect USB 3.0 and power as shown in the [device guide](https://agilexsupport.yuque.com/staff-hso6mo/peoot3/iqg1ce6s8rfnfr01), then follow the terminal prompts.
- `bind` and `trackers` save USB bindings and left and right tracker IDs to `configs/devices.yaml`.

```bash
uv run pika bind --single       # One Pika Sense device
uv run pika bind --multi        # Two Pika Sense devices

uv run pika trackers            # Run after reconnecting both devices
```

- If you need to move the trackers to identify left and right, complete step 5 first.

## 5. Calibrate base stations

### 5.1 Connect trackers and set up base stations

- Follow the [base station guide](https://agilexsupport.yuque.com/staff-hso6mo/peoot3/hnucmoa1c1ti96rx) to connect the trackers and set up the base stations. Keep the trackers still and unobstructed.
- We recommend placing the two base stations symmetrically in front of the work area. You can adjust their positions to suit your setup.

### 5.2 Run calibration

- Run the command, position the reference Pika Sense using the [calibration rules](docs/calibration_zh.md), and hold it still. Press **Y** to calibrate or **N** to cancel.
- Calibrate relative to the table edge for the kinematics check in step 10. Position the Pika Sense lower during calibration than at any point during data collection to reduce the risk of automatic floor height adjustments shifting the world coordinate frame.

```bash
uv run pika calibrate --force   # First calibration, adding or removing stations, or changing channels
uv run pika calibrate           # Tracking drift or after moving a base station
```

- After confirming the table edge angle was saved to [calibrate.yaml](configs/calibrate.yaml), press **Ctrl+C** in the browser or terminal to exit.

<p align="center">
  <img src="assets/base_station_calibration.gif" width="640" alt="Base station calibration visualization"><br>
  <em>Base station calibration visualization</em>
</p>

## 6. Test Pika Sense

- Move, open and close the grippers. Check that the Pika Sense models and TCP frames follow smoothly in RViz. Press **Ctrl+C** to end the test.

```bash
uv run pika sensor              # One Pika Sense device
uv run pika sensor --multi      # Two Pika Sense devices
```

<p align="center">
  <img src="assets/pika_sense_test.gif" width="880" alt="Pika Sense test visualization"><br>
  <em>Pika Sense test visualization</em>
</p>

## 7. Record data

### 7.1 Start recording

- When the sensors are ready, double-click either Pika Sense gripper to start recording. Double-click either gripper again to stop and save.

```bash
uv run pika capture
```

- The [default configuration](configs/capture.yaml) records continuously with two Pika Sense devices and previews the data in Rerun. Set `visualize: false` to disable the preview. [Capture parameters](docs/capture_zh.md)
- Each run creates a new task folder by default. To continue, set `resume` to an existing task folder (e.g. `data/pick_up_the_cup_20261229_143000`) and rerun the command. The next episode number is the highest existing number plus one.

<p align="center">
  <img src="assets/data_collection.gif" width="880" alt="Data collection visualization"><br>
  <em>Data collection visualization</em>
</p>

### 7.2 Check the dataset

- Set `checkDir` in [capture.yaml](configs/capture.yaml) to the task folder. The checker uses timestamps to detect missing images, poses and gripper width readings in each `episode`.

```bash
uv run pika check-data
```

## 8. Synchronize data

- Set `datasetDir` in [sync.yaml](configs/sync.yaml) to the task folder. [Sync parameters](docs/sync_zh.md)

```bash
uv run pika sync
```

- Images, poses and gripper readings are aligned by timestamp. The slowest sensor limits the synchronized frame rate to about **30 Hz**. Playback and LeRobot conversion use the resulting `sync.txt` indexes.

## 9. LeRobot dataset conversion and visualization

### 9.1 Convert to LeRobot v3.0

- Set `datasetDir` in [lerobot.yaml](configs/lerobot.yaml) to the synchronized task folder for two Pika Sense devices. [Conversion parameters](docs/lerobot_zh.md)
- `observation.state` (20D) contains both absolute TCP poses, the right TCP pose relative to the left, and both gripper widths in the current frame.
- `action` (14D) contains both absolute TCP poses and each gripper’s open or closed state in the next frame.

```bash
uv run pika lerobot
```

- The default output is `data/lerobot/<task-folder>_depth/` or `data/lerobot/<task-folder>_fisheye/`.

### 9.2 Visualize in Rerun

- In [visualize.yaml](configs/visualize.yaml), set `datasetDir` to the LeRobot dataset folder and `episodeIndex` to the episode number (starting at 0).

```bash
uv run pika visualize
```

<p align="center">
  <img src="assets/lerobot_visualization.gif" width="880" alt="LeRobot dataset visualization"><br>
  <em>LeRobot dataset visualization</em>
</p>

## 10. Task-space kinematics check

- Set `datasetDir` in [kinematics.yaml](configs/kinematics.yaml) to one `episode` folder synchronized in step 8.
- Configure the robot model, reference frame and pose using the [kinematics and frame conversion guide](docs/kinematics_zh.md).

```bash
uv run pika kinematics
```

<p align="center">
  <img src="assets/kinematics_check.gif" width="880" alt="Kinematics check visualization"><br>
  <em>Kinematics check visualization</em>
</p>
