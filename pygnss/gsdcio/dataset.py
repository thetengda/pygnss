"""Locate native files in extracted GSDC train and test trip directories."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from ._schema import Kind
from .reader import GsdcParseError

Split = Literal["train", "test"]
_FILE_KINDS: dict[str, Kind] = {
    "device_gnss.csv": "device_gnss",
    "device_imu.csv": "device_imu",
    "ground_truth.csv": "ground_truth",
}


@dataclass(frozen=True, slots=True)
class Trip:
    """One phone recording, with paths to typed and supplemental inputs."""

    split: Split
    drive: str
    phone: str
    directory: Path
    files: Mapping[Kind, Path]
    supplemental: tuple[Path, ...]


def _trip(directory, split, drive):
    files = {}
    supplemental = []
    candidates = sorted(directory.iterdir())
    supplement = directory / "supplemental"
    if supplement.is_dir():
        candidates.extend(sorted(supplement.iterdir()))
    for path in candidates:
        if not path.is_file():
            continue
        name = path.name.lower().removesuffix(".gz")
        if name.endswith("_derived.csv"):
            kind = "derived"
        elif name.endswith(("gnsslog.txt", "gnss_log.txt")):
            kind = "android_log"
        else:
            kind = _FILE_KINDS.get(name)
        if kind is None:
            supplemental.append(path)
        elif kind not in files:
            files[kind] = path
        else:
            raise GsdcParseError(f"{directory}: multiple files for {kind}")
    if not {"derived", "android_log", "device_gnss"} & files.keys():
        return None
    return Trip(
        split, drive, directory.name, directory, MappingProxyType(files), tuple(supplemental)
    )


def discover_trips(root: str | Path, *, split: Split | None = None) -> tuple[Trip, ...]:
    """Index an extracted competition root, without assuming test truth exists."""
    if split is not None and split not in {"train", "test"}:
        raise ValueError("split must be train or test")
    directory = Path(root)
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    splits: tuple[Split, ...] = ("train", "test") if split is None else (split,)
    trips = []
    for name in splits:
        subset = directory / name
        if not subset.is_dir():
            continue
        for drive in sorted(subset.iterdir()):
            if drive.is_dir():
                for phone in sorted(drive.iterdir()):
                    if phone.is_dir() and (trip := _trip(phone, name, drive.name)) is not None:
                        trips.append(trip)
    return tuple(trips)
