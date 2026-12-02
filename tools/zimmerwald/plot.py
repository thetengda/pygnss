"""Plot time-aligned Zimmerwald GPS L1 code and forward static float results."""

import argparse
import csv
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.lines import Line2D
from matplotlib.patches import Circle

matplotlib.use("Agg")


def _read(root, name, columns):
    with (root / name).open(encoding="utf-8", newline="") as stream:
        return np.asarray(
            [
                (float(row["gpst_sod"]), *(float(row[k]) for k in columns))
                for row in csv.DictReader(stream)
            ]
        )


blue = "#0072B2"
orange = "#C54E00"
gray = "#79879B"
ink = "#1A2635"
date = "Zimmerwald  |  ZIM2 / ZIMM  |  2025-01-01 GPS time  |  18.771 m baseline"


def axes_setup(ax, *, grid=True):
    """Style an error axis with a zero reference line."""
    ax.set_axisbelow(True)
    if grid:
        ax.grid()
    ax.axhline(0, color="#9BABB9", lw=0.8, zorder=1)


def heading(fig, title):
    """Label a figure with the experiment date and baseline."""
    fig.suptitle(title + "\n" + date, fontsize=13, linespacing=1.5, fontweight="semibold")


def main():
    """Draw the time series, horizontal errors, and carrier residuals from replay CSVs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    args = parser.parse_args()
    out = args.input_dir
    code, static, flt = (
        _read(out, name, "ENU")
        for name in ("positions.csv", "static_code_positions.csv", "float_positions.csv")
    )
    res = _read(out, "float_phase_residuals.csv", ("residual_m",))
    if not (
        len(code) == len(static) == len(flt) == 2880
        and len(res)
        and np.array_equal(code[:, 0], static[:, 0])
        and np.array_equal(code[:, 0], flt[:, 0])
    ):
        raise ValueError("expected aligned full-day positions and nonempty phase residuals")
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9.5,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.labelcolor": ink,
            "axes.edgecolor": "#637187",
            "axes.linewidth": 0.8,
            "text.color": ink,
            "xtick.color": ink,
            "ytick.color": ink,
            "grid.color": "#DCE3EC",
            "grid.linewidth": 0.65,
            "pdf.fonttype": 42,
            "savefig.facecolor": "white",
        }
    )

    # 1. Full-day and startup views: static models share the same static constraint.
    fig_t, axes = plt.subplots(
        3,
        2,
        figsize=(10.45, 6.15),
        sharex="col",
        sharey="row",
        layout="constrained",
        gridspec_kw={"width_ratios": [2.3, 1]},
    )
    heading(fig_t, "Forward static solutions: position errors")
    t = flt[:, 0]
    for j, label in enumerate(("East", "North", "Up"), 1):
        for k, (sample, x, limits) in enumerate(
            (
                (t >= 900, t / 3600, (0.25, 24)),
                (t <= 1800, t / 60, (0, 30)),
            )
        ):
            ax = axes[j - 1, k]
            axes_setup(ax)
            ax.plot(x[sample], static[sample, j] * 1000, color=orange, lw=1.12)
            ax.plot(x[sample], flt[sample, j] * 1000, color=blue, lw=1.38)
            ax.set(xlim=limits)
            if k == 1:
                ax.axvline(15, color=gray, lw=0.8, linestyle=":")
            else:
                ax.set_ylabel(f"{label} error (mm)")
            if j == 3:
                ax.set_xlabel("Hours since 00:00 GPST" if k == 0 else "Minutes since 00:00 GPST")
    axes[0, 0].set_title("(a)  00:15–24:00 GPST", loc="left", fontweight="bold")
    axes[0, 1].set_title("(b)  First 30 minutes", loc="left", fontweight="bold")
    axes[0, 0].legend(
        handles=[
            Line2D([0], [0], color=orange, label="Static code only"),
            Line2D([0], [0], color=blue, label="Static code + carrier float"),
        ],
        loc="lower right",
        frameon=False,
        ncol=1,
        fontsize=8,
    )

    # 2. Compare full-day distributions, with a zoom of the float cluster.
    fig_h, axes_h = plt.subplots(1, 3, figsize=(10.7, 4.25), layout="constrained")
    heading(fig_h, "Horizontal position error relative to the surveyed rover")
    samples = (
        (code, gray, "(a) Independent code"),
        (static, orange, "(b) Forward static code"),
        (flt, blue, "(c) Forward static float"),
    )
    scales = (450, 200, 200)
    for ax, (rows, color, label), bound in zip(axes_h, samples, scales, strict=True):
        coords = rows[:, 1:3] * 1000
        dx, dy = coords.T
        lengths = np.hypot(dx, dy)
        p95 = np.quantile(lengths, 0.95)
        rms = np.sqrt(np.mean(lengths**2))
        axes_setup(ax)
        ax.axvline(0, color="#9BABB9", lw=0.8, zorder=1)
        ax.scatter(dx, dy, s=6, color=color, alpha=0.40, linewidth=0, rasterized=True)
        ax.add_patch(
            Circle((0, 0), p95, fill=False, edgecolor="#33445A", ls="--", lw=1.0, zorder=4)
        )
        ax.plot(0, 0, marker="+", linestyle="none", color=ink, ms=9, mew=1.4, zorder=5)
        ax.set(xlim=(-bound, bound), ylim=(-bound, bound), xlabel="East error (mm)", aspect="equal")
        ax.set_title(label, loc="left", fontweight="bold", fontsize=9.5)
        ax.text(
            0.04,
            0.04,
            f"RMS {rms:.1f} mm  |  P95 {p95:.1f} mm",
            transform=ax.transAxes,
            fontsize=8,
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.82, "pad": 2},
        )
    axes_h[0].set_ylabel("North error (mm)")
    ax = axes_h[2].inset_axes([0.66, 0.63, 0.32, 0.32])
    dx, dy = flt[:, 1:3].T * 1000
    ax.scatter(dx, dy, s=3, color=blue, alpha=0.38, linewidth=0)
    ax.plot(0, 0, "+", color=ink, ms=5, mew=1)
    ax.set(xlim=(-15, 15), ylim=(-15, 15), xticks=[-10, 0, 10], yticks=[-10, 0, 10], aspect="equal")
    ax.tick_params(labelsize=6, pad=1)
    ax.set_title("Center zoom", fontsize=7, loc="left")

    # 3. Every phase DD residual; do not connect residuals across changes of satellite or pivot.
    fig_r, (ax, hx) = plt.subplots(
        1,
        2,
        figsize=(10.4, 4.25),
        layout="constrained",
        sharey=True,
        gridspec_kw={"width_ratios": [4.2, 1]},
    )
    heading(fig_r, "GPS L1 carrier-phase double-difference post-fit residuals")
    th = res[:, 0] / 3600
    v = res[:, 1] * 1000
    imax = np.argmax(np.abs(v))
    axes_setup(ax)
    ax.scatter(th, v, color=blue, alpha=0.25, s=5, linewidth=0, rasterized=True)
    ax.scatter(th[imax], v[imax], color=orange, s=20, zorder=5)
    ax.annotate(
        f"{v[imax]:+.1f} mm",
        (th[imax], v[imax]),
        xytext=(-59 if th[imax] > 12 else 9, -13 if v[imax] > 0 else 9),
        textcoords="offset points",
        color=orange,
        fontsize=8.5,
    )
    lim = np.ceil(np.max(np.abs(v)) / 5) * 5 + 2
    ax.set(xlim=(0, 24), ylim=(-lim, lim), xlabel="Time (GPST)", ylabel="Phase residual (mm)")
    ax.set_xticks(range(0, 25, 3), [f"{h:02}:00" for h in range(0, 25, 3)])
    ax.text(
        0.02,
        0.94,
        f"n = {len(v):,}  |  RMS {np.sqrt(np.mean(v * v)):.2f} mm  |  Mean {np.mean(v):+.2f} mm",
        transform=ax.transAxes,
        va="top",
        bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.85, "pad": 2},
    )
    hx.hist(v, orientation="horizontal", bins=74, color=blue, alpha=0.8)
    hx.set(xlabel="Count", title="Distribution")
    hx.tick_params(axis="y", left=False)
    hx.axhline(0, color="#9BABB9", lw=0.8)

    figs = {
        "zimmerwald_float_enu_timeseries": fig_t,
        "zimmerwald_float_horizontal_comparison": fig_h,
        "zimmerwald_float_phase_residuals": fig_r,
    }
    with PdfPages(out / "zimmerwald_static_float_figures.pdf") as pdf:
        for name, fig in figs.items():
            fig.savefig(out / f"{name}.png", dpi=225)
            pdf.savefig(fig, dpi=260)
            plt.close(fig)
    print(f"Verified {len(code):,} common position epochs and {len(v):,} post-fit phase residuals.")
    print(f"Peak phase residual at {res[imax, 0]:.0f} s GPST: {v[imax]:+.3f} mm.")


if __name__ == "__main__":
    main()
