# -*- coding: utf-8 -*-
"""Замер стоимости панели: холодный и тёплый снимок, отпечаток, экран шага,
диспетчер, метрики цикла, `/api/projects`, `/api/snapshot`, простой SSE.

Зачем. План 25 правит панель по замерам, поэтому «до» и «после» должны считаться
одной командой на одном стенде. Скрипт — stdlib-only, сам поднимает сервер
`ui_server.make_server` на свободном порту и закрывает его через `close_server`.

Запуск:

    python tools/panel_bench.py --root . --out docs/reports/2026-12-15_panel-baseline.json
    python tools/panel_bench.py --root . --runs 1 --idle-seconds 5

JSON (17 контрактных ключей, все целые >= 0):

- время: `cold_snapshot_ms`, `warm_snapshot_ms`, `fingerprint_ms`, `step_ms`,
  `dispatcher_ms`, `projects_ms`, `stats_ms`, `tick_ms` (ответ 202 на
  `POST /api/action` `tick` с `async`), `step_http_ms` (второй, тёплый `GET /api/step`);
- размеры: `html_bytes`, `snapshot_bytes`, `html_gzip_bytes`, `snapshot_gzip_bytes`
  (длины тел `/` и `/api/snapshot` с `Accept-Encoding: gzip`);
- счётчики: `idle_builds_per_min`, `idle_engine_runs_per_min`, `reconnect_builds`,
  `idle_cpu_ms` (`time.process_time` процесса стенда за окно простоя).

Сверх контракта — `meta`, `samples` (по прогону) и `typical` (медианы девяти `*_ms`
по прогонам: лучшее и типичное видны из одного JSON, Д3). Метрики времени — лучшее
(минимум) по прогонам, размеры — последний прогон, счётчики — медиана. Движок на
стенде заглушен для `--run`/`--stop`/`--resume` (Д4), иначе тик запускал бы настоящий
движок и его время попало бы в окно простоя.
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

#: Корень репозитория в sys.path: пакет `step_pipeline` не установлен в окружении
#: потребителя, а `python tools/panel_bench.py` из корня иначе его не найдёт.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from step_pipeline import dispatcher, panel_pause, project, snapshot, stats, ui_server  # noqa: E402

#: Контрактные ключи JSON — их набор проверяет тест и фиксирует отчёт «до».
CONTRACT_KEYS = (
    "cold_snapshot_ms", "warm_snapshot_ms", "fingerprint_ms", "step_ms",
    "dispatcher_ms", "projects_ms", "stats_ms", "tick_ms", "step_http_ms",
    "html_bytes", "snapshot_bytes", "html_gzip_bytes", "snapshot_gzip_bytes",
    "idle_builds_per_min", "idle_engine_runs_per_min", "reconnect_builds", "idle_cpu_ms",
)
#: Ключи-минимумы по прогонам; остальные — последний прогон или медиана.
TIME_KEYS = ("cold_snapshot_ms", "warm_snapshot_ms", "fingerprint_ms", "step_ms",
             "dispatcher_ms", "projects_ms", "stats_ms", "tick_ms", "step_http_ms")
SIZE_KEYS = ("html_bytes", "snapshot_bytes", "html_gzip_bytes", "snapshot_gzip_bytes")
COUNTER_KEYS = ("idle_builds_per_min", "idle_engine_runs_per_min", "reconnect_builds",
                "idle_cpu_ms")
#: Сколько раз подряд открывается `/api/events` для счёта `reconnect_builds` (Д6).
RECONNECT_OPENS = 3
HTTP_TIMEOUT = 120.0


def _ms(started: float) -> int:
    """Миллисекунды от метки `perf_counter`, целые: метрика контракта — int >= 0."""
    return max(0, int(round((time.perf_counter() - started) * 1000)))


def _plans_dir(root: Path, cfg: dict) -> Path:
    return root / ((cfg.get("paths") or {}).get("plans") or "docs/plans")


def _default_plan(root: Path, cfg: dict) -> str:
    """План с наибольшим номером среди `*.md` каталога планов проекта (Д2)."""
    directory = _plans_dir(root, cfg)
    try:
        files = sorted(directory.glob("*.md"))
    except OSError:
        files = []
    best: tuple[int, str] | None = None
    for path in files:
        match = re.match(r"(\d+)-", path.name)
        if match and (best is None or int(match.group(1)) > best[0]):
            best = (int(match.group(1)), str(int(match.group(1))))
    return best[1] if best else ""


def _default_step(root: Path, cfg: dict, plan: str) -> str:
    """Первый id шага (`### S1.`) раздела шагов выбранного плана."""
    directory = _plans_dir(root, cfg)
    try:
        files = sorted(directory.glob("*.md"))
    except OSError:
        files = []
    for path in files:
        match = re.match(r"(\d+)-", path.name)
        if not match or str(int(match.group(1))) != str(plan):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        step = re.search(r"^###\s+(S\d+)\b", text, re.MULTILINE)
        return step.group(1) if step else ""
    return ""


def _resolve_plan_step(root: Path, cfg: dict, plan: str | None,
                       step: str | None) -> tuple[str, str]:
    chosen_plan = str(plan or "").strip()
    chosen_step = str(step or "").strip().upper()
    if not chosen_plan:
        chosen_plan = _default_plan(root, cfg)
    if not chosen_step and chosen_plan:
        chosen_step = _default_step(root, cfg, chosen_plan)
    return chosen_plan, chosen_step


class _Counter:
    """Счётчик вызовов сборки снимка и запуска движка за окно замера."""

    def __init__(self) -> None:
        self.builds = 0
        self.engines = 0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self.builds = 0
            self.engines = 0

    def add_build(self) -> None:
        with self._lock:
            self.builds += 1

    def add_engine(self) -> None:
        with self._lock:
            self.engines += 1

    def snapshot(self) -> tuple[int, int]:
        with self._lock:
            return self.builds, self.engines


def _install_counters() -> tuple[_Counter, object]:
    """Обернуть оригиналы счётчиками; вернуть счётчик и функцию снятия.

    Оригиналы не подменяются: замер идёт на настоящей сборке и настоящем движке
    (Д7), счётчики только считают вызовы.
    """
    counter = _Counter()
    original_build = snapshot._build_snapshot
    original_run = project.run_engine

    def counting_build(*args, **kwargs):
        counter.add_build()
        return original_build(*args, **kwargs)

    def counting_run(*args, **kwargs):
        counter.add_engine()
        return original_run(*args, **kwargs)

    snapshot._build_snapshot = counting_build
    project.run_engine = counting_run

    def restore() -> None:
        snapshot._build_snapshot = original_build
        project.run_engine = original_run

    return counter, restore


def _reset_caches(state=None) -> None:
    """Сбросить кэши перед прогоном (Д4): иначе мерялся бы кэш прошлого прогона."""
    snapshot.clear_cache()
    dispatcher.clear_cache()
    panel_pause.clear_cache()
    if state is not None:
        state.projects_cache = None


def _install_engine_stub():
    """Заглушка движка на стенде (Д4): `--run`/`--stop`/`--resume` отвечают сразу.

    Остальные вызовы (сборка снимка, `--plans`) идут настоящим путём. Ставится поверх
    счётчика движка: заглушенный запуск — не запуск движка, в `idle_engine_runs_per_min`
    он не попадает.
    """
    current_run = project.run_engine

    def stubbed(root, name, *args, **kwargs):
        if any(str(arg) in ("--run", "--stop", "--resume") for arg in args):
            return subprocess.CompletedProcess([name, *args], 0, "тик выполнен (стенд)", "")
        return current_run(root, name, *args, **kwargs)

    project.run_engine = stubbed

    def restore() -> None:
        project.run_engine = current_run

    return restore


def _http_get(url: str, timeout: float = HTTP_TIMEOUT) -> bytes:
    with urllib.request.urlopen(url, timeout=max(0.1, timeout)) as response:
        return response.read()


def _http_get_raw(url: str, headers: dict | None = None,
                  timeout: float = HTTP_TIMEOUT) -> tuple[dict, bytes]:
    """GET с заголовками: заголовки ответа в нижнем регистре и тело как пришло."""
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=max(0.1, timeout)) as response:
        return ({key.lower(): value for key, value in response.headers.items()},
                response.read())


def _http_post_json(url: str, payload: dict,
                    timeout: float = HTTP_TIMEOUT) -> tuple[int, bytes]:
    """POST JSON: код ответа и тело (ошибки 4xx/5xx — тоже ответ, а не исключение)."""
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=max(0.1, timeout)) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _wait_job(state, job_id: str | None, limit: float = 120.0) -> str:
    """Дождаться окончания задания панели (`ui_server.jobs_view`); вернуть статус."""
    deadline = time.monotonic() + max(0.0, limit)
    status = ""
    while time.monotonic() < deadline:
        rows = ui_server.jobs_view(state)
        found = next((job for job in rows if job.get("id") == job_id), None)
        if found is not None:
            status = str(found.get("status") or "")
            if status != "running":
                return status
        time.sleep(0.02)
    return status


def _tick_once(base: str, plan: str, state) -> tuple[int, int]:
    """Время ответа «Тика» (`POST /api/action` `tick`, `async`) и код ответа (Д3)."""
    started = time.perf_counter()
    code, body = _http_post_json(base + "/api/action",
                                 {"action": "tick", "plan": plan, "async": True})
    tick_ms = _ms(started)
    if code == 202:
        try:
            job_id = json.loads(body.decode("utf-8") or "{}").get("job_id")
        except (ValueError, UnicodeDecodeError):
            job_id = None
        _wait_job(state, job_id, 120.0)
    return tick_ms, int(code)


def _gzip_bytes(base: str, path: str) -> int:
    """Длина тела ответа с `Accept-Encoding: gzip` (заголовок ответа — `Content-Encoding: gzip`)."""
    _, body = _http_get_raw(base + path, {"Accept-Encoding": "gzip"})
    return len(body)


def _open_events_once(url: str, timeout: float = HTTP_TIMEOUT) -> None:
    """Открыть `/api/events`, прочитать первый кадр и закрыть соединение (Д6)."""
    response = urllib.request.urlopen(url, timeout=max(0.1, timeout))
    try:
        while True:
            line = response.readline()
            if not line:
                return
            if line.startswith(b"data:"):
                return
    finally:
        response.close()


def _idle_window(url: str, seconds: float) -> None:
    """Простой как у открытой вкладки: держать SSE и переоткрывать по закрытию (Д7)."""
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        response = None
        try:
            response = urllib.request.urlopen(url, timeout=remaining)
            while time.monotonic() < deadline:
                line = response.readline()
                if not line:
                    break
        except (TimeoutError, socket.timeout, OSError):
            break
        finally:
            if response is not None:
                response.close()


def _measure_once(root: Path, cfg: dict, plan: str, step: str,
                  idle_seconds: float, reconnect_pause: float) -> tuple[dict, int, int]:
    """Один прогон по порядку Д5/Д6/Д7/Д8; результат — 17 контрактных ключей,
    число проектов реестра сервера и код ответа на «Тик» (`tick_status`)."""
    _reset_caches()

    started = time.perf_counter()
    snapshot.snapshot(root, max_age=0)
    cold_ms = _ms(started)

    started = time.perf_counter()
    snapshot.snapshot(root, max_age=60)
    warm_ms = _ms(started)

    started = time.perf_counter()
    snapshot.fingerprint(root)
    fingerprint_ms = _ms(started)

    started = time.perf_counter()
    snapshot.step_detail(root, plan, step)
    step_ms = _ms(started)

    html_bytes = int(ui_server.UI_FILE.stat().st_size)

    server = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="panel-bench-ui")
    thread.start()
    counter, restore = _install_counters()
    restore_stub = _install_engine_stub()
    try:
        state = getattr(server, "state")
        registry = server.RequestHandlerClass.registry
        registry_projects = len(registry)
        rows = [{"id": row["id"], "name": row["name"], "root": str(row["root"])}
                for row in registry]
        base = f"http://127.0.0.1:{server.server_address[1]}"

        dispatcher.clear_cache()
        started = time.perf_counter()
        dispatcher.build(rows)
        dispatcher_ms = _ms(started)

        started = time.perf_counter()
        stats.cycle_metrics(root, cfg)
        stats_ms = _ms(started)

        state.projects_cache = None
        panel_pause.clear_cache()
        started = time.perf_counter()
        _http_get(base + "/api/projects")
        projects_ms = _ms(started)

        snapshot_bytes = len(_http_get(base + "/api/snapshot"))
        html_gzip_bytes = _gzip_bytes(base, "/")
        snapshot_gzip_bytes = _gzip_bytes(base, "/api/snapshot")

        # тик: ответ 202 и окончание задания — до reconnect/простоя (Д4), чтобы фоновое
        # задание не попало в их счётчики; движок на стенде заглушен (Д4).
        tick_ms, tick_status = _tick_once(base, plan, state)
        _reset_caches(state)

        # тёплый HTTP /api/step: первый запрос греет кэш шага и `_GIT_SHOW_CACHE`,
        # замер — второй (Д3).
        step_path = f"/api/step?plan={plan}&id={step}"
        _http_get(base + step_path)
        started = time.perf_counter()
        _http_get(base + step_path)
        step_http_ms = _ms(started)

        # reconnect: три открытия /api/events с паузой --reconnect-pause (Д6).
        _reset_caches(state)
        counter.reset()
        for attempt in range(RECONNECT_OPENS):
            _open_events_once(base + "/api/events")
            if attempt < RECONNECT_OPENS - 1:
                time.sleep(max(0.0, reconnect_pause))
        reconnect_builds, _ = counter.snapshot()

        # простой: окно --idle-seconds на том же сервере (Д7). Перед окном сбрасываем
        # кэш снимка и открываем поток один раз: первичная сборка снимка — цена
        # подключения (её меряют `cold_snapshot_ms` и `reconnect_builds`), а окно
        # простоя считает только пересборки уже открытого потока. С кэшем
        # `SNAPSHOT_MAX_AGE` (60 с) их ноль: поток живёт, watcher считает отпечаток,
        # источники не меняются.
        snapshot.clear_cache()
        _open_events_once(base + "/api/events")
        counter.reset()
        cpu_started = time.process_time()
        _idle_window(base + "/api/events", idle_seconds)
        idle_cpu_ms = max(0, int(round((time.process_time() - cpu_started) * 1000)))
        idle_builds, idle_engines = counter.snapshot()
        scale = 60.0 / idle_seconds if idle_seconds > 0 else 0.0
        idle_builds_per_min = int(round(idle_builds * scale))
        idle_engine_runs_per_min = int(round(idle_engines * scale))
    finally:
        restore_stub()
        restore()
        ui_server.close_server(server)

    sample = {
        "cold_snapshot_ms": cold_ms,
        "warm_snapshot_ms": warm_ms,
        "fingerprint_ms": fingerprint_ms,
        "step_ms": step_ms,
        "dispatcher_ms": dispatcher_ms,
        "projects_ms": projects_ms,
        "stats_ms": stats_ms,
        "tick_ms": tick_ms,
        "step_http_ms": step_http_ms,
        "html_bytes": html_bytes,
        "snapshot_bytes": snapshot_bytes,
        "html_gzip_bytes": int(html_gzip_bytes),
        "snapshot_gzip_bytes": int(snapshot_gzip_bytes),
        "idle_builds_per_min": int(idle_builds_per_min),
        "idle_engine_runs_per_min": int(idle_engine_runs_per_min),
        "reconnect_builds": int(reconnect_builds),
        "idle_cpu_ms": int(idle_cpu_ms),
    }
    return sample, int(registry_projects), int(tick_status)


def _summarise(samples: list[dict]) -> dict:
    """Свести прогоны: время — минимум, размеры — последний, счётчики — медиана (Д3)."""
    summary: dict = {}
    for key in TIME_KEYS:
        summary[key] = int(min(sample[key] for sample in samples))
    for key in SIZE_KEYS:
        summary[key] = int(samples[-1][key])
    for key in COUNTER_KEYS:
        summary[key] = int(round(statistics.median(sample[key] for sample in samples)))
    return summary


def _git_head(root: Path) -> str:
    """Короткий HEAD проекта; вне git — пустая строка."""
    try:
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(root),
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


def measure(root: Path, runs: int = 3, idle_seconds: float = 60.0,
            reconnect_pause: float = 3.0, plan: str | None = None,
            step: str | None = None, command: str = "") -> dict:
    """Полный замер панели: `runs` прогонов, JSON по Д3 (17 контрактных ключей)."""
    root = Path(root).resolve()
    cfg = project.read_config(root)
    chosen_plan, chosen_step = _resolve_plan_step(root, cfg, plan, step)
    count = max(1, int(runs))
    samples: list[dict] = []
    registry_projects = 0
    tick_status = 202
    for _ in range(count):
        sample, found, code = _measure_once(root, cfg, chosen_plan, chosen_step,
                                            max(0.0, float(idle_seconds)),
                                            max(0.0, float(reconnect_pause)))
        samples.append(sample)
        if found:
            registry_projects = found
        if code != 202:
            tick_status = code
    result = _summarise(samples)
    result["meta"] = {
        "date": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "host": socket.gethostname(),
        "command": command,
        "root": str(root),
        "head": _git_head(root),
        "plan": chosen_plan,
        "step": chosen_step,
        "runs": count,
        "idle_seconds": float(idle_seconds),
        "reconnect_pause_s": float(reconnect_pause),
        "registry_projects": int(registry_projects),
        "tick_status": int(tick_status),
    }
    result["samples"] = samples
    result["typical"] = {
        key: int(round(statistics.median(sample[key] for sample in samples)))
        for key in TIME_KEYS
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Замер стоимости панели конвейера (до/после)")
    parser.add_argument("--root", default=".", help="каталог проекта конвейера")
    parser.add_argument("--out", default="", help="файл JSON (без него JSON печатается в stdout)")
    parser.add_argument("--runs", type=int, default=3, help="число прогонов (по умолчанию 3)")
    parser.add_argument("--idle-seconds", type=float, default=60.0,
                        help="окно простоя SSE, секунд (по умолчанию 60)")
    parser.add_argument("--reconnect-pause", type=float, default=3.0,
                        help="пауза между открытиями /api/events, секунд (по умолчанию 3.0)")
    parser.add_argument("--plan", default="", help="номер плана для step_ms (по умолчанию наибольший)")
    parser.add_argument("--step", default="", help="id шага для step_ms (по умолчанию первый шаг плана)")
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    command = ("python tools/panel_bench.py " + " ".join(raw_argv)).strip()
    result = measure(root, runs=args.runs, idle_seconds=args.idle_seconds,
                     reconnect_pause=args.reconnect_pause, plan=args.plan or None,
                     step=args.step or None, command=command)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        target = Path(args.out)
        if not target.is_absolute():
            target = root / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"JSON: {target}")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
