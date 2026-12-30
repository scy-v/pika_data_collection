# Lighthouse 2.0

- [Valve 官方基站模型](https://github.com/ValveSoftware/IndexHardware/tree/master/Basestation) 来自 Valve Corporation，Copyright 2019 Valve Corporation。[原始 STL](source/index_basestation.stl)、派生网格和本目录的 URDF 采用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)，请保留署名、仅用于非商业用途，分发改编模型时沿用相同许可。详见 [Valve 原始许可](LICENSE.TXT)。
- 模型适配采用毫米转米、分离前窗和安装螺纹、减少螺纹面数并添加示意材质。该适配由本项目制作，未经 Valve 或松灵认证。
- 根坐标系 `lighthouse` 的 +Y 朝上，−Z 指向前窗。预览时以外壳包围盒中心近似光学原点，标定和角度计算直接使用定位系统的原始位姿。
- 在仓库根目录执行 `uv run --script urdf/tools/build_urdf.py --station-only` 可从本地原始 STL 重建。无需网络或 ROS。
