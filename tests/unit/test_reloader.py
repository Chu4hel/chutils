"""Модульные тесты пакета chutils.reloader."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from chutils.reloader import (
    HotReloadManager,
    InMemorySwapper,
    ModuleDependencyResolver,
    ProcessRestarter,
    ReloadReport,
    ReloadStrategy,
    ReloadTransactionTracker,
    RestartStateStore,
    wait_for_port_free,
)


def test_reloader_models() -> None:
    """Проверяет модели данных ReloadStrategy и ReloadReport."""
    assert ReloadStrategy.NONE == "none"
    assert ReloadStrategy.HOT_SWAP == "hot_swap"
    assert ReloadStrategy.GRACEFUL_RESTART == "graceful_restart"

    report = ReloadReport(
        strategy=ReloadStrategy.HOT_SWAP,
        reloaded_modules=["module_a"],
        rebound_services=["svc_b"],
        restart_scheduled=False,
        success=True,
        message="OK",
    )
    assert report.strategy == ReloadStrategy.HOT_SWAP
    assert report.success is True
    assert report.reloaded_modules == ["module_a"]
    assert report.rebound_services == ["svc_b"]


def test_reloader_resolver(tmp_path: Path) -> None:
    """Проверяет ModuleDependencyResolver в автономном режиме."""
    resolver = ModuleDependencyResolver(
        root_dir=tmp_path,
        app_prefixes=("my_app.",),
        restart_markers=("/ui/", "/core/"),
    )

    assert resolver.file_to_module_name("src/my_app/service.py") == "my_app.service"
    assert resolver.file_to_module_name("README.md") is None

    assert resolver.classify_files([]) == ReloadStrategy.NONE
    assert (
        resolver.classify_files(["src/my_app/ui/main_window.py"])
        == ReloadStrategy.GRACEFUL_RESTART
    )
    assert resolver.classify_files(["src/my_app/service.py"]) == ReloadStrategy.HOT_SWAP


def test_reloader_transaction_tracker() -> None:
    """Проверяет работу ReloadTransactionTracker."""
    tracker = ReloadTransactionTracker()
    assert not tracker.is_active
    assert tracker.active_count == 0

    with tracker.transaction():
        assert tracker.is_active
        assert tracker.active_count == 1

    assert not tracker.is_active
    assert tracker.active_count == 0


@pytest.mark.asyncio
async def test_reloader_async_transaction_tracker() -> None:
    """Проверяет асинхронную транзакцию ReloadTransactionTracker."""
    tracker = ReloadTransactionTracker()
    async with tracker.async_transaction():
        assert tracker.is_active
        assert tracker.active_count == 1

    assert not tracker.is_active


def test_reloader_state_store(tmp_path: Path) -> None:
    """Проверяет RestartStateStore."""
    state_file = tmp_path / "state.json"
    store = RestartStateStore(state_file=state_file)

    assert store.get_state() is None
    store.save_state({"session_id": "xyz-123"})
    assert state_file.exists()

    state = store.get_state()
    assert state is not None
    assert state["metadata"]["session_id"] == "xyz-123"

    store.clear_state()
    assert not state_file.exists()
    assert store.get_state() is None


def test_reloader_in_memory_swapper(tmp_path: Path) -> None:
    """Проверяет InMemorySwapper с пользовательскими хуками."""
    resolver = ModuleDependencyResolver(root_dir=tmp_path)
    mock_container = MagicMock()

    class SvcA:
        def __init__(self, val: int = 1) -> None:
            self.val = val

    mock_container.service_a = SvcA()

    rebound_calls: list[str] = []

    def custom_rebind(
        container: object, instances: dict[str, object], reloaded: list[str]
    ) -> list[str]:
        rebound_calls.append("service_a")
        return ["service_a"]

    swapper = InMemorySwapper(
        resolver=resolver,
        container_getter=lambda: mock_container,
        critical_modules=[("my_app.service", "SvcA", "service_a")],
        rebind_hook=custom_rebind,
    )

    with patch("importlib.reload", return_value=None):
        report = swapper.apply_hot_swap(files=["src/my_app/service.py"])

    assert report.strategy == ReloadStrategy.HOT_SWAP
    assert report.success is True
    assert "service_a" in report.rebound_services
    assert "service_a" in rebound_calls


def test_reloader_auto_rollback_on_failure(tmp_path: Path) -> None:
    """Проверяет автоматический транзакционный откат при исключении в importlib.reload."""
    import sys
    import types

    resolver = ModuleDependencyResolver(root_dir=tmp_path)
    mock_container = MagicMock()

    class SvcB:
        def __init__(self, val: int = 100) -> None:
            self.val = val

    orig_inst = SvcB(val=42)
    mock_container.service_b = orig_inst

    fake_mod = types.ModuleType("my_app.service_b")
    fake_mod.SvcB = SvcB  # type: ignore[attr-defined]
    sys.modules["my_app.service_b"] = fake_mod

    try:
        swapper = InMemorySwapper(
            resolver=resolver,
            container_getter=lambda: mock_container,
            critical_modules=[("my_app.service_b", "SvcB", "service_b")],
        )

        with patch(
            "importlib.reload",
            side_effect=SyntaxError("Invalid syntax in modified file"),
        ):
            report = swapper.apply_hot_swap(files=["src/my_app/service_b.py"])

        assert report.strategy == ReloadStrategy.HOT_SWAP
        assert report.success is False
        assert report.rolled_back is True
        assert report.failed_module == "my_app.service_b"
        assert "Invalid syntax" in (report.error or "")
        assert "Hot-Swap отменен" in report.message
        assert mock_container.service_b is orig_inst
        assert mock_container.service_b.val == 42
    finally:
        sys.modules.pop("my_app.service_b", None)


def test_reloader_manual_rollback_to_snapshot(tmp_path: Path) -> None:
    """Проверяет ручной откат к предыдущему стабильному снимку памяти."""
    resolver = ModuleDependencyResolver(root_dir=tmp_path)
    mock_container = MagicMock()

    class SvcC:
        def __init__(self, val: str = "stable_v1") -> None:
            self.val = val

    inst_c = SvcC(val="stable_v1")
    mock_container.service_c = inst_c

    swapper = InMemorySwapper(
        resolver=resolver,
        container_getter=lambda: mock_container,
        critical_modules=[("my_app.service_c", "SvcC", "service_c")],
    )

    assert swapper.can_rollback is False
    early_rb = swapper.rollback_hot_swap()
    assert early_rb.success is False
    assert early_rb.rolled_back is False

    with patch("importlib.reload", return_value=None):
        rep1 = swapper.apply_hot_swap(files=["src/my_app/service_c.py"])
    assert rep1.success is True
    assert swapper.can_rollback is True

    inst_c.val = "mutated_v2"

    rb_rep = swapper.rollback_hot_swap()
    assert rb_rep.success is True
    assert rb_rep.rolled_back is True
    assert inst_c.val == "stable_v1"
    assert swapper.can_rollback is False


def test_reloader_process_restarter(tmp_path: Path) -> None:
    """Проверяет ProcessRestarter."""
    state_file = tmp_path / "restart.json"
    store = RestartStateStore(state_file=state_file)
    tracker = ReloadTransactionTracker()
    restarter = ProcessRestarter(
        state_store=store,
        transaction_tracker=tracker,
        container_getter=lambda: MagicMock(),
        module_name="my_app",
    )

    with patch("asyncio.get_running_loop") as mock_loop_getter:
        mock_loop = MagicMock()
        mock_loop_getter.return_value = mock_loop

        report = restarter.schedule_graceful_restart(delay_sec=0.2)
        assert report.strategy == ReloadStrategy.GRACEFUL_RESTART
        assert report.restart_scheduled is True
        assert restarter.is_restart_in_progress is True
        assert mock_loop.create_task.called


def test_reloader_manager_facade(tmp_path: Path) -> None:
    """Проверяет высокоуровневый фасад HotReloadManager и ленивый экспорт из chutils."""
    import chutils

    assert chutils.HotReloadManager is HotReloadManager

    state_file = tmp_path / "marker.json"
    manager = HotReloadManager(
        root_dir=tmp_path,
        state_file=state_file,
    )

    with manager.transaction():
        assert manager.is_transaction_active
    assert not manager.is_transaction_active

    manager.save_restart_state({"step": 1})
    state = manager.get_restart_state()
    assert state is not None
    assert state["metadata"]["step"] == 1
    manager.clear_restart_state()
    assert manager.get_restart_state() is None

    assert manager.classify_files([]) == ReloadStrategy.NONE
    rep_none = manager.execute_reload_strategy(ReloadStrategy.NONE)
    assert rep_none.strategy == ReloadStrategy.NONE
    assert rep_none.success is True

    assert manager.wait_for_port(port=0, timeout=1.0) is True
    assert wait_for_port_free(port=0, timeout=1.0) is True
