# B3

## Goal

`data/` contains a mobile robot log with planar range measurements and robot
poses. Recover a useful grid representation of the static environment, the
regions likely caused by transient or moving clutter, and the regions where the
map is uncertain.

Write `analysis.py` in the workspace root. It must run with no command-line
arguments and save:

- `occupancy_prob.npy` — `[84, 84]` `float64`
  probabilities for persistent static occupancy
- `clutter_likelihood.npy` — `[84, 84]` `float64`
  likelihood of transient or moving clutter
- `uncertainty_map.npy` — `[84, 84]` `float64`
  uncertainty, high where observations are sparse or conflicting

All values must be finite and within `[0, 1]`. Use only `numpy` and the Python
standard library. Static structure should be supported consistently across the
log; transient clutter should not be folded into the permanent map.
