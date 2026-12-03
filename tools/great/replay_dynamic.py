"""Compare pygnss GPS L1 kinematic float against the GREAT RTKFLT reference export."""

import argparse
import csv
from collections import Counter
from datetime import date
from decimal import Decimal
from math import cos, dist, hypot, radians, sin, sqrt
from pathlib import Path
from statistics import mean, quantiles

from pygnss.rtk import (
    CodeConfig,
    CodeQualityConfig,
    DopplerSlipConfig,
    DynamicConfig,
    run_dynamic_float,
    run_rinex,
)

DATE = (2020, 12, 16)
START, END = 7 * 3600, 8 * 3600 + 50 * 60
BASE = (-2267761.0442, 5009370.8908, 3220970.5961)


def _extract_gps(sources, destination, day, start, end):
    """Copy GPS records within the XML time window without changing observation values."""
    if not sources:
        raise ValueError("no matching RINEX observation inputs")
    with destination.open("w", encoding="ascii") as dst:
        for i, source in enumerate(sources):
            with source.open(encoding="ascii") as src:
                _write_segment(src, dst, day, start, end, write_header=(i == 0))


def _write_segment(src, dst, day, start, end, *, write_header):
    gps_codes = []
    declared = None
    system = None
    for line in src:
        label = line[60:].strip()
        if label == "SYS / # / OBS TYPES":
            system = line[0].strip() or system
            if system == "G":
                if line[3:6].strip():
                    declared = int(line[3:6])
                gps_codes.extend(line[7:60].split())
            continue
        if label == "SYS / SCALE FACTOR":
            raise ValueError("scaled observations are not supported")
        if write_header:
            if label == "END OF HEADER":
                dst.write(f"{'G    3 C1C L1C D1C':<60}SYS / # / OBS TYPES\n")
            dst.write(line)
        if label == "END OF HEADER":
            break
    else:
        raise ValueError("missing RINEX header terminator")
    if declared != len(gps_codes) or not {"C1C", "L1C"} <= set(gps_codes):
        raise ValueError("expected declared GPS C1C and L1C observation columns")
    offsets = [
        3 + 16 * gps_codes.index(code) if code in gps_codes else None
        for code in ("C1C", "L1C", "D1C")
    ]
    while header := src.readline():
        if not header.startswith(">"):
            raise ValueError("expected a RINEX 3 epoch header")
        parts = header.split()
        epoch_day = tuple(map(int, parts[1:4]))
        hour, minute = map(int, parts[4:6])
        seconds = hour * 3600 + minute * 60 + Decimal(parts[6])
        if epoch_day > day or (epoch_day == day and seconds > end):
            break
        event, records = map(int, parts[7:9])
        lines = [src.readline() for _ in range(records)]
        if not all(lines):
            raise ValueError("incomplete RINEX epoch")
        if epoch_day != day or seconds < start:
            continue
        if event in (0, 1):
            lines = [
                line[:3]
                + "".join(
                    line.rstrip("\r\n")[j : j + 16].ljust(16) if j is not None else " " * 16
                    for j in offsets
                )
                + "\n"
                for line in lines
                if line.startswith("G")
            ]
            header = header[:32] + f"{len(lines):3d}" + header[35:]
        elif event == 4:
            raise ValueError("header changes during this replay are not supported")
        elif event == 6:
            # This diagnostic input adapter does not rewrite special slip-record layouts.
            raise ValueError("explicit RINEX cycle-slip records are not supported")
        dst.write(header)
        dst.writelines(lines)


def _dms(d, m, s):
    """Convert signed degrees/minutes/seconds to radians: sign(d)*(|d|+m/60+s/3600)*pi/180."""
    angle = radians(abs(float(d)) + float(m) / 60 + float(s) / 3600)
    return -angle if d.startswith("-") else angle


def _reference(path, day, start, end, velocity_column):
    """Read the named antenna-point GNSS/INS export at exact integer GPST seconds."""
    out = {}
    week, day_of_week = divmod((date(*day) - date(1980, 1, 6)).days, 7)
    with path.open(encoding="utf-8-sig", errors="replace") as f:
        for row in f:
            s = row.split()
            if len(s) < velocity_column + 3 or s[0] != f"{week:.5f}":
                continue
            day_seconds = Decimal(s[1]) - day_of_week * 86400
            if start <= day_seconds <= end and day_seconds == int(day_seconds):
                if day_seconds in out:
                    raise ValueError("duplicate reference time")
                out[day_seconds] = (
                    tuple(map(float, s[2:5])),
                    _dms(*s[5:8]),
                    _dms(*s[8:11]),
                    tuple(map(float, s[velocity_column : velocity_column + 3])),
                )
    return out


def _enu(estimate, xyz, lat, lon):
    """Rotate ECEF error into ENU (meters), using reference radians.

    t=cos(lon)*dx+sin(lon)*dy for dx,dy,dz=estimate-xyz;
    E=-sin(lon)*dx+cos(lon)*dy, N=-sin(lat)*t+cos(lat)*dz,
    U=cos(lat)*t+sin(lat)*dz.
    """
    dx, dy, dz = (a - b for a, b in zip(estimate, xyz, strict=True))
    t = cos(lon) * dx + sin(lon) * dy
    return (
        -sin(lon) * dx + cos(lon) * dy,
        -sin(lat) * t + cos(lat) * dz,
        cos(lat) * t + sin(lat) * dz,
    )


def _evaluate(results, reference):
    """Match exact GPST tags and report estimated-minus-reference errors.

    For (E,N,U) in meters, e_H = sqrt(E^2+N^2) and
    e_3D = sqrt(E^2+N^2+U^2). Reference speed is ||v_ref||_2 and
    velocity error is ||v_est - v_ref||_2, both in ECEF m/s.
    Omit missing positions and unmatched epochs; absent velocity stays None.
    """
    out = {}
    for res in results:
        e = res.epoch
        sec = e.hour * 3600 + e.minute * 60 + e.second
        if res.ecef_m is None or sec not in reference:
            continue
        xyz, lat, lon, vref = reference[sec]
        v = getattr(res, "velocity_ecef_mps", None)
        err = _enu(res.ecef_m, xyz, lat, lon)
        out[sec] = (
            res.status,
            *err,
            hypot(*err[:2]),
            hypot(*err),
            hypot(*vref),
            dist(v, vref) if v is not None else None,
        )
    return out


def _stats(rows):
    """Compute RMS=sqrt(mean(e_i^2)) and inclusive P95, in meters or m/s."""

    def rms(values):
        """Return sqrt(mean(v_i^2)) in the units of values."""
        return sqrt(mean(v * v for v in values))

    axes = list(zip(*rows, strict=True))
    return {
        "n": len(rows),
        "enu_rms_m": [round(rms(v), 5) for v in axes[1:4]],
        "h_rms_m": round(rms(axes[4]), 5),
        "3d_rms_m": round(rms(axes[5]), 5),
        "h_p95_m": round(quantiles(axes[4], n=100, method="inclusive")[94], 5),
        "3d_p95_m": round(quantiles(axes[5], n=100, method="inclusive")[94], 5),
        "3d_max_m": round(max(axes[5]), 5),
        "velocity_3d_rms_mps": round(rms(axes[7]), 5) if axes[7][0] is not None else None,
    }


def main():
    """Replay the dataset XML window at 1 Hz and export per-epoch validation errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--campus", choices=("01", "02"))
    parser.add_argument("--acceleration-psd", type=float, default=1.0)
    slip = parser.add_mutually_exclusive_group()
    slip.add_argument(
        "--doppler-slip",
        dest="doppler_slip",
        action="store_true",
        help="enable experimental single-frequency Doppler slip detection",
    )
    slip.add_argument("--no-doppler-slip", dest="doppler_slip", action="store_false")
    parser.set_defaults(doppler_slip=False)
    parser.add_argument("--code-quality", choices=("off", "huber", "fde"), default="off")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.campus:
        day, start, end = (2020, 10, 27), (7200 if args.campus == "01" else 8400), 10800
        base = (-2267750.14853585, 5009154.50747098, 3221294.38263863)
        rover_files = [args.dataset / "GNSS/Rover/campus-day.20O"]
        base_files = sorted((args.dataset / "GNSS/Base").glob("*.20O"))
        nav = args.dataset / "GNSS/Product/BRDM00DLR_S_20203010000_01D_MN.rnx"
        ref_path = args.dataset / "groundtruth" / f"campus{args.campus}-groundtruth.txt"
        velocity_column = 12
    else:
        day, start, end, base = DATE, START, END, BASE
        rover_files = [args.dataset / "obs/SEPT3510.20O"]
        base_files = [args.dataset / "obs/WUDA3510.20O"]
        nav = args.dataset / "gnss/brdm3510.20p"
        ref_path = args.dataset / "reference/TC_CombinedtoGNSS.txt"
        velocity_column = 15
    rover = args.output / "rover_gps.obs"
    station = args.output / "base_gps.obs"
    _extract_gps(rover_files, rover, day, start, end)
    _extract_gps(base_files, station, day, start, end)
    paths = (rover, station, nav)
    reference = _reference(ref_path, day, start, end, velocity_column)
    cfg = CodeConfig()
    controls = {
        "dynamic_float": run_dynamic_float(
            *paths,
            base_ecef=base,
            config=cfg,
            dynamics=DynamicConfig(acceleration_psd_m2_s3=args.acceleration_psd),
            doppler_slip=DopplerSlipConfig() if args.doppler_slip else None,
            code_quality=None
            if args.code_quality == "off"
            else CodeQualityConfig(method=args.code_quality),
        ),
        "independent_code": run_rinex(*paths, base_ecef=base, config=cfg),
    }
    with (args.output / "phase_checks.csv").open("w", newline="", encoding="ascii") as f:
        writer = csv.writer(f)
        writer.writerow(("gpst_sod", "satellite", "doppler_check", "new_arc_reason"))
        for result in controls["dynamic_float"]:
            e = result.epoch
            t = e.hour * 3600 + e.minute * 60 + e.second
            arcs = dict(result.new_arcs)
            writer.writerows(
                (t, sat, status, arcs.get(sat, "")) for sat, status in result.doppler_checks
            )
    print(
        "DD link checks",
        Counter(
            status for result in controls["dynamic_float"] for _, status in result.doppler_checks
        ),
    )
    with (args.output / "code_quality.csv").open("w", newline="", encoding="ascii") as f:
        writer = csv.writer(f)
        writer.writerow(
            (
                "gpst_sod",
                "phase_count",
                "solution_status",
                "action",
                "reference",
                "nis",
                "stage",
                "residual_dof",
                "postfit_chi_square",
                "seed_sensitivity_per_m",
                "weak_seed_satellite",
                "excluded",
                "satellite",
                "score",
                "code_anchor_age_s",
                "used",
                "proposed_weight",
                "applied_weight",
            )
        )
        for result in controls["dynamic_float"]:
            d = result.code_quality
            if d is None:
                continue
            e = result.epoch
            t = e.hour * 3600 + e.minute * 60 + e.second
            proposed = dict(d.downweighted)
            applied = dict(d.applied_weights)
            scores = dict(d.scores)
            sensitivity = dict(d.seed_sensitivity_per_m)
            satellites = d.tested_satellites or tuple(scores) or ("",)
            for sat in satellites:
                writer.writerow(
                    (
                        t,
                        len(result.phase_satellites),
                        result.status,
                        d.action,
                        d.reference_satellite,
                        d.nis,
                        d.stage,
                        d.residual_dof,
                        d.postfit_chi_square,
                        sensitivity.get(sat),
                        int(sat in d.weak_seed_satellites) if sat and d.stage == "seed" else None,
                        d.excluded_satellite,
                        sat,
                        scores.get(sat),
                        result.code_anchor_age_s,
                        int(sat in applied) if sat else None,
                        proposed.get(sat),
                        applied.get(sat, 0.0) if sat else None,
                    )
                )
    print(
        "Code quality",
        Counter(
            r.code_quality.action for r in controls["dynamic_float"] if r.code_quality is not None
        ),
    )
    aligned = {key: _evaluate(results, reference) for key, results in controls.items()}
    common = sorted(set.intersection(*(set(rows) for rows in aligned.values())))
    if len(common) < 2:
        raise ValueError("insufficient matched epochs with both solutions and reference")
    print("reference", len(reference), "common", len(common))
    for label, rows in aligned.items():
        print(
            label,
            "status",
            Counter(r.status for r in controls[label]),
            "reference matched",
            len(rows),
        )
        print("all common:", _stats([rows[t] for t in common]))
        moving = [rows[t] for t in common if rows[t][6] >= 1]
        if len(moving) >= 2:
            print("moving (reference speed >= 1 m/s):", _stats(moving))
        peak = max(common, key=lambda t: rows[t][5])
        print("peak", peak, rows[peak])
        with (args.output / f"{label}.csv").open("w", newline="", encoding="ascii") as f:
            writer = csv.writer(f)
            writer.writerow(
                (
                    "gpst_sod",
                    "status",
                    "east_m",
                    "north_m",
                    "up_m",
                    "horizontal_m",
                    "3d_m",
                    "reference_speed_mps",
                    "velocity_3d_error_mps",
                )
            )
            writer.writerows((t, *rows[t]) for t in sorted(rows))
    print("max reference baseline m", max(dist(base, r[0]) for r in reference.values()))


if __name__ == "__main__":
    main()
