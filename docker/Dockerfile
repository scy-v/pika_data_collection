FROM ubuntu:20.04

# ROS and the vendor binaries are checksum-verified project mounts. Only their
# Focal runtime dependencies belong in the image (no SDK build toolchain).
RUN apt-get -o Acquire::Retries=3 update && \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
      python3 python-is-python3 python3-distutils libpython3.8 procps libusb-1.0-0 libpcap0.8 \
      libboost-filesystem1.71.0 libboost-chrono1.71.0 libboost-iostreams1.71.0 \
      libboost-program-options1.71.0 libboost-python1.71.0 libboost-regex1.71.0 \
      libboost-thread1.71.0 libconsole-bridge0.4 liblog4cxx10v5 libyaml-cpp0.6 \
      libtinyxml2-6a libtinyxml2.6.2v5 libpocofoundation62 libjsoncpp1 libssl1.1 \
      libopencv-imgcodecs4.2 libopencv-imgproc4.2 libogre-1.9.0v5 libassimp5 libqhull7 \
      libqt5opengl5 libqt5widgets5 libqt5serialport5 libgl1-mesa-dri libglu1-mesa \
      libglfw3 libglew2.1 liblapacke libopenblas0 libgtk-3-0 fonts-dejavu-core \
      libopenvr-api1 libxkbcommon-x11-0 libxcb-xinerama0 libxi6 libxmu6 freeglut3 && \
    rm -rf /var/lib/apt/lists/*

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 PIKA_ROS_CONTAINER=1

# RViz mesh loading, URDF parsing and process-group signal forwarding.
RUN apt-get -o Acquire::Retries=3 update && \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
      libqt5svg5 libopengl0 libcurl4 libgpgme11 liburdfdom-model liburdfdom-world tini && \
    rm -rf /var/lib/apt/lists/*

ENTRYPOINT ["/usr/bin/tini", "-g", "--"]
