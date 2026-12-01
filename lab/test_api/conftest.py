"""pytest settings for the test-API's tests."""


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "process: starts the command as a child process, which takes longer"
    )
