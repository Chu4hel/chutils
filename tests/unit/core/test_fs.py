import json
from pathlib import Path

import pytest

from chutils.exceptions import PathTraversalError
from chutils.fs import (
    atomic_write,
    cleanup_paths,
    ensure_dir,
    remove_path,
    resolve_safe_path,
    safe_filename,
    zip_folder,
)


def test_resolve_safe_path_valid(tmp_path):
    """Проверка корректного разрешения пути."""
    base = tmp_path / "app"
    base.mkdir()

    target = "data/config.json"
    result = resolve_safe_path(target, base)

    assert result.is_absolute()
    assert str(result).endswith(
        Path(target).as_posix() if "/" in str(result) else str(Path(target))
    )
    assert str(base) in str(result)


def test_resolve_safe_path_traversal(tmp_path):
    """Проверка защиты от Path Traversal."""
    base = tmp_path / "app"
    base.mkdir()

    # Попытка выйти вверх
    target = "../../etc/passwd"

    with pytest.raises(PathTraversalError) as excinfo:
        resolve_safe_path(target, base)

    assert "Обнаружена попытка выхода" in str(excinfo.value)
    assert excinfo.value.context["attempted_path"] == target
    assert excinfo.value.context["base_path"] == str(base)


def test_ensure_dir_str(tmp_path):
    """Проверка создания директории из строки."""
    target = tmp_path / "test_dir_str"
    assert not target.exists()

    result = ensure_dir(str(target))

    assert target.exists()
    assert target.is_dir()
    assert isinstance(result, Path)
    assert result == target


def test_ensure_dir_path(tmp_path):
    """Проверка создания директории из объекта Path."""
    target = tmp_path / "test_dir_path"
    assert not target.exists()

    result = ensure_dir(target)

    assert target.exists()
    assert target.is_dir()
    assert result == target


def test_ensure_dir_nested(tmp_path):
    """Проверка создания вложенных директорий."""
    target = tmp_path / "a" / "b" / "c"
    assert not target.exists()

    result = ensure_dir(target)

    assert target.exists()
    assert target.is_dir()
    assert result == target


def test_ensure_dir_exists(tmp_path):
    """Проверка идемпотентности (директория уже существует)."""
    target = tmp_path / "existing_dir"
    target.mkdir()
    assert target.exists()

    result = ensure_dir(target)

    assert target.exists()
    assert target.is_dir()
    assert result == target


def test_atomic_write_text(tmp_path):
    """Проверка атомарной записи текста."""
    target = tmp_path / "test.txt"
    data = "Hello, World!"

    atomic_write(target, data)

    assert target.exists()
    assert target.read_text(encoding="utf-8") == data


def test_atomic_write_bytes(tmp_path):
    """Проверка атомарной записи байт."""
    target = tmp_path / "test.bin"
    data = b"\x00\x01\x02\x03"

    atomic_write(target, data, mode="wb")

    assert target.exists()
    assert target.read_bytes() == data


def test_atomic_write_json(tmp_path):
    """Проверка авто-сериализации JSON."""
    target = tmp_path / "test.json"
    data = {"key": "value", "list": [1, 2, 3]}

    atomic_write(target, data)

    assert target.exists()
    assert json.loads(target.read_text(encoding="utf-8")) == data


def test_atomic_write_yaml(tmp_path):
    """Проверка авто-сериализации YAML."""
    target = tmp_path / "test.yaml"
    data = {"key": "value", "nested": {"a": 1}}

    atomic_write(target, data)

    assert target.exists()
    import yaml

    assert yaml.safe_load(target.read_text(encoding="utf-8")) == data


def test_atomic_write_failure(tmp_path, monkeypatch):
    """Проверка устойчивости к ошибкам."""
    target = tmp_path / "fail.json"

    # Мокаем json.dump так, чтобы он кидал ошибку
    def mock_dump(*args, **kwargs):
        raise OSError("Simulated write failure")

    with pytest.raises(IOError, match="Simulated write failure"):
        monkeypatch.setattr("json.dump", mock_dump)
        atomic_write(target, {"a": 1})

    # Проверяем, что целевой файл не создался (или не изменился, если бы существовал)
    assert not target.exists()

    # Проверяем, что в директории нет временных файлов .tmp
    temp_files = list(tmp_path.glob("*.tmp"))
    assert len(temp_files) == 0


def test_atomic_write_retries_on_permission_error(tmp_path, monkeypatch):
    """Проверка успешного повтора atomic_write при временной PermissionError."""
    import os

    target = tmp_path / "retry.json"
    real_replace = os.replace
    attempts = 0

    def flaky_replace(src, dst):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("WinError 5: Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr("os.replace", flaky_replace)
    monkeypatch.setattr("time.sleep", lambda _: None)

    atomic_write(target, {"ok": True}, retries=3, delay=0.01)

    assert attempts == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_permission_error_exhausted(tmp_path, monkeypatch):
    """Проверка проброса PermissionError и очистки .tmp после исчерпания попыток."""
    target = tmp_path / "locked.txt"
    attempts = 0

    def always_locked(src, dst):
        nonlocal attempts
        attempts += 1
        raise PermissionError("WinError 5: Access is denied")

    monkeypatch.setattr("os.replace", always_locked)
    monkeypatch.setattr("time.sleep", lambda _: None)

    with pytest.raises(PermissionError, match="Access is denied"):
        atomic_write(target, "data", retries=2, delay=0.01)

    assert attempts == 3
    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_no_retry_on_other_oserror(tmp_path, monkeypatch):
    """Проверка отсутствия ретраев для других ошибок, отличных от PermissionError."""
    target = tmp_path / "other_err.txt"
    attempts = 0

    def fail_other(src, dst):
        nonlocal attempts
        attempts += 1
        raise FileNotFoundError("Parent missing")

    monkeypatch.setattr("os.replace", fail_other)
    monkeypatch.setattr("time.sleep", lambda _: None)

    with pytest.raises(FileNotFoundError, match="Parent missing"):
        atomic_write(target, "data", retries=3, delay=0.01)

    assert attempts == 1
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_replace_failure_keeps_reused_fd_open(tmp_path, monkeypatch):
    """Проверка, что ошибка os.replace не закрывает переиспользованный fd."""
    import os
    import tempfile

    # Прогрев ленивого импорта в _replace_with_retry, чтобы он не открывал
    # файлы между закрытием временного fd и его переиспользованием ниже.
    import chutils.decorators  # noqa: F401

    target = tmp_path / "target.txt"
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("sentinel", encoding="utf-8")

    captured = {}
    real_mkstemp = tempfile.mkstemp

    def capturing_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        captured["fd"] = fd
        return fd, path

    reused = {}

    def failing_replace(src, dst):
        # Временный дескриптор уже закрыт, поэтому открытие другого файла
        # обычно переиспользует его номер.
        reused["fd"] = os.open(sentinel, os.O_RDONLY)
        raise OSError("Simulated replace failure")

    monkeypatch.setattr(tempfile, "mkstemp", capturing_mkstemp)
    monkeypatch.setattr("os.replace", failing_replace)

    try:
        with pytest.raises(OSError, match="Simulated replace failure"):
            atomic_write(target, "data", retries=0)

        assert reused["fd"] == captured["fd"]
        # Очистка не должна была закрыть переиспользованный дескриптор.
        os.fstat(reused["fd"])
    finally:
        if "fd" in reused:
            try:
                os.close(reused["fd"])
            except OSError:
                pass

    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_keyboard_interrupt_closes_fd(tmp_path, monkeypatch):
    """Проверка, что прерывание записи закрывает fd и удаляет временный файл."""
    import os
    import tempfile

    import chutils.fs

    target = tmp_path / "target.json"
    captured = {}
    real_mkstemp = tempfile.mkstemp

    def capturing_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        captured["fd"] = fd
        return fd, path

    def interrupting_dump(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(tempfile, "mkstemp", capturing_mkstemp)
    monkeypatch.setattr(chutils.fs.json, "dump", interrupting_dump)

    with pytest.raises(KeyboardInterrupt):
        atomic_write(target, {"a": 1})

    # При closefd=False выход из with не закрывает дескриптор,
    # поэтому это должна сделать очистка атомарной записи.
    with pytest.raises(OSError):
        os.fstat(captured["fd"])

    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_cleanup_failure_keeps_original_error(tmp_path, monkeypatch):
    """Проверка, что ошибка удаления временного файла не маскирует исходную."""
    target = tmp_path / "target.txt"

    def failing_replace(src, dst):
        raise OSError("Simulated replace failure")

    def failing_unlink(self, missing_ok=False):
        raise PermissionError("Simulated cleanup failure")

    monkeypatch.setattr("os.replace", failing_replace)
    monkeypatch.setattr(Path, "unlink", failing_unlink)

    with pytest.raises(OSError, match="Simulated replace failure") as excinfo:
        atomic_write(target, "data", retries=0)

    # Ошибка очистки доступна для диагностики, но не подменяет исходную.
    notes = getattr(excinfo.value, "__notes__", [])
    assert any("Simulated cleanup failure" in note for note in notes)
    assert not target.exists()

    # Временный файл остался из-за смоделированной ошибки очистки;
    # удаляем его настоящим unlink в обход monkeypatch.
    import os

    for leftover in tmp_path.glob("*.tmp"):
        os.unlink(leftover)


def test_atomic_write_close_failure_keeps_original_error_and_cleans_up(
    tmp_path, monkeypatch
):
    """Сбой os.close при ошибке записи не маскирует исходную ошибку и не мешает очистке."""
    import os
    import tempfile

    target = tmp_path / "target.json"
    real_close = os.close
    real_mkstemp = tempfile.mkstemp
    captured = {}

    def capturing_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        captured["fd"] = fd
        return fd, path

    def failing_close(fd):
        # Закрываем реальный дескриптор, чтобы временный файл можно было
        # удалить на Windows, но сообщаем о сбое закрытия.
        real_close(fd)
        raise OSError("Simulated close failure")

    class BrokenLogger:
        def warning(self, *args, **kwargs):
            raise RuntimeError("Simulated logging failure")

    monkeypatch.setattr(tempfile, "mkstemp", capturing_mkstemp)
    monkeypatch.setattr("os.close", failing_close)
    monkeypatch.setattr("chutils.fs.logger", BrokenLogger())

    try:
        with pytest.raises(TypeError) as excinfo:
            atomic_write(target, {"bad": object()})

        notes = getattr(excinfo.value, "__notes__", [])
        assert any("Simulated close failure" in note for note in notes)
        assert not target.exists()
        assert list(tmp_path.glob("*.tmp")) == []
    finally:
        monkeypatch.undo()
        if "fd" in captured:
            try:
                real_close(captured["fd"])
            except OSError:
                pass


def test_atomic_write_broken_logger_does_not_mask_original_error(
    tmp_path, monkeypatch
):
    """Сбой logging-обработчика не маскирует исходную ошибку и не мешает заметкам."""
    import os

    target = tmp_path / "target.txt"

    def failing_replace(src, dst):
        raise OSError("Simulated replace failure")

    def failing_unlink(self, missing_ok=False):
        raise PermissionError("Simulated cleanup failure")

    class BrokenLogger:
        def warning(self, *args, **kwargs):
            raise RuntimeError("Simulated logging failure")

    monkeypatch.setattr("os.replace", failing_replace)
    monkeypatch.setattr(Path, "unlink", failing_unlink)
    monkeypatch.setattr("chutils.fs.logger", BrokenLogger())

    try:
        with pytest.raises(OSError, match="Simulated replace failure") as excinfo:
            atomic_write(target, "data", retries=0)

        notes = getattr(excinfo.value, "__notes__", [])
        assert any("Simulated cleanup failure" in note for note in notes)
    finally:
        monkeypatch.undo()
        for leftover in tmp_path.glob("*.tmp"):
            os.unlink(leftover)


def test_get_temp_file(tmp_path):
    """Проверка контекстного менеджера временных файлов."""
    from chutils.fs import get_temp_file

    with get_temp_file(suffix=".test") as temp_path:
        assert isinstance(temp_path, Path)
        assert temp_path.exists()
        assert temp_path.suffix == ".test"

        # Проверяем запись
        temp_path.write_text("temp data")
        assert temp_path.read_text() == "temp data"

    # После выхода из блока файл должен быть удален
    assert not temp_path.exists()


def test_get_temp_file_exception(tmp_path):
    """Проверка удаления временного файла при исключении."""
    from chutils.fs import get_temp_file

    try:
        with get_temp_file() as temp_path:
            assert temp_path.exists()
            raise RuntimeError("Test error")
    except RuntimeError:
        pass

    assert not temp_path.exists()


def test_remove_path_success(tmp_path):
    """Проверка успешного удаления файла и папки."""
    # Файл
    f = tmp_path / "test.txt"
    f.write_text("data")
    assert f.exists()
    assert remove_path(f) is True
    assert not f.exists()

    # Папка
    d = tmp_path / "test_dir"
    d.mkdir()
    (d / "sub.txt").write_text("sub")
    assert d.exists()
    assert remove_path(d) is True
    assert not d.exists()

    # Несуществующий путь
    assert remove_path(tmp_path / "nonexistent") is True


def test_remove_path_retries(tmp_path, monkeypatch):
    """Проверка повторных попыток удаления при OSError."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    call_count = 0
    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    success = remove_path(f, retries=3, delay=0.01)
    assert success is True
    assert not f.exists()
    assert call_count == 3


def test_remove_path_dir_retries(tmp_path, monkeypatch):
    """Проверка повторных попыток удаления директории при OSError."""
    d = tmp_path / "test_dir"
    d.mkdir()

    call_count = 0
    import shutil

    original_rmtree = shutil.rmtree

    def mock_rmtree(path, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise OSError("Locked")
        original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", mock_rmtree)

    success = remove_path(d, retries=3, delay=0.01)
    assert success is True
    assert not d.exists()
    assert call_count == 3


def test_remove_path_on_locked_raise(tmp_path, monkeypatch):
    """Проверка on_locked='raise'."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "test.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    with pytest.raises(OSError, match="Locked"):
        remove_path(f, retries=2, delay=0.01, on_locked="raise")


def test_remove_path_on_locked_warn(tmp_path, monkeypatch):
    """Проверка on_locked='warn'."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "test.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    success = remove_path(f, retries=2, delay=0.01, on_locked="warn")
    assert success is False
    assert f.exists()


def test_remove_path_on_locked_rename_orphan(tmp_path, monkeypatch):
    """Проверка on_locked='rename_orphan'."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "test.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    success = remove_path(f, retries=2, delay=0.01, on_locked="rename_orphan")
    assert success is True
    assert not f.exists()

    orphan_path = tmp_path / "test.txt.orphan"
    assert orphan_path.exists()
    assert orphan_path.read_text() == "data"


def test_orphan_collision_raise(tmp_path, monkeypatch):
    """Проверка orphan_collision='raise'."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    orphan = tmp_path / "test.txt.orphan"
    orphan.write_text("existing_orphan")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "test.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    with pytest.raises(FileExistsError, match="Орфан-путь уже существует"):
        remove_path(
            f,
            retries=1,
            delay=0.01,
            on_locked="rename_orphan",
            orphan_collision="raise",
        )


def test_orphan_collision_overwrite(tmp_path, monkeypatch):
    """Проверка orphan_collision='overwrite'."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    orphan = tmp_path / "test.txt.orphan"
    orphan.write_text("existing_orphan")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "test.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    success = remove_path(
        f,
        retries=1,
        delay=0.01,
        on_locked="rename_orphan",
        orphan_collision="overwrite",
    )
    assert success is True
    assert not f.exists()
    assert orphan.read_text() == "data"


def test_orphan_collision_unique(tmp_path, monkeypatch):
    """Проверка orphan_collision='unique'."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    orphan = tmp_path / "test.txt.orphan"
    orphan.write_text("existing_orphan")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "test.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    success = remove_path(
        f, retries=1, delay=0.01, on_locked="rename_orphan", orphan_collision="unique"
    )
    assert success is True
    assert not f.exists()
    assert orphan.read_text() == "existing_orphan"

    orphans = list(tmp_path.glob("test.txt.orphan_*"))
    assert len(orphans) == 1
    assert orphans[0].read_text() == "data"


def test_cleanup_paths_success(tmp_path):
    """Проверка пакетного удаления."""
    f1 = tmp_path / "f1.txt"
    f2 = tmp_path / "f2.txt"
    f1.write_text("1")
    f2.write_text("2")

    cleanup_paths(f1, f2)
    assert not f1.exists()
    assert not f2.exists()


def test_cleanup_paths_fault_tolerance(tmp_path, monkeypatch):
    """Проверка отказоустойчивости cleanup_paths."""
    f1 = tmp_path / "f1.txt"
    f2 = tmp_path / "f2.txt"
    f1.write_text("1")
    f2.write_text("2")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "f1.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    cleanup_paths(f1, f2, retries=1, delay=0.01, on_locked="warn")
    assert f1.exists()
    assert not f2.exists()


def test_cleanup_paths_fast_fail(tmp_path, monkeypatch):
    """Проверка быстрого сбоя cleanup_paths."""
    f1 = tmp_path / "f1.txt"
    f2 = tmp_path / "f2.txt"
    f1.write_text("1")
    f2.write_text("2")

    original_unlink = Path.unlink

    def mock_unlink(self, *args, **kwargs):
        if self.name == "f1.txt":
            raise OSError("Locked")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    with pytest.raises(OSError, match="Locked"):
        cleanup_paths(f1, f2, retries=1, delay=0.01, on_locked="raise")

    assert f1.exists()
    assert f2.exists()


def test_orphan_collision_overwrite_fails_gracefully(tmp_path, monkeypatch):
    """Проверка, что если при orphan_collision='overwrite' удаление старого орфана падает, код выполняется."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    orphan = tmp_path / "test.txt.orphan"
    orphan.write_text("existing_orphan")

    def mock_unlink(self, *args, **kwargs):
        raise OSError("Locked")

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    # Замокаем rename, чтобы на Windows не падало из-за наличия орфана
    monkeypatch.setattr(Path, "rename", lambda self, target: None)

    success = remove_path(
        f,
        retries=1,
        delay=0.01,
        on_locked="rename_orphan",
        orphan_collision="overwrite",
    )
    assert success is True


def test_remove_path_invalid_on_locked(tmp_path, monkeypatch):
    """Проверка ValueError при невалидном значении on_locked."""
    f = tmp_path / "test.txt"
    f.write_text("data")

    def mock_unlink(self, *args, **kwargs):
        raise OSError("Locked")

    monkeypatch.setattr(Path, "unlink", mock_unlink)

    with pytest.raises(ValueError, match="Неизвестное значение on_locked"):
        remove_path(f, retries=1, delay=0.01, on_locked="invalid_action")  # type: ignore


def test_safe_filename_basic():
    """Проверка базовой очистки имени файла."""
    assert safe_filename("hello world.txt") == "hello_world.txt"
    assert safe_filename("  test/file\\name?.txt  ") == "test_file_name.txt"
    assert safe_filename("cool-file_1.2.xml") == "cool-file_1.2.xml"


def test_safe_filename_transliterate():
    """Проверка транслитерации кириллицы."""
    assert safe_filename("Привет, мир!.txt", transliterate=True) == "Privet_mir.txt"
    assert safe_filename("Тестовый файл 123", transliterate=True) == "Testovyy_fayl_123"
    assert safe_filename("Привет, мир!.txt", transliterate=False) == "Привет_мир.txt"


def test_safe_filename_length():
    """Проверка ограничения длины имени с сохранением расширения."""
    very_long_name = "a" * 300 + ".tar.gz"
    res = safe_filename(very_long_name, max_length=50)
    assert len(res) == 50
    assert res.endswith(".tar.gz")
    assert res.startswith("a" * 43)

    # Длина расширения больше max_length
    res_no_ext = safe_filename("a" * 300 + ".verylongextension", max_length=10)
    assert len(res_no_ext) == 10
    assert res_no_ext == "a" * 10


def test_safe_filename_empty():
    """Проверка генерации ValueError для пустых имен."""
    with pytest.raises(ValueError, match="Имя файла не может быть пустым"):
        safe_filename("")

    with pytest.raises(ValueError, match="Имя файла после очистки пустое"):
        safe_filename("   /?*   ")


def test_zip_folder_success(tmp_path):
    """Проверка успешной архивации папки."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "file1.txt").write_text("content1")

    sub_dir = src_dir / "sub"
    sub_dir.mkdir()
    (sub_dir / "file2.txt").write_text("content2")

    zip_file = tmp_path / "archive.zip"

    res = zip_folder(src_dir, zip_file)
    assert res == zip_file
    assert zip_file.exists()

    # Проверяем содержимое ZIP-архива
    import zipfile

    with zipfile.ZipFile(zip_file, "r") as zf:
        namelist = zf.namelist()
        assert "file1.txt" in namelist
        assert "sub/file2.txt" in namelist
        assert zf.read("file1.txt") == b"content1"
        assert zf.read("sub/file2.txt") == b"content2"


def test_zip_folder_exclude(tmp_path):
    """Проверка исключений по glob-шаблонам в zip_folder."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "file1.txt").write_text("1")
    (src_dir / "file2.pyc").write_text("pyc")

    git_dir = src_dir / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("git-config")

    sub_dir = src_dir / "build"
    sub_dir.mkdir()
    (sub_dir / "temp.txt").write_text("temp")

    zip_file = tmp_path / "archive.zip"

    zip_folder(src_dir, zip_file, exclude=["*.pyc", ".git", "build/*"])

    import zipfile

    with zipfile.ZipFile(zip_file, "r") as zf:
        namelist = zf.namelist()
        assert "file1.txt" in namelist
        assert "file2.pyc" not in namelist
        assert ".git/config" not in namelist
        assert "build/temp.txt" not in namelist


def test_zip_folder_errors(tmp_path):
    """Проверка генерации ошибок в zip_folder."""
    # Несуществующая папка
    with pytest.raises(FileNotFoundError):
        zip_folder(tmp_path / "nonexistent", tmp_path / "out.zip")

    # Путь не является папкой
    file_path = tmp_path / "file.txt"
    file_path.write_text("1")
    with pytest.raises(ValueError, match="Путь не является директорией"):
        zip_folder(file_path, tmp_path / "out.zip")
