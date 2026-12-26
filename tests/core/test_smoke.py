from custom_components.hydroponics_manager.core.status import Result, ResultStatus, combine


def test_package_imports_without_home_assistant():
    assert combine(1, [Result.valid(1)]).status is ResultStatus.VALID
