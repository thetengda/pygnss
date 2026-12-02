# pygnss.rtk

`pygnss.rtk` is an importable scaffold for receiver-independent relative
positioning. It does not yet read observations or produce a solution.

The RTK workflow will handle epoch pairing, double differences, observation
quality checks, and carrier-phase ambiguity management. RINEX parsing belongs
to `gnssio`, observation models to `frontend`, and numerical estimation to
`backend`. `gsdcgo` can use the same RTK workflow with GSDC inputs later.

The first milestone is a GPS L1 code-only double-difference solution from two
RINEX observation files and a broadcast navigation file, with an explicitly
supplied base ECEF position. Start with synchronized, open-sky, survey-grade
short-baseline data and independently known station coordinates. GSDC is a
later stress test, not the initial acceptance dataset.
