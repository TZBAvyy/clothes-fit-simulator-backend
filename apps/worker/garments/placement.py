from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Placement:
    """Where the panels start in 3D, in cm. This may come from the body; panel sizes never do."""

    neck_y: float
    arm_angle_deg: float
    arm_centre: tuple[float, float]  # a point (x, y) on the middle line of the +x upper arm
    arm_half_thickness: float
    front_z: float = 25.0
    back_z: float = -20.0


# Close to the mean body. Used where no body exists yet.
DEFAULT_PLACEMENT = Placement(150.0, 45.0, arm_centre=(27.0, 128.0), arm_half_thickness=5.0)
