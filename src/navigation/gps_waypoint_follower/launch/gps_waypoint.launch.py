import os
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('serial_port', default_value='/dev/ttyUSB0',
                              description='RS-232 serial port for RSC-CM'),
        DeclareLaunchArgument('baud_rate', default_value='115200',
                              description='Serial baud rate'),
        DeclareLaunchArgument('map_frame', default_value='map',
                              description='TF map frame'),
        DeclareLaunchArgument('base_frame', default_value='base_link',
                              description='TF base frame'),
        DeclareLaunchArgument('use_sim_time', default_value='false',
                              description='Use simulation time'),

        Node(
            package='gps_waypoint_follower',
            executable='gps_waypoint_node',
            name='gps_waypoint_node',
            output='screen',
            parameters=[{
                'serial_port': LaunchConfiguration('serial_port'),
                'baud_rate': 115200,
                'map_frame': LaunchConfiguration('map_frame'),
                'base_frame': LaunchConfiguration('base_frame'),
                'use_sim_time': LaunchConfiguration('use_sim_time'),
            }]
        ),
    ])
