import pytest

from chutils import env
from chutils.env import is_package_installed, require_dependency
from chutils.exceptions import OptionalDependencyError


def test_is_package_installed_detects_installed_and_missing() -> None:
    assert is_package_installed("json") is True
    assert is_package_installed("definitely_missing_package_chutils_test") is False


def test_is_package_installed_handles_broken_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name: (_ for _ in ()).throw(ValueError("broken")))
    assert is_package_installed("json") is False


def test_require_dependency_passes_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "_is_installed", lambda name: False)
    require_dependency("nonexistent-package", available=True)


def test_require_dependency_raises_with_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "_is_installed", lambda name: False)

    with pytest.raises(OptionalDependencyError) as exc_info:
        require_dependency("httpx", extra="http")

    error = exc_info.value
    assert "httpx" in str(error)
    assert error.context["dependency"] == "httpx"
    assert error.hint is not None
    assert "pip install chutils[http]" in error.hint


def test_require_dependency_uses_custom_message_and_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "_is_installed", lambda name: False)

    with pytest.raises(OptionalDependencyError) as exc_info:
        require_dependency(
            "pyyaml",
            message="Нужен PyYAML.",
            hint="Поставьте PyYAML вручную.",
        )

    error = exc_info.value
    assert "Нужен PyYAML." in str(error)
    assert error.hint == "Поставьте PyYAML вручную."
    assert error.context["dependency"] == "pyyaml"
