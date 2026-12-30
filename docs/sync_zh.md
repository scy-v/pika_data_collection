# 数据同步参数

- 编辑 [configs/sync.yaml](../configs/sync.yaml)，在仓库根目录执行以下命令。

```bash
uv run pika sync
```

- 命令将以下 5 个参数传给官方 `data_tools/run_data_sync.launch`。单条和全部同步共用同一个 launch。

| 参数 | 配置示例 | 作用 |
| --- | --- | --- |
| `project` | `data_tools` | 指定官方同步节点所在的 ROS 包，本项目固定使用 `data_tools`。 |
| `type` | `multi_pika` | 选择采集时的传感器配置。一个 Pika Sense 用 `single_pika`，两个用 `multi_pika`。 |
| `datasetDir` | `data/pick_up_the_cup_20261229_082831` | 填写直接包含 `episode0/` 等子目录的任务目录。可以使用相对于仓库根目录的路径或绝对路径。 |
| `episodeIndex` | `-1` | `-1` 同步指定任务内的全部 episode，非负整数只同步对应编号，例如 `0` 只同步 `episode0`。 |
| `timeDiffLimit` | `0.03` | 允许匹配的最大时间差，单位为秒。官方 launch 默认值为 30 毫秒。 |

## 同步结果

- 同步程序在各路传感器目录中生成 `sync.txt`。同一 episode 内，各文件相同行号对应同一组匹配数据。重新同步会覆盖所选记录的索引。
- 例如左侧彩色相机的索引保存在 `episode0/camera/color/pikaDepthCamera_l/sync.txt`。
- 终端显示每条记录的原始数据量和同步帧数。最近一次运行的完整 ROS 输出保存在 `.ros/sync.log`。
