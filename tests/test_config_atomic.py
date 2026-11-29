# -*- coding: utf-8 -*-
"""Атомарная запись `pipeline.json` (0.46.0): читатель не видит недописанный файл.

Гонка из анализа §3.4: панель писала конфиг через `write_text` (усечение + запись),
движок читал его каждые 10 минут без лока. Окно в микросекунды, цена — `ConfigError`
и инцидентный стоп всему проекту.
"""
import json
import threading
from pathlib import Path

from step_pipeline import project as proj


def test_write_config_leaves_no_temp_files(tmp_path: Path):
    target = tmp_path / proj.MARKER
    proj.write_config(tmp_path, {"board": "b", "кириллица": "да"})
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["кириллица"] == "да" and data["board"] == "b"
    assert not list(tmp_path.glob("*.tmp")), "временный файл не остался"


def test_write_config_keeps_old_file_when_write_fails(tmp_path: Path, monkeypatch):
    """Сбой посреди записи не оставляет проект без конфига: прежний файл цел."""
    target = tmp_path / proj.MARKER
    proj.write_config(tmp_path, {"board": "старый"})
    before = target.read_bytes()

    def boom(_fd):
        raise OSError("сбой диска")

    monkeypatch.setattr(proj.os, "fsync", boom)
    try:
        proj.write_config(tmp_path, {"board": "новый"})
    except OSError:
        pass
    assert target.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def test_write_config_never_exposes_partial_json(tmp_path: Path):
    """Параллельный читатель обязан всегда видеть целый конфиг, а не половину файла.

    Читатель — тот же `read_config`, что у движка и панели: он переживает короткий замок
    замены (Windows), и `{}` в ответе означает «увидел недописанный файл».
    """
    proj.write_config(tmp_path, {"board": "b", "i": 0, "payload": "x" * 5000})
    errors: list[str] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            data = proj.read_config(tmp_path)
            if data.get("board") != "b":
                errors.append(repr(data)[:120])

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        for index in range(30):
            proj.write_config(tmp_path, {"board": "b", "i": index,
                                         "payload": "x" * 5000})
    finally:
        stop.set()
        thread.join(timeout=5)
    assert errors == [], errors[:3]
