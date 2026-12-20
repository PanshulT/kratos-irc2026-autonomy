import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    pkg_dir = get_package_share_directory('kratos_localization')

    use_sim_time = LaunchConfiguration('use_sim_time')

    return LaunchDescription([
        DeclareLaunchArgument(
            'use_sim_time',
            default_value='false',
            description='Use simulation clock'),

        # ── EKF Local (odom frame) ─────────────────────────────────────
        Node(
            package='robot_localization',
            executable='ekf_node',
            name='ekf_local',
            output='screen',
            parameters=[
                os.path.join(pkg_dir, 'config', 'ekf_local.yaml'),
                {'use_sim_time': use_sim_time},
            ],
            remappings=[
                ('odometry/filtered', '/odometry/local'),
            ],
        ),

        # ── EKF Global (map frame) ────────────────────────────────────
        Node(
            package='robot_localization',
            executable='ekf_node',
            name='ekf_global',
            output='screen',
            parameters=[
                os.path.join(pkg_dir, 'config', 'ekf_global.yaml'),
                {'use_sim_time': use_sim_time},
            ],
            remappings=[
                ('odometry/filtered', '/odometry/global'),
            ],
        ),

        # ── GPS Fix Relay (corrects MAVROS status field) ────────────
        Node(
            package='kratos_localization',
            executable='gps_fix_relay',
            name='gps_fix_relay',
            output='screen',
            parameters=[{'use_sim_time': use_sim_time}],
        ),

        # ── NavSat Transform (GPS → odom) ─────────────────────────────
        Node(
            package='robot_localization',
            executable='navsat_transform_node',
            name='navsat_transform',
            output='screen',
            parameters=[
                os.path.join(pkg_dir, 'config', 'navsat.yaml'),
                {'use_sim_time': use_sim_time},
            ],
            remappings=[
                ('imu',              '/mavros/imu/data'),
                ('gps/fix',          '/gps/fix'),
                ('odometry/filtered', '/odometry/local'),
                ('odometry/gps',     '/odometry/gps'),
            ],
        ),
    ])
