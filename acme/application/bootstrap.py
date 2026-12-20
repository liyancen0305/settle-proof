from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from tempfile import mkdtemp
from typing import Protocol

from acme.domain.policy import DemoPolicy

PROJECT = Path(__file__).resolve().parents[2]
LOCAL = PROJECT / ".acme-local"


class Clock(Protocol):
    def now(self) -> datetime: ...
    def today(self) -> date: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return date.today()


@dataclass(frozen=True)
class FrozenClock:
    instant: datetime
    logical_date: date

    def __post_init__(self):
        if self.instant.tzinfo is not UTC or type(self.logical_date) is not date:
            raise ValueError("UTC instant and separate civil date required")

    def now(self) -> datetime:
        return self.instant

    def today(self) -> date:
        return self.logical_date


class Profile(StrEnum):
    DEMO = "demo"
    SCENARIO = "scenario"
    EVALUATION = "evaluation"
    PILOT = "pilot"


class Mode(StrEnum):
    OFFLINE = "offline"
    LIVE = "live"
    REPLAY = "replay"


@dataclass(frozen=True)
class Settings:
    profile: Profile = Profile.DEMO
    mode: Mode = Mode.OFFLINE
    workspace: Path | None = None
    business_calendar: bool = False
    zone: str = "America/Chicago"
    holidays: tuple[str, ...] = ()
    ranking: bool = True
    warnings: bool = True
    trends: bool = True
    exports: bool = True
    revision: str = field(default="demo-config-v1", init=False)
    policy: DemoPolicy = field(default=DemoPolicy(), init=False)

    def __post_init__(self):
        if not isinstance(self.profile, Profile) or not isinstance(self.mode, Mode):
            raise ValueError("unknown profile or execution mode")


@dataclass(frozen=True)
class Application:
    settings: Settings
    clock: Clock
    root: Path

    @property
    def app_db(self) -> Path:
        return self.root / "app.db"

    @property
    def bank_db(self) -> Path:
        from acme.adapters.storage import Stores

        return Stores(self.root).bank_path()

    @property
    def inventory_db(self) -> Path:
        return self.root / "inventory.db"


def bootstrap(settings: Settings = Settings(), clock: Clock | None = None) -> Application:
    """Explicit workspace creation. An isolated workspace option names a parent."""
    profile = settings.profile
    path = (settings.workspace or LOCAL / profile.value).absolute()
    if ".." in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("unsafe workspace path")
    fixtures = PROJECT / "data" / "invoices"
    if path.is_relative_to(fixtures) or fixtures.is_relative_to(path):
        raise ValueError("workspace overlaps case data")
    isolated = profile in {Profile.SCENARIO, Profile.EVALUATION}
    if any((p / ".acme-profile").exists() for p in path.parents) or (
        isolated and (path / ".acme-profile").exists()
    ):
        raise ValueError("nested workspace")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=path, prefix=profile.value + "-")) if isolated else path
    marker = root / ".acme-profile"
    if marker.is_symlink():
        raise ValueError("invalid workspace marker")
    if marker.exists():
        if marker.read_text() != profile.value:
            raise ValueError("workspace profile mismatch")
    else:
        if any(root.iterdir()):
            raise ValueError("unrecognized workspace")
        with marker.open("x") as stream:
            stream.write(profile.value)
    originals = root / "originals"
    if originals.is_symlink() or any(
        (root / f"{name}.db").is_symlink() for name in ("app", "bank", "inventory")
    ):
        raise ValueError("unsafe workspace layout")
    originals.mkdir(mode=0o700, exist_ok=True)
    return Application(settings, clock or SystemClock(), root)
