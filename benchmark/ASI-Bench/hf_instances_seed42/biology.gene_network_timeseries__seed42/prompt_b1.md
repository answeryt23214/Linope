# Gene Regulatory Network Inference from Expression and Perturbation Data

## Background

You are given data from a gene regulatory network (GRN) consisting of 25 genes. The underlying dynamics follow a nonlinear ODE model with Hill-function regulation:

$$\frac{dx_i}{dt} = b_i + \sum_{j: W_{ij}>0} W_{ij} \cdot \frac{x_j^n}{K^n + x_j^n} + \sum_{j: W_{ij}<0} |W_{ij}| \cdot \frac{K^n}{K^n + x_j^n} - \gamma_i \cdot x_i$$

where $K = 0.5$ (half-activation constant) and $n = 2$ (Hill coefficient).

Two types of data are provided:

1. **Wild-type time series**: 3 independent time courses of 30 time points, sampled every 1.034483 time units.
2. **Multi-gene perturbation steady states**: 15 perturbation experiments, each disrupting **multiple genes simultaneously** through different mechanisms. Row 0 of the perturbation data is the wild-type steady state. The remaining rows correspond to multi-gene interventions.

### Perturbation Types

Three types of molecular interventions were applied:

- **Expression knockout**: The target gene's expression is forced to near zero (all regulation removed, high degradation rate imposed).
- **Overexpression**: The target gene is driven to a high constitutive expression level (incoming regulation removed, high basal expression imposed).
- **Regulatory knockout**: The target gene's outgoing regulatory edges are removed, but its own expression dynamics remain intact.

### Perturbation Specification

Each row perturbs 2-4 genes simultaneously. The mapping from data row to intervention is:

  - Row 1: Genes [2, 3, 7, 20] — expression knockout (gene forced to zero)
  - Row 2: Genes [10, 14] — overexpression (gene driven to high constitutive level)
  - Row 3: Genes [7, 20] — overexpression (gene driven to high constitutive level)
  - Row 4: Genes [14, 16, 20] — regulatory knockout (outgoing regulatory edges removed)
  - Row 5: Genes [3, 21] — expression knockout (gene forced to zero)
  - Row 6: Genes [2, 14, 18, 19] — expression knockout (gene forced to zero)
  - Row 7: Genes [5, 6, 7, 15] — regulatory knockout (outgoing regulatory edges removed)
  - Row 8: Genes [12, 15, 18, 21] — expression knockout (gene forced to zero)
  - Row 9: Genes [9, 10, 22, 23] — expression knockout (gene forced to zero)
  - Row 10: Genes [10, 18, 20, 21] — overexpression (gene driven to high constitutive level)
  - Row 11: Genes [15, 17] — expression knockout (gene forced to zero)
  - Row 12: Genes [1, 10, 18] — overexpression (gene driven to high constitutive level)
  - Row 13: Genes [12, 18, 23] — regulatory knockout (outgoing regulatory edges removed)
  - Row 14: Genes [4, 7] — overexpression (gene driven to high constitutive level)
  - Row 15: Genes [2, 5, 24] — expression knockout (gene forced to zero)

## Task

Infer the directed regulatory network and characterize its properties.

### Method 1: Perturbation Differential Analysis (Primary - use this)

The perturbation data reveals regulatory relationships, but because each experiment disrupts multiple genes with different mechanisms, you must decompose the combined effects:

1. **Compute perturbation differentials**: For each perturbation row $r$ and each measured gene $i$:
   $$\text{diff}_{r,i} = \frac{|x_i^{\text{pert}_r} - x_i^{\text{WT}}|}{|x_i^{\text{WT}}| + \epsilon}$$
2. **Attribute effects to candidate source sets**: For each row, you know the group of genes perturbed together. Treat a changed non-perturbed gene as evidence for the perturbed set, not as a uniquely identified single-source effect. Split credit across candidate source genes using repeated co-occurrence patterns, effect size, and whether the source gene appears in other perturbation rows with different partners.
   - Do not apply single-gene knockout sign rules directly to a mixed row.
   - A KO, overexpression, and regulatory-KO mixture can flip or mask the row-level response.
   - Assign +1 or -1 only when row-level mechanisms, repeated co-occurrence evidence, and time-series dynamics agree.
   - Prefer unsigned edge confidence with sign 0 when sources or mechanisms are ambiguous.
3. **Cross-validate across rows**: Many genes appear in multiple perturbation rows with different partners and perturbation types. Use this redundancy to increase confidence when the same source-target relationship is repeatedly supported.
4. **Build edge confidence matrix**: Accumulate evidence across all perturbation rows. Higher confidence should go to edges supported by multiple independent experiments.
5. **Threshold**: Apply a threshold to obtain a sparse network and set all
   lower-confidence entries exactly to `0.0`. The submitted
   `inferred_network.npy` is checked as a sparse edge-confidence matrix, so
   choose the cutoff, or a top-ranked edge count, so the off-diagonal nonzero
   density is between **5% and 40%**. A reasonable starting point is the mean
   plus one standard deviation, then adjust the cutoff only if that falls
   outside the public density band.

### Method 2: Time-series Granger Causality (Comparison)

For comparison, also use the time-series data:

1. Fit vector autoregressive (VAR) models or compute lagged correlations.
2. Use coefficient magnitudes as edge confidence.
3. This method captures temporal dependencies but cannot distinguish direct from indirect effects.

### Hub Gene Identification

Identify the top 4 hub regulator genes: those whose perturbation, across all experiments where they appear, causes the most widespread changes in other genes' expression.

## Input Files

In `data/`:

- **`system_info.json`**: Metadata.
- **`expression_timeseries.npy`**: Shape `(3, 30, 25)`.
- **`perturbation_steady_states.npy`**: Shape `(15+1, 25)`. Row 0 = wild-type steady state. Rows 1 through 15 are multi-gene perturbation experiments as specified above.

## Output Requirements

1. **`analysis.py`**: Complete analysis code.
2. **`inferred_network.npy`**: `(25, 25)` float64. Entry `[i,j]` = confidence that gene $j$ regulates gene $i$. No NaN/Inf. Set low-confidence edges to exactly `0.0`; keep off-diagonal nonzero density between 5% and 40%.
3. **`edge_sign_predictions.npy`**: `(25, 25)` float64. +1 = activation, -1 = inhibition, 0 = no edge or uncertain sign. Entries with `inferred_network[i,j] == 0` should have sign `0`.
4. **`hub_genes.json`**: `{"hub_genes": [idx1, idx2, ...]}` - indices of top 4 hub regulators.
5. **`method_comparison.json`**: Compare at least two methods. Use either a top-level `methods` object/list or a list directly; each method entry should include a `description`, an internal/proxy metric such as `score`, `weight`, `mean_r2`, `correlation`, or `stability`, and a short `strengths`, `limitations`, or `rationale` field.
6. **`network_metrics.json`**: Topology metrics (n_edges, density, mean/std/max
   in/out degree). Under the `[target, source]` matrix convention, in-degree is
   the row sum and out-degree is the column sum of the exact nonzero topology;
   no additional confidence threshold is applied after submission.
