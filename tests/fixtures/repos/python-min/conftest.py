# -*- coding: utf-8 -*-
"""Изоляция фикстуры-репозитория от сбора тестов плагина (решение Д9 шага 21-S5).

Сбор плагина идёт из корня репозитория: cwd не совпадает с каталогом фикстуры, и
её `tests/` скрываются. `adopt` запускает pytest из корня копии фикстуры: там
cwd совпадает с `HERE`, и тесты видны — иначе baseline врал бы про ноль тестов.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent

collect_ignore = [] if Path.cwd().resolve() == HERE else ["tests"]
