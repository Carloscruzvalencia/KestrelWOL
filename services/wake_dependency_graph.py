"""
Grafo de Dependencias y Secuencias de Arranque (services/wake_dependency_graph.py)
KestrelWOL - Arquitectura Offline-First
"""

import socket
import threading
import time
from typing import Any, Dict, List, Optional

from services.system_service import SystemService


def _norm_name(val: Optional[str]) -> str:
    return (val or "").strip().lower()


def _norm_mac(val: Optional[str]) -> str:
    return (val or "").strip().replace("-", ":").lower()


def detect_dependency_cycle(machines: List[Dict[str, Any]]) -> Optional[List[str]]:
    """Detecta auto-referencias y ciclos multi-nodo en `depends_on` vía DFS de 3 colores."""
    if not machines:
        return None
    by_key: Dict[str, int] = {}
    for idx, m in enumerate(machines):
        if not isinstance(m, dict):
            continue
        if m.get("name"):
            by_key[_norm_name(m["name"])] = idx
        if m.get("mac"):
            by_key[_norm_mac(m["mac"])] = idx

    state = [0] * len(machines)
    stack: List[int] = []

    def _label(idx: int) -> str:
        return str(machines[idx].get("name") or machines[idx].get("mac") or f"#{idx}")

    def _dfs(idx: int) -> Optional[List[str]]:
        state[idx] = 1
        stack.append(idx)
        raw_dep = machines[idx].get("depends_on") if isinstance(machines[idx], dict) else None
        if raw_dep and str(raw_dep).strip():
            dep_idx = by_key.get(_norm_name(raw_dep))
            if dep_idx is None:
                dep_idx = by_key.get(_norm_mac(raw_dep))
            if dep_idx is not None:
                if state[dep_idx] == 1:
                    pos = stack.index(dep_idx)
                    return [_label(i) for i in stack[pos:]] + [_label(dep_idx)]
                if state[dep_idx] == 0:
                    cyc = _dfs(dep_idx)
                    if cyc is not None:
                        return cyc
        stack.pop()
        state[idx] = 2
        return None

    for i in range(len(machines)):
        if state[i] == 0 and isinstance(machines[i], dict):
            cyc = _dfs(i)
            if cyc is not None:
                return cyc
    return None


def cascade_rename_dependency(machines: List[Dict[str, Any]], old_name: str, new_name: str) -> int:
    """Actualiza `depends_on` en los hijos cuando se renombra el equipo padre."""
    old_clean = (old_name or "").strip()
    new_clean = (new_name or "").strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return 0
    old_low = old_clean.lower()
    updated_count = 0
    for m in machines:
        if not isinstance(m, dict):
            continue
        dep = (m.get("depends_on") or "").strip()
        if dep and dep.lower() == old_low:
            m["depends_on"] = new_clean
            updated_count += 1
    return updated_count


def sort_targets_by_dependency(targets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ordenación topológica segura colocando servidores/NAS prerrequisito primero."""
    if len(targets) <= 1:
        return list(targets)
    by_key: Dict[str, int] = {}
    for idx, m in enumerate(targets):
        if m.get("name"):
            by_key[_norm_name(m["name"])] = idx
        if m.get("mac"):
            by_key[_norm_mac(m["mac"])] = idx

    visited = [0] * len(targets)
    ordered: List[Dict[str, Any]] = []

    def _dfs(idx: int) -> None:
        if visited[idx] != 0:
            return
        visited[idx] = 1
        raw_dep = targets[idx].get("depends_on")
        dep_idx = by_key.get(_norm_name(raw_dep))
        if dep_idx is None:
            dep_idx = by_key.get(_norm_mac(raw_dep))
        if dep_idx is not None and dep_idx != idx and visited[dep_idx] == 0:
            _dfs(dep_idx)
        visited[idx] = 2
        ordered.append(targets[idx])

    for i in range(len(targets)):
        _dfs(i)
    return ordered


def find_dependency_machine(machine: Dict[str, Any], pool: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    raw_dep = (machine.get("depends_on") or "").strip()
    if not raw_dep:
        return None
    dep_name = raw_dep.lower()
    dep_mac = raw_dep.replace("-", ":").lower()
    for cand in pool:
        if cand is machine:
            continue
        if dep_name == _norm_name(cand.get("name")) or dep_mac == _norm_mac(cand.get("mac")):
            return cand
    return None


def wait_for_dependency(
    dep_machine: Dict[str, Any],
    port: int = 445,
    timeout_seconds: float = 90.0,
    poll_seconds: float = 1.5,
    stop_event: Optional[threading.Event] = None,
) -> bool:
    """Espera hasta que el equipo prerrequisito responda en `port` TCP (o ICMP si port <= 0)."""
    dep_ip = (dep_machine.get("ip") or "").strip()
    if not dep_ip:
        return True
    max_wait = max(0.0, float(timeout_seconds))
    step = max(0.1, float(poll_seconds))
    deadline = time.monotonic() + max_wait

    while True:
        if stop_event and stop_event.is_set():
            return False
        if int(port) > 0:
            try:
                with socket.create_connection((dep_ip, int(port)), timeout=1.0):
                    return True
            except OSError:
                pass
        else:
            if SystemService.check_machine_status(dep_ip, dep_machine.get("mac")) == "online":
                return True

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        sleep_for = min(step, remaining)
        if stop_event:
            if stop_event.wait(timeout=sleep_for):
                return False
        else:
            time.sleep(sleep_for)
