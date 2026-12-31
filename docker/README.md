# Docker 权限

- `uv run pika install` 会检查 Docker。已有权限时自动跳过授权。
- 选 `Y` 后，安装程序按需使用 `sudo` 启动本机 Docker 服务、将当前用户加入 `docker` 组。该组拥有[等同 root 的主机权限](https://docs.docker.com/engine/install/linux-postinstall/)。
- 选 `N` 或直接回车会继续安装其他依赖。运行 ROS1 前，执行以下命令完成授权、镜像构建和环境检查。

```bash
uv run pika docker-setup
```

## Docker access

- `uv run pika install` only prompts if Docker needs setup.
- Choose `Y` to let the installer use `sudo` to start the local Docker service and add your account to the `docker` group as needed. This group grants [root-level privileges](https://docs.docker.com/engine/install/linux-postinstall/).
- Choose `N` or press Enter to continue installing other dependencies. Before running ROS 1, configure access, build the image and verify the environment with the following command.

```bash
uv run pika docker-setup
```
