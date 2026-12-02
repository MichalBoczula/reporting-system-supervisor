from importlib.metadata import distribution

import reporting_system_supervisor


def test_distribution_includes_importable_package() -> None:
    package = distribution("reporting-system-supervisor")

    assert package.metadata["Name"] == "reporting-system-supervisor"
    assert reporting_system_supervisor.__spec__ is not None
