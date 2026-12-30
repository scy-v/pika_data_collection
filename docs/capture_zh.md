# 数采配置参数

- 编辑 [configs/capture.yaml](../configs/capture.yaml)，保存后在仓库根目录运行以下命令。`checkDir` 仅用于检查数据集，启动入口处理 `resume` 和 `visualize`，`camera_fps` 传给传感器 launch，其余参数传给官方 `run_data_capture.launch`。

```bash
uv run pika capture
```

## 设备与采集模式

| 参数 | 项目默认值 | 作用 |
| --- | --- | --- |
| `project` | `data_tools` | 指定 ROS 采集包。当前项目固定使用该包的 `data_tools_dataCapture` 节点。 |
| `type` | `multi_pika` | 选择传感器和采集话题。一个 Pika Sense 用 `single_pika`，两个用 `multi_pika`。 |
| `camera_fps` | `30` | 自动启动传感器时设置相机帧率，单位为 FPS。复用已启动的传感器时沿用现有帧率。 |
| `visualize` | `true` | 自动打开 Rerun。设为 `false` 或关闭预览窗口不影响采集。 |
| `useService` | `true` | `false` 就绪后自动开始，按 **Enter** 保存并退出。`true` 启动官方采集服务，双击夹爪切换开始和停止。 |

- 双手预览按左右手分两行，每行依次显示 D405 彩色图、鱼眼图和深度图。可在 Rerun 的 `sensors` 下添加位姿、夹爪曲线。实时画面只显示最新帧，预览跟不上时会跳帧，不改变采集设置。

## 保存与标注

| 参数 | 项目默认值 | 作用 |
| --- | --- | --- |
| `datasetDir` | `data` | 保存目录。相对路径以仓库根目录为准，也可填写绝对路径。路径各级名称只支持字母、汉字、数字、下划线、点和连字符。 |
| `checkDir` | `data/pick_up_the_cup_20261229_085240` | `uv run pika check-data` 只检查该任务目录下的 episode，也可指定单个 episode。 |
| `resume` | `null` | `null`、`Null` 或 `None` 新建任务。填写已有任务目录时，忽略 `datasetDir` 和 `episodeIndex`，从目录中最大编号加 1 继续。 |
| `episodeIndex` | `0` | 新任务的起始编号，取非负整数。连续采集自动递增。 |
| `instructions` | `["Pick up the cup."]` | 第一条描述用于命名目录。完整列表写入本次新增记录的 `instructions.json`，例如 `["拿起杯子", "放到托盘上"]`。 |

- 新任务在 `datasetDir` 下新建 `任务名_YYYYMMDD_HHMMSS/`，使用本机时间。英文转小写，空格和标点转为下划线，空任务名用 `untitled`。重名时追加 `_1`、`_2` 等。
- 连续采集时，启动脚本会在官方节点写入占位值后，用 `instructions` 替换它。续采不修改已有记录。
- 每条任务描述请写在一行内，避免使用英文逗号、英文双引号、反斜杠、`$(` 和 `:=`。

## 续采

- 将 `resume` 改为任务目录，再执行 `uv run pika capture`。相对路径以仓库根目录为准。目录不存在或没有 `episode数字/` 子目录时，启动前报错。

```yaml
resume: data/pick_up_the_cup_20261229_143000
```

- 已有最大编号为 `episode29` 时，下一条为 `episode30`。中断留下的目录也计入编号。新建任务时改回 `resume: null`。

## 帧率检查与裁剪

| 参数 | 项目默认值 | 作用 |
| --- | --- | --- |
| `hz` | `20` | 低帧率检测阈值，单位为帧/秒。设为 `-1` 关闭检测。相机默认 30 FPS，由传感器 launch 设置。 |
| `timeout` | `2` | 允许低帧率持续的秒数，取非负整数。话题每秒帧数持续小于或等于 `hz` 超过该时长时，采集节点报告异常。 |
| `cropTime` | `1.0` | 仅连续采集生效，单位为秒。每条开始后先缓存该时长再写盘，开头数据会保留。停止时裁掉相机末尾约该时长的帧。设为 `0` 可取消等待和裁剪。 |

## 连续采集示例

- 命令自动启动或复用传感器。双击夹爪开始，再次双击停止并保存。下一条无需重启传感器。最后一条保存后按 **Ctrl+C** 退出。
- 按[采集指南](https://agilexsupport.yuque.com/staff-hso6mo/peoot3/yb5pvahcakl4xnyc)检查话题帧率。默认配置下，两次启动的目录示例如下。

```text
data/
├── pick_up_the_cup_20261229_143000/
│   ├── episode0/
│   └── episode1/
└── pick_up_the_cup_20261229_150000/
    └── episode0/
```
