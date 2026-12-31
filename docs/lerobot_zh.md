# LeRobot v3.0 转换

- 在 [configs/lerobot.yaml](../configs/lerobot.yaml) 中配置转换参数，完成第 8 步同步后运行以下命令。

```bash
uv run pika lerobot
```

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `datasetDir` | `data/pick_up_the_cup_20261229_085240` | 必填。指定已同步的任务目录或单个 episode 目录。路径为空或目录不存在时会报错。 |
| `outputDir` | `null` | 默认写入 `data/lerobot/任务目录名_相机类型/`，后缀由 `rgbCamera` 决定。自定义路径按原样使用。相对路径从仓库根目录计算。 |
| `fps` | `30` | 视频及数据集使用的固定帧率，按同步索引顺序写入，不重采样。 |
| `rgbCamera` | `depth` | `depth` 选择左右 D405 彩色图，`fisheye` 选择左右鱼眼彩色图。 |
| `task` | `null` | 默认使用每条 `instructions.json` 的第一条指令。填写文本可统一指定新转换样本的任务描述。 |

- 旧数据的指令为 `["null"]` 时，请按实际任务设置 `task`，例如 `task: "Pick up the cup."`。转换不会改写原始文件。
- `uv run pika install` 在 `scripts/lerobot/.venv` 中安装 LeRobot 和 Rerun（Python 3.10）。ROS1 在 Ubuntu 20.04 容器内使用 Python 3.8。

## 数据与续转

- 每条记录读取左右位姿、夹爪和选定的左右彩色图，共 6 路 `sync.txt`。各路须等长且至少有两帧。第 t 帧对应下一帧动作，195 组同步数据生成 194 条样本。
- `observation.state` 共 20 维，含双手绝对位姿、实测夹爪开度和右手相对左手的位姿。`action` 共 14 维，含下一帧双手绝对位姿和夹爪开合标签。开度小于 50 mm 标记为 1，否则为 0。
- `data/` 保存 Parquet，`videos/` 保存左右手 MP4，`meta/` 保存任务、统计信息和 episode 索引。
- 同一任务再次运行会检查已有输出并跳过已转换的记录。整组续转要求从 `episode0` 连续编号，帧率和相机来源须一致。若要重转已有记录，请使用新的 `outputDir`。

## Rerun 可视化

- 在 [configs/visualize.yaml](../configs/visualize.yaml) 中将 `datasetDir` 设为含 `meta/`、`videos/` 和 `data/` 的 LeRobot 任务目录，`episodeIndex` 设为要查看的记录编号，从 0 开始。

```bash
uv run pika visualize
```

- 上方为双手视频，下方为 State 和 Action 曲线。切换标签查看位置、姿态和夹爪数据，State 还包含右手相对左手的位姿。
