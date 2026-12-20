#!/usr/bin/env python3
"""
GPS Waypoint Follower Node for ARC Competition

Subscribes to GPS goals via a ROS2 topic, converts GPS (lat, lon)
to map-frame (x, y) using auto-origin from Pixhawk GPS fix and
compass heading alignment, then sends NavigateToPose goals to Nav2.

Test with:
  ros2 topic pub /gps_goal sensor_msgs/msg/NavSatFix \
    "{latitude: 28.6139, longitude: 77.2090}" --once
"""
import math

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.duration import Duration
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy

from std_msgs.msg import String, Float64
from geometry_msgs.msg import PoseStamped
from sensor_msgs.msg import NavSatFix
from nav2_msgs.action import NavigateToPose
from tf2_ros import Buffer, TransformListener

# Earth radius in meters (WGS84 mean)
EARTH_RADIUS = 6371000.0


class GPSWaypointNode(Node):
    def __init__(self):
        super().__init__('gps_waypoint_node')

        # ── Parameters ──────────────────────────────────────────────
        self.declare_parameter('map_frame', 'map')
        self.declare_parameter('base_frame', 'base_link')
        self.declare_parameter('gps_topic', '/mavros/global_position/global')
        self.declare_parameter('compass_topic',
                               '/mavros/global_position/compass_hdg')

        self.map_frame = self.get_parameter('map_frame').value
        self.base_frame = self.get_parameter('base_frame').value
        self.gps_topic = self.get_parameter('gps_topic').value
        self.compass_topic = self.get_parameter('compass_topic').value

        # ── GPS Origin State ────────────────────────────────────────
        self.origin_lat = None
        self.origin_lon = None
        self.origin_heading_deg = None   # compass heading at origin time
        self.origin_map_x = None         # robot map-frame x at origin time
        self.origin_map_y = None         # robot map-frame y at origin time
        self.origin_set = False

        # Latest sensor readings
        self.latest_gps = None
        self.latest_heading_deg = None

        # ── TF2 ─────────────────────────────────────────────────────
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        # ── Subscribers ─────────────────────────────────────────────
        sensor_qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            history=HistoryPolicy.KEEP_LAST,
            depth=1
        )

        # Pixhawk GPS fix (for auto-origin)
        self.create_subscription(
            NavSatFix, self.gps_topic,
            self._gps_cb, sensor_qos
        )
        # Pixhawk compass heading
        self.create_subscription(
            Float64, self.compass_topic,
            self._compass_cb, sensor_qos
        )
        # GPS goal input — publish a NavSatFix here to send a goal
        self.create_subscription(
            NavSatFix, '/gps_goal',
            self._gps_goal_cb, 10
        )

        # ── Publishers ──────────────────────────────────────────────
        self.status_pub = self.create_publisher(
            String, '/gps_waypoint/status', 10
        )
        self.converted_goal_pub = self.create_publisher(
            PoseStamped, '/gps_waypoint/converted_goal', 10
        )

        # ── Nav2 Action Client ──────────────────────────────────────
        self.nav2_client = ActionClient(
            self, NavigateToPose, 'navigate_to_pose'
        )
        self.nav2_goal_handle = None
        self.navigating = False

        # Periodic origin check log
        self.create_timer(3.0, self._check_origin_status)

        self.get_logger().info(
            '╔══════════════════════════════════════════════╗')
        self.get_logger().info(
            '║   GPS Waypoint Follower Node Started         ║')
        self.get_logger().info(
            '╚══════════════════════════════════════════════╝')
        self.get_logger().info(
            f'  GPS topic   : {self.gps_topic}')
        self.get_logger().info(
            f'  Compass     : {self.compass_topic}')
        self.get_logger().info(
            f'  Goal topic  : /gps_goal  (NavSatFix)')

    # ════════════════════════════════════════════════════════════════
    #  SENSOR CALLBACKS
    # ════════════════════════════════════════════════════════════════

    def _gps_cb(self, msg: NavSatFix):
        """Store latest GPS fix and try to set origin."""
        self.latest_gps = msg
        if not self.origin_set:
            self._try_set_origin()

    def _compass_cb(self, msg: Float64):
        """Store latest compass heading (degrees, 0=N, CW)."""
        self.latest_heading_deg = msg.data
        if not self.origin_set:
            self._try_set_origin()

    def _gps_goal_cb(self, msg: NavSatFix):
        """Receive a GPS goal, convert to map frame, send to Nav2."""
        lat = msg.latitude
        lon = msg.longitude

        self.get_logger().info(
            f'🎯 GPS goal received → lat={lat:.7f}, lon={lon:.7f}'
        )

        result = self.gps_to_map(lat, lon)
        if result is None:
            self.get_logger().error(
                '❌ Cannot convert GPS: origin not set yet!'
            )
            return

        map_x, map_y = result
        self.get_logger().info(
            f'📍 Converted to map frame: ({map_x:.3f}, {map_y:.3f})'
        )
        self._publish_status(
            f'GPS({lat:.6f},{lon:.6f}) → map({map_x:.2f},{map_y:.2f})'
        )

        # Publish converted goal for testing / visualization
        pose = PoseStamped()
        pose.header.frame_id = self.map_frame
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.pose.position.x = map_x
        pose.pose.position.y = map_y
        self.converted_goal_pub.publish(pose)

        self._send_nav2_goal(map_x, map_y)

    # ════════════════════════════════════════════════════════════════
    #  GPS ORIGIN AUTO-CAPTURE
    # ════════════════════════════════════════════════════════════════

    def _try_set_origin(self):
        """Set GPS origin once we have GPS fix + compass + TF."""
        if self.origin_set:
            return
        if self.latest_gps is None or self.latest_heading_deg is None:
            return

        lat = self.latest_gps.latitude
        lon = self.latest_gps.longitude
        if abs(lat) < 0.01 and abs(lon) < 0.01:
            return  # invalid / zeroed fix

        # Try to get robot's current map position from TF
        try:
            t = self.tf_buffer.lookup_transform(
                self.map_frame, self.base_frame,
                rclpy.time.Time(),
                timeout=Duration(seconds=0.5)
            )
            map_x = t.transform.translation.x
            map_y = t.transform.translation.y
        except Exception:
            self.get_logger().warn(
                'Waiting for TF (map→base_link) to set origin...',
                throttle_duration_sec=5
            )
            return

        # Lock in the origin
        self.origin_lat = lat
        self.origin_lon = lon
        self.origin_heading_deg = self.latest_heading_deg
        self.origin_map_x = map_x
        self.origin_map_y = map_y
        self.origin_set = True

        self.get_logger().info(
            '┌─────────────────────────────────────────────┐')
        self.get_logger().info(
            '│         ✅ GPS ORIGIN SET                    │')
        self.get_logger().info(
            f'│  Lat: {self.origin_lat:.7f}  Lon: {self.origin_lon:.7f}')
        self.get_logger().info(
            f'│  Compass heading: {self.origin_heading_deg:.1f}°')
        self.get_logger().info(
            f'│  Map position: ({self.origin_map_x:.2f}, '
            f'{self.origin_map_y:.2f})')
        self.get_logger().info(
            '└─────────────────────────────────────────────┘')

    def _check_origin_status(self):
        if not self.origin_set:
            parts = []
            if self.latest_gps is None:
                parts.append('GPS fix')
            if self.latest_heading_deg is None:
                parts.append('compass heading')
            if parts:
                self.get_logger().info(
                    f'⏳ Waiting for: {", ".join(parts)}',
                    throttle_duration_sec=5
                )

    # ════════════════════════════════════════════════════════════════
    #  GPS → MAP COORDINATE CONVERSION
    # ════════════════════════════════════════════════════════════════

    def gps_to_map(self, lat: float, lon: float):
        """
        Convert GPS (lat, lon) → map-frame (x, y).

        1. GPS → local ENU (East, North) relative to origin
        2. Rotate by compass heading to align with map frame
        3. Add initial robot map position offset

        Returns (map_x, map_y) or None if origin not set.
        """
        if not self.origin_set:
            return None

        # Step 1: GPS → local ENU (meters)
        d_lat = math.radians(lat - self.origin_lat)
        d_lon = math.radians(lon - self.origin_lon)
        cos_lat = math.cos(math.radians(self.origin_lat))

        east = EARTH_RADIUS * d_lon * cos_lat    # + East
        north = EARTH_RADIUS * d_lat              # + North

        # Step 2: Rotate ENU → map frame
        # Compass heading = degrees CW from true North
        # Map frame X aligns with robot's initial forward = compass heading
        heading_rad = math.radians(self.origin_heading_deg)
        map_dx = east * math.sin(heading_rad) + north * math.cos(heading_rad)
        map_dy = -east * math.cos(heading_rad) + north * math.sin(heading_rad)

        # Step 3: Add initial map position offset
        map_x = self.origin_map_x + map_dx
        map_y = self.origin_map_y + map_dy

        return map_x, map_y

    # ════════════════════════════════════════════════════════════════
    #  NAV2
    # ════════════════════════════════════════════════════════════════

    def _send_nav2_goal(self, x: float, y: float):
        """Send a NavigateToPose goal to Nav2."""
        if not self.nav2_client.server_is_ready():
            self.get_logger().warn('Nav2 not ready, waiting (5s)...')
            if not self.nav2_client.wait_for_server(timeout_sec=5.0):
                self.get_logger().error('Nav2 action server not available!')
                return

        # Cancel any existing goal
        if self.nav2_goal_handle is not None:
            self.get_logger().info('Cancelling previous Nav2 goal...')
            self.nav2_goal_handle.cancel_goal_async()
            self.nav2_goal_handle = None

        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = self.map_frame
        goal.pose.header.stamp = self.get_clock().now().to_msg()
        goal.pose.pose.position.x = x
        goal.pose.pose.position.y = y
        goal.pose.pose.position.z = 0.0
        goal.pose.pose.orientation.w = 1.0

        self.get_logger().info(f'🚀 Sending Nav2 goal → ({x:.2f}, {y:.2f})')
        self.navigating = True

        future = self.nav2_client.send_goal_async(
            goal, feedback_callback=self._nav2_feedback_cb
        )
        future.add_done_callback(self._nav2_goal_response_cb)

    def _nav2_goal_response_cb(self, future):
        self.nav2_goal_handle = future.result()
        if not self.nav2_goal_handle.accepted:
            self.get_logger().error('Nav2 goal REJECTED')
            self.navigating = False
            return
        self.get_logger().info('Nav2 goal ACCEPTED ✓')
        result_future = self.nav2_goal_handle.get_result_async()
        result_future.add_done_callback(self._nav2_result_cb)

    def _nav2_feedback_cb(self, feedback_msg):
        remaining = feedback_msg.feedback.distance_remaining
        self.get_logger().info(
            f'  Nav2 distance remaining: {remaining:.1f}m',
            throttle_duration_sec=3
        )

    def _nav2_result_cb(self, future):
        status = future.result().status
        self.navigating = False
        self.nav2_goal_handle = None

        if status == 4:  # SUCCEEDED
            self.get_logger().info('✅ Nav2 goal REACHED')
            self._publish_status('REACHED')
        elif status == 5:
            self.get_logger().info('Nav2 goal CANCELED')
        elif status == 6:
            self.get_logger().error('Nav2 goal ABORTED')
        else:
            self.get_logger().error(f'Nav2 failed (status={status})')

    # ════════════════════════════════════════════════════════════════
    #  UTILITY
    # ════════════════════════════════════════════════════════════════

    def _publish_status(self, text: str):
        msg = String()
        msg.data = text
        self.status_pub.publish(msg)


def main(args=None):
    rclpy.init(args=args)
    node = GPSWaypointNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
