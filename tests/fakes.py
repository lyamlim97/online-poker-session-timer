from __future__ import annotations

from poker_timer.core.models import Settings


class FakeClock:
    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, secs: float) -> None:
        self.now += secs


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.alarm_on = False

    def apply_settings(self, settings: Settings) -> None:
        self.calls.append("settings")

    def toast(self, title: str, message: str) -> None:
        self.calls.append(f"toast:{title}")

    def play_once(self) -> None:
        self.calls.append("chime")

    def start_alarm(self) -> None:
        self.alarm_on = True
        self.calls.append("alarm")

    def stop_alarm(self) -> None:
        self.alarm_on = False
