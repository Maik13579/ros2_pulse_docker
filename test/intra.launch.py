"""Load real C++ talker/listener components with intra-process communication."""

from launch import LaunchDescription
from launch_ros.actions import ComposableNodeContainer
from launch_ros.descriptions import ComposableNode


def generate_launch_description():
    components = [ComposableNode(
        package="composition", plugin=plugin, name=name,
        namespace="/pulse_intra", remappings=[("chatter", "/pulse_intra/chatter")],
        extra_arguments=[{"use_intra_process_comms": True}])
        for plugin, name in (("composition::Talker", "talker"),
                             ("composition::Listener", "listener_a"),
                             ("composition::Listener", "listener_b"))]
    return LaunchDescription([ComposableNodeContainer(
        name="components", namespace="/pulse_intra", package="rclcpp_components",
        executable="component_container", composable_node_descriptions=components,
        output="screen")])
