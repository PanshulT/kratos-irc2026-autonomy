#!/usr/bin/env python3
"""
Relay node that republishes NavSatFix messages with corrected status.

MAVROS sometimes reports status=-1 even when valid lat/lon are present.
navsat_transform_node rejects status < 0, so this node fixes it.
"""
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from sensor_msgs.msg import NavSatFix, NavSatStatus


class GpsFixRelay(Node):
    def __init__(self):
        super().__init__('gps_fix_relay')
        # Match MAVROS QoS: BEST_EFFORT reliability
        sensor_qos = QoSProfile(
            depth=10,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
        self.sub = self.create_subscription(
            NavSatFix,
            '/mavros/global_position/global',
            self.callback,
            sensor_qos)
        self.pub = self.create_publisher(NavSatFix, '/gps/fix', 10)
        self.get_logger().info('GPS fix relay started')

    def callback(self, msg: NavSatFix):
        # If we have valid coordinates but bad status, fix it
        if msg.latitude != 0.0 and msg.longitude != 0.0:
            if msg.status.status < NavSatStatus.STATUS_FIX:
                msg.status.status = NavSatStatus.STATUS_FIX
            # Set a reasonable covariance if missing
            if msg.position_covariance[0] < 0:
                # ~10m horizontal accuracy — keeps GPS influence gentle
                msg.position_covariance = [
                    100.0, 0.0,  0.0,
                    0.0,  100.0, 0.0,
                    0.0,  0.0,  225.0
                ]
                msg.position_covariance_type = NavSatFix.COVARIANCE_TYPE_DIAGONAL_KNOWN
        self.pub.publish(msg)


def main():
    rclpy.init()
    node = GpsFixRelay()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
