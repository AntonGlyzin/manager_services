"""Состояния жизненного цикла управляемого процесса (State).

Состояние процесса выводится из фактов (идёт ли процесс, код выхода,
последняя ошибка) и переходов действий start/stop/restart. Явный набор
состояний и таблица допустимых переходов защищают от противоречивых
статусов в API/БД.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional


class ProcessState(str, Enum):
    """Состояние управляемого процесса."""

    STOPPED = "stopped"
    STARTING = "starting"
    ONLINE = "online"
    STOPPING = "stopping"
    ERRORED = "errored"
    DISABLED = "disabled"


class InvalidTransition(ValueError):
    """Недопустимый переход состояния процесса."""


_ALLOWED: dict[ProcessState, frozenset[ProcessState]] = {
    ProcessState.STOPPED: frozenset(
        {ProcessState.STARTING, ProcessState.DISABLED, ProcessState.STOPPED}
    ),
    ProcessState.STARTING: frozenset(
        {
            ProcessState.ONLINE,
            ProcessState.ERRORED,
            ProcessState.STOPPING,
            ProcessState.STOPPED,
        }
    ),
    ProcessState.ONLINE: frozenset(
        {
            ProcessState.STOPPING,
            ProcessState.ERRORED,
            ProcessState.STARTING,
            ProcessState.DISABLED,
            ProcessState.ONLINE,
        }
    ),
    ProcessState.STOPPING: frozenset(
        {ProcessState.STOPPED, ProcessState.ERRORED, ProcessState.STARTING}
    ),
    ProcessState.ERRORED: frozenset(
        {
            ProcessState.STARTING,
            ProcessState.STOPPING,
            ProcessState.STOPPED,
            ProcessState.DISABLED,
            ProcessState.ERRORED,
        }
    ),
    ProcessState.DISABLED: frozenset(
        {ProcessState.STARTING, ProcessState.STOPPED, ProcessState.DISABLED}
    ),
}


def can_transition(current: ProcessState, target: ProcessState) -> bool:
    """Допустим ли переход ``current → target``."""
    return target in _ALLOWED.get(current, frozenset())


def transition(current: ProcessState, target: ProcessState) -> ProcessState:
    """Выполнить переход или бросить ``InvalidTransition``."""
    if not can_transition(current, target):
        raise InvalidTransition(
            f"недопустимый переход состояния процесса: {current.value} → {target.value}"
        )
    return target


def resolve_state(
    *,
    running: bool,
    exit_code: Optional[int] = None,
    last_error: str = "",
    proc_present: bool = False,
) -> ProcessState:
    """Определить состояние процесса по фактам (как в прежнем ``status()``)."""
    if running:
        return ProcessState.ONLINE
    crashed = exit_code not in (None, 0)
    if crashed or (last_error and not proc_present and exit_code is None):
        return ProcessState.ERRORED
    return ProcessState.STOPPED
