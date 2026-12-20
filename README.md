# Kratos Mars Rover: IRC 2026 Autonomy Stack

ROS 2 (Humble) autonomy software for **Project Kratos**, the Mars rover team of BITS Pilani, K. K. Birla Goa Campus, used at the **International Rover Challenge (IRC) 2026**, where the team placed **14th**.

The six-wheeled rover runs this stack on a Jetson Orin with a ZED 2i stereo camera, GPS, and a compass. It performs GPS waypoint navigation, visual SLAM, and vision-guided cone following and docking. Operators monitor and command it from a web-based mission-control GUI.

> This repository is a curated, organised copy of the team's final IRC 2026 code. It was consolidated from several team repositories (see [Credits](#credits)) into one workspace grouped by subsystem.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sensors
        ZED[ZED 2i<br/>RGB-D + IMU]
        GPS[GPS]
        CMP[Compass]
        ENC[Wheel encoders]
    end

    subgraph Perception
        CD[cone_detector<br/>YOLO + depth fusion]
    end

    subgraph SLAM_Localization[SLAM & Localization]
        RTAB[kratos_rtabmap<br/>RTAB-Map RGB-D SLAM]
        EKF[kratos_localization<br/>dual EKF + navsat]
    end

    subgraph Navigation
        NAV2[kratos_nav2<br/>Nav2 planner/controller]
        GWP[gps_waypoint_follower]
        VC[kratos_vel_clamp<br/>mux + velocity clamp]
    end

    subgraph Mission
        CF[rado_control_3<br/>coordinate follower + state manager]
        CH[cone_handling<br/>FSM action server]
    end

    GUI[irc_gui<br/>web mission control]
    DRIVE[Drive controller]

    ZED --> CD & RTAB
    ZED --> EKF
    GPS --> EKF
    ENC --> EKF & RTAB
    CMP --> CH & CF
    RTAB -- map --> NAV2
    EKF -- "odom, map→odom" --> NAV2
    GWP --> NAV2
    CF -- NavigateToPose / FollowWaypoints --> NAV2
    CF -- FollowCone action --> CH
    CD -- ConeDetectionArray --> CH
    NAV2 -- cmd_vel --> VC
    CH -- cmd_vel --> VC
    VC --> DRIVE
    GUI <-- "rosbridge" --> CF
```

## Repository layout

```
src/
├── bringup/        kratos_bringup         robot_state_publisher + URDF bringup
├── description/    kratos_description     rover URDF/xacro and meshes
├── simulation/     kratos_gazebo          Gazebo worlds (Mars terrain, cone courses), fake MAVROS
├── perception/     cone_detector          YOLO cone detection fused with ZED depth
│                   cone_msgs              ConeDetection(Array) msgs, FollowCone action
│                   kratos_cameras         GStreamer camera streaming (AV1/TCP, H.265/RTP)
│                   kratos_msgs            shared interfaces
├── slam/           kratos_rtabmap         RTAB-Map RGB-D SLAM (real rover + Gazebo launch)
│                   kratos_slam_toolbox    2D SLAM Toolbox alternative with map save/load
├── localization/   kratos_localization    robot_localization local/global EKF + navsat_transform
├── navigation/     kratos_nav2            Nav2 params and launch, waypoint client
│                   kratos_vel_clamp       cmd_vel mux, velocity clamp, empty-map publisher
│                   gps_waypoint_follower  GPS (lat/lon) → map-frame waypoints for Nav2
└── mission/        rado_control_3         mission coordinate follower + state manager
                    cone_handling          cone following / docking FSM action server
gui/irc_gui                                web mission-control GUI (Flask + roslibjs)
```

## Subsystems

### SLAM: RTAB-Map
- RGB-D SLAM from the ZED 2i, with synchronised RGB, depth and camera info, and ZED IMU integration.
- Visual odometry fused with wheel-encoder odometry, loop closure, 3D point clouds, and a projected 2D occupancy grid for Nav2.
- Separate launch files for the real rover (`kratos_rtabmap.launch.py`) and Gazebo (`kratos_rtabmap_gazebo.launch.py`).
- `kratos_slam_toolbox` provides a lightweight 2D alternative that serialises and reloads maps automatically.

### Localization
- Dual-EKF setup with `robot_localization`. The **local EKF** fuses wheel odometry and IMU (`odom → base_link`). The **global EKF** adds GPS through `navsat_transform` (`map → odom`).
- `gps_fix_relay.py` adapts the GPS fix topic for navsat.

### Navigation: Nav2
- `config/nav2_params.yaml`: the configuration used at IRC 2026. It pairs the **Smac Planner 2D** with the **Regulated Pure Pursuit** controller, tuned for a 1.3 m × 1.2 m skid-steer footprint on outdoor terrain.
- `config/nav2_params_dwb_navfn.yaml`: an earlier tuning with the **NavFn** global planner and the **DWB** local planner, including recovery behaviours and costmap configuration.
- `gps_waypoint_follower` converts competition GPS coordinates into map-frame goals.
- `kratos_vel_clamp` multiplexes autonomous and teleop `cmd_vel` and clamps velocities to safe limits.

### Perception and cone following
- `cone_detector`: a YOLO model trained on competition cones. Each detection is fused with ZED depth to estimate the cone's **position, distance, colour and geometry**, and published as `ConeDetectionArray`.
- `cone_handling`: a **finite-state-machine action server** (`FollowCone`) with the states `SEARCH → STOP_ON_DETECT → ALIGN → APPROACH → STOP_AT_CONE → TURN_180 → BACKUP`. It uses a PI steering controller on the image-centre error, compass-guided 180° turns, and emergency-stop behaviour.

### Mission control
- `rado_control_3`: reads a mission plan of `action,color,lat,lon` lines. It sends goals to Nav2 (`NavigateToPose` / `FollowWaypoints`, up to 10 queued waypoints), hands over to the cone action server, and drives the payload drop motor.
- `irc_gui`: a browser-based mission-control dashboard. It shows a live map, telemetry, camera streams, and start/stop controls for the mission, drive, arm and life-detection subsystems, and talks to the rover over rosbridge and SSH.

## Build

Requirements: Ubuntu 22.04, ROS 2 Humble, ZED SDK + `zed-ros2-wrapper`, and the GStreamer dev libraries (for `kratos_cameras`).

```bash
sudo apt install ros-humble-navigation2 ros-humble-nav2-bringup ros-humble-rtabmap-ros \
  ros-humble-robot-localization ros-humble-slam-toolbox ros-humble-rosbridge-server \
  libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev
pip install ultralytics

mkdir -p ~/kratos_ws && cd ~/kratos_ws
git clone https://github.com/PanshulT/kratos-irc2026-autonomy.git src/kratos-irc2026-autonomy
colcon build --symlink-install
source install/setup.bash
```

## Run

```bash
# Simulation
ros2 launch kratos_gazebo kratos_gazebo.launch.py
ros2 launch kratos_rtabmap kratos_rtabmap_gazebo.launch.py

# Rover
ros2 launch kratos_bringup bringup.launch.py
ros2 launch kratos_localization sensor_fusion.launch.py
ros2 launch kratos_rtabmap kratos_rtabmap.launch.py
ros2 launch kratos_nav2 kratos_nav2.launch.py
ros2 launch rado_control_3 rado_mission.launch.py
```

The GUI scripts read rover credentials from the environment (`RASPI_PASS`, `JETSON_PASS`). See `gui/irc_gui/irc_gui/config/config.sh`.

## My contributions

I was a member of the autonomous navigation sub-team. My work focused on:
- **Nav2**: configuring and tuning the navigation stack (DWB/NavFn, costmaps, recovery behaviours), and a waypoint-follower client.
- **SLAM**: RTAB-Map RGB-D integration with the ZED 2i, and the SLAM Toolbox package with automatic map serialisation.
- **Localization**: the dual-EKF + navsat sensor-fusion configuration and the GPS waypoint follower.
- **Integration and testing** of perception, cone following and mission control in Gazebo and on the rover.

## Credits

Built by the **Project Kratos 2025–26** autonomous team at BITS Pilani, K. K. Birla Goa Campus. The code was consolidated from the team repositories [`kratos-rover`](https://github.com/Project-Kratos-25-26/kratos-rover), [`IRC-26-Auto-Code-stack`](https://github.com/Project-Kratos-25-26/IRC-26-Auto-Code-stack), [`Cone`](https://github.com/Project-Kratos-25-26/Cone), [`IRC-GUI`](https://github.com/Project-Kratos-25-26/IRC-GUI) and [`rado_control_3`](https://github.com/Project-Kratos-25-26/rado_control_3). Technical lead: Vishesh Agrawal.
