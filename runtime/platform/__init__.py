"""Платформенные адаптеры (Windows Job Object, завершение дерева процессов)."""

from .windows import CREATE_NO_WINDOW, assign_to_job, kill_process_tree

__all__ = ["CREATE_NO_WINDOW", "assign_to_job", "kill_process_tree"]
