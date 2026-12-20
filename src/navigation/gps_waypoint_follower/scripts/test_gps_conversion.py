#!/usr/bin/env python3
"""
GPS conversion test using REAL Pixhawk GPS.

Subscribes to /mavros/global_position/global to get the rover's
actual GPS coordinates, then sends GPS goals at known distances
and verifies the map-frame conversion.

Requires: MAVROS running with Pixhawk connected.
Optional: Real localization stack for TF, otherwise publishes static TF.

Usage:
  Terminal 1:  ros2 run gps_waypoint_follower gps_waypoint_node.py
  Terminal 2:  ros2 run gps_waypoint_follower test_gps_conversion.py
"""
import math
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy

from std_msgs.msg import Float64
from geometry_msgs.msg import PoseStamped
from sensor_msgs.msg import NavSatFix
from tf2_ros import StaticTransformBroadcaster
from geometry_msgs.msg import TransformStamped

EARTH_RADIUS = 6371000.0

# Test cases: (description, distance_north_m, distance_east_m)
TEST_CASES = [
    ("100m North",            100.0,    0.0),
    ("50m East",                0.0,   50.0),
    ("100m North + 100m East", 100.0,  100.0),
    ("75m South",             -75.0,    0.0),
    ("200m NW (200N, -150E)",  200.0, -150.0),
]


def meters_to_gps_offset(north_m, east_m, origin_lat):
    d_lat = north_m / EARTH_RADIUS
    d_lon = east_m / (EARTH_RADIUS * math.cos(math.radians(origin_lat)))
    return math.degrees(d_lat), math.degrees(d_lon)


class TestGPSConversion(Node):
    def __init__(self):
        super().__init__('test_gps_conversion')

        sensor_qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            history=HistoryPolicy.KEEP_LAST,
            depth=1
        )

        # Subscribe to REAL Pixhawk GPS
        self.create_subscription(
            NavSatFix, '/mavros/global_position/global',
            self._gps_cb, sensor_qos
        )

        # Subscribe to REAL compass heading
        self.create_subscription(
            Float64, '/mavros/global_position/compass_hdg',
            self._compass_cb, sensor_qos
        )

        # Goal publisher
        self.goal_pub = self.create_publisher(NavSatFix, '/gps_goal', 10)

        # Subscribe to converted goal from the node
        self.converted_sub = self.create_subscription(
            PoseStamped, '/gps_waypoint/converted_goal',
            self._converted_cb, 10
        )

        # Static TF: map → base_link (in case real localization isn't running)
        self.tf_br = StaticTransformBroadcaster(self)
        t = TransformStamped()
        t.header.stamp = self.get_clock().now().to_msg()
        t.header.frame_id = 'map'
        t.child_frame_id = 'base_link'
        t.transform.rotation.w = 1.0
        self.tf_br.sendTransform(t)

        # State
        self.origin_lat = None
        self.origin_lon = None
        self.compass_heading = None
        self.origin_captured = False
        self.test_idx = -1
        self.results = []
        self.waiting_for_result = False
        self.current_expected = (0.0, 0.0)
        self.current_desc = ""
        self.done = False

        self.create_timer(1.0, self._tick)
        self.get_logger().info('Waiting for real Pixhawk GPS fix...')

    def _gps_cb(self, msg: NavSatFix):
        if not self.origin_captured and abs(msg.latitude) > 0.01:
            self.origin_lat = msg.latitude
            self.origin_lon = msg.longitude

    def _compass_cb(self, msg: Float64):
        if not self.origin_captured:
            self.compass_heading = msg.data

    def _tick(self):
        if self.done:
            return

        # Wait for real GPS + compass
        if not self.origin_captured:
            if self.origin_lat is None:
                self.get_logger().info(
                    '⏳ Waiting for GPS fix on /mavros/global_position/global...',
                    throttle_duration_sec=3
                )
                return
            if self.compass_heading is None:
                self.get_logger().info(
                    '⏳ Waiting for compass on /mavros/global_position/compass_hdg...',
                    throttle_duration_sec=3
                )
                return

            self.origin_captured = True
            self.get_logger().info(
                '┌─────────────────────────────────────────────┐')
            self.get_logger().info(
                f'│  📡 Real GPS: ({self.origin_lat:.7f}, {self.origin_lon:.7f})')
            self.get_logger().info(
                f'│  🧭 Compass: {self.compass_heading:.1f}°')
            self.get_logger().info(
                '└─────────────────────────────────────────────┘')
            self.get_logger().info(
                'Waiting 3s for gps_waypoint_node to set origin...')
            self.wait_ticks = 0
            return

        # Wait a few seconds for the gps_waypoint_node to capture origin
        if hasattr(self, 'wait_ticks') and self.wait_ticks < 3:
            self.wait_ticks += 1
            return

        # Start or continue tests
        if not self.waiting_for_result:
            self.test_idx += 1
            if self.test_idx < len(TEST_CASES):
                self._send_next_test()
            else:
                self._print_results()
                self.done = True

    def _send_next_test(self):
        desc, north_m, east_m = TEST_CASES[self.test_idx]
        self.current_desc = desc

        d_lat_deg, d_lon_deg = meters_to_gps_offset(
            north_m, east_m, self.origin_lat
        )
        target_lat = self.origin_lat + d_lat_deg
        target_lon = self.origin_lon + d_lon_deg

        # Expected map coords depend on compass heading
        h = math.radians(self.compass_heading)
        exp_x = east_m * math.sin(h) + north_m * math.cos(h)
        exp_y = -east_m * math.cos(h) + north_m * math.sin(h)
        self.current_expected = (exp_x, exp_y)

        self.get_logger().info(
            f'━━━ Test {self.test_idx + 1}/{len(TEST_CASES)}: {desc} ━━━'
        )
        self.get_logger().info(
            f'  GPS goal: ({target_lat:.7f}, {target_lon:.7f})'
        )
        self.get_logger().info(
            f'  Expected map: ({exp_x:.2f}, {exp_y:.2f})'
        )

        goal = NavSatFix()
        goal.latitude = target_lat
        goal.longitude = target_lon
        self.goal_pub.publish(goal)
        self.waiting_for_result = True

    def _converted_cb(self, msg: PoseStamped):
        if not self.waiting_for_result:
            return

        actual_x = msg.pose.position.x
        actual_y = msg.pose.position.y
        exp_x, exp_y = self.current_expected

        error = math.sqrt((actual_x - exp_x)**2 + (actual_y - exp_y)**2)
        passed = error < 2.0  # 2m tolerance for real GPS jitter

        status = "✅ PASS" if passed else "❌ FAIL"
        self.get_logger().info(f'  Actual map:   ({actual_x:.2f}, {actual_y:.2f})')
        self.get_logger().info(f'  Error: {error:.3f}m  {status}')

        self.results.append({
            'desc': self.current_desc,
            'expected': (exp_x, exp_y),
            'actual': (actual_x, actual_y),
            'error': error,
            'passed': passed,
        })
        self.waiting_for_result = False

    def _print_results(self):
        self.get_logger().info('')
        self.get_logger().info('╔══════════════════════════════════════════════╗')
        self.get_logger().info('║     TEST RESULTS (Real Pixhawk GPS)         ║')
        self.get_logger().info('╠══════════════════════════════════════════════╣')

        all_pass = True
        for r in self.results:
            s = "✅" if r['passed'] else "❌"
            self.get_logger().info(
                f'║ {s} {r["desc"]:<30s} err={r["error"]:.3f}m ║'
            )
            if not r['passed']:
                all_pass = False

        self.get_logger().info('╠══════════════════════════════════════════════╣')
        if all_pass:
            self.get_logger().info('║        ALL TESTS PASSED ✅                  ║')
        else:
            self.get_logger().info('║        SOME TESTS FAILED ❌                 ║')
        self.get_logger().info('╚══════════════════════════════════════════════╝')


def main(args=None):
    rclpy.init(args=args)
    node = TestGPSConversion()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
