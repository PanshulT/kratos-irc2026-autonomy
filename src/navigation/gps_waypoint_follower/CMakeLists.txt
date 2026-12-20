cmake_minimum_required(VERSION 3.8)
project(gps_waypoint_follower)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# Find dependencies
find_package(ament_cmake REQUIRED)

# Install Python Executables
install(
  PROGRAMS
  scripts/gps_waypoint_node.py
  scripts/test_gps_conversion.py
  DESTINATION lib/${PROJECT_NAME}
)

# Install Directories (Launch files)
install(
  DIRECTORY launch
  DESTINATION share/${PROJECT_NAME}
)

ament_package()
