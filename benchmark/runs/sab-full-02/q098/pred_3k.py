#!/usr/bin/env python
"""
Chain quality control for a single-cell TCR/RNA-seq MuData object (10x 3k T cells
from cancer: tumor, NAT, peripheral blood).

The script is standalone (only h5py / numpy / pandas / matplotlib are required) and
re-implements the chain-QC workflow of scirpy:

    ir.pp.index_chains(mdata)   ->  re-indexes the chains of each cell according to the
                                    "dual IR" receptor model (primary/secondary VJ and
                                    VDJ chains, "multichain" flag).
    ir.tl.chain_qc(mdata)       ->  adds `receptor_type`, `receptor_subtype` and
                                    `chain_pairing` annotations to `mdata.obs`.

Finally, the number of cells falling into each chain-pairing category is drawn as a
stacked bar chart, where the stacks are coloured by the tissue source
(Tumor / NAT / Blood), and saved to `pred_results/3k_pred.png`.

Usage:
    python pred_3k.py [path/to/3kdata.h5mu] [path/to/out.png]
"""

from __future__ import annotations

import json
import os
import sys

import h5py
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# --------------------------------------------------------------------------------------
# Constants of the scirpy receptor model
# --------------------------------------------------------------------------------------
VJ_LOCI = ("TRA", "TRG", "IGK", "IGL")
VDJ_LOCI = ("TRB", "TRD", "IGH")

# Sort keys used by scirpy's `index_chains` to rank the chains of a cell,
# highest priority first. (`umi_count` is not present in this dataset and is skipped.)
SORT_CHAINS_BY = (
    ("umi_count", 0),
    ("duplicate_count", 0),
    ("consensus_count", 0),
    ("junction", ""),
    ("junction_aa", ""),
)

AIRR_FIELDS = (
    "locus",
    "productive",
    "junction",
    "junction_aa",
    "consensus_count",
    "duplicate_count",
)


# --------------------------------------------------------------------------------------
# Decoding of the awkward-array encoded AIRR chains stored in `mod/airr/obsm/airr`
# --------------------------------------------------------------------------------------
def _read_strings(ds) -> list[str]:
    """Read an HDF5 dataset of strings as a python list of str."""
    out = []
    for v in ds[()]:
        if isinstance(v, (bytes, np.bytes_)):
            v = v.decode("utf-8")
        out.append(str(v))
    return out


def _decode_strings(offsets: np.ndarray, raw: bytes) -> list[str]:
    """Decode a list of utf-8 strings stored as a char ListOffsetArray."""
    return [raw[offsets[i] : offsets[i + 1]].decode("utf-8") for i in range(len(offsets) - 1)]


def _decode_flat(form: dict, grp: h5py.Group):
    """Decode a (non-nested) awkward-array node into a python list / numpy array.

    Buffers are stored in `grp` using the naming scheme `<form_key>-offsets`,
    `<form_key>-data` and `<form_key>-index`.
    """
    cls = form["class"]
    fk = form.get("form_key")

    if cls == "EmptyArray":
        return None  # all values are missing

    if cls == "NumpyArray":
        data = grp[f"{fk}-data"][()]
        inner = form.get("inner_shape") or []
        if inner:
            data = data.reshape((-1, *inner))
        return data

    if cls == "ListOffsetArray":
        offsets = grp[f"{fk}-offsets"][()]
        content = form["content"]
        params = content.get("parameters") or {}
        if (
            content.get("class") == "NumpyArray"
            and content.get("primitive") == "uint8"
            and params.get("__array__") == "char"
        ):
            raw = grp[f"{content['form_key']}-data"][()].tobytes()
            return _decode_strings(offsets, raw)
        raise NotImplementedError(f"Unsupported ListOffsetArray content: {content}")

    if cls == "IndexedOptionArray":
        index = grp[f"{fk}-index"][()]
        content = _decode_flat(form["content"], grp)
        if content is None:
            return [None] * len(index)
        return [content[j] if j >= 0 else None for j in index]

    raise NotImplementedError(f"Unsupported awkward node: {cls}")


def read_airr_chains(h5mu_path: str, mod: str = "airr") -> list[list[dict]]:
    """Read the per-cell list of AIRR chains from a `.h5mu` file.

    Returns
    -------
    List with one entry per cell of the AIRR modality. Each entry is a list of chain
    dictionaries with the keys `locus`, `productive`, `junction`, `junction_aa`,
    `consensus_count` and `duplicate_count`.
    """
    with h5py.File(h5mu_path, "r") as f:
        grp = f["mod"][mod]["obsm"]["airr"]
        form = json.loads(grp.attrs["form"])

        assert form["class"] == "ListOffsetArray", form["class"]
        cell_offsets = grp[f"{form['form_key']}-offsets"][()]

        rec = form["content"]
        assert rec["class"] == "RecordArray", rec["class"]
        fields = rec["fields"]

        cols = {}
        for name, cform in zip(fields, rec["contents"]):
            if name in AIRR_FIELDS:
                cols[name] = _decode_flat(cform, grp)

    for name in AIRR_FIELDS:
        assert name in cols, f"field {name} missing in AIRR data"
    flat_len = int(cell_offsets[-1])
    for name, col in cols.items():
        assert len(col) == flat_len, (name, len(col), flat_len)

    chains: list[list[dict]] = []
    for i in range(len(cell_offsets) - 1):
        start, stop = int(cell_offsets[i]), int(cell_offsets[i + 1])
        chains.append([{name: cols[name][j] for name in AIRR_FIELDS} for j in range(start, stop)])
    return chains


def read_obs(h5mu_path: str, mod: str, columns: tuple[str, ...]) -> pd.DataFrame:
    """Read `obs` columns of a modality and align them to the MuData observations."""
    with h5py.File(h5mu_path, "r") as f:
        obs_grp = f["mod"][mod]["obs"]
        index = _read_strings(obs_grp["_index"])
        mdata_index = _read_strings(f["obs"]["_index"])

        data = {}
        for col in columns:
            node = obs_grp[col]
            if isinstance(node, h5py.Group) and node.attrs.get("encoding-type") == "categorical":
                categories = _read_strings(node["categories"])
                codes = node["codes"][()]
                values = [categories[c] if c >= 0 else None for c in codes]
            else:
                values = list(node[()])
            data[col] = values

    mod_obs = pd.DataFrame(data, index=index)
    # align the modality observations to the MuData observations by barcode.
    # (`obsmap` holds the equivalent 1-based positional mapping.)
    aligned = mod_obs.reindex(mdata_index)
    assert aligned.notna().all().all()
    return aligned


# --------------------------------------------------------------------------------------
# scirpy.util._is_na
# --------------------------------------------------------------------------------------
def is_na(value) -> bool:
    """scirpy's definition of a missing value."""
    if value is None:
        return True
    if isinstance(value, float) and np.isnan(value):
        return True
    if value is pd.NA or value is pd.NaT:
        return True
    if isinstance(value, str):
        return value in ("NaN", "nan", "None", "N/A", "")
    return False


# --------------------------------------------------------------------------------------
# ir.pp.index_chains
# --------------------------------------------------------------------------------------
def index_chains(cells: list[list[dict]]) -> dict:
    """Select the primary/secondary VJ and VDJ chain of each cell.

    Mirrors `scirpy.pp.index_chains` with default parameters:
      * filter: keep only productive chains with a CDR3 amino-acid sequence
      * rank chains by duplicate_count, consensus_count, junction, junction_aa
      * clip to two chains per receptor arm and flag cells with >2 chains as multichain
    """
    n_cells = len(cells)
    selected: list[dict[str, dict | None]] = []
    is_multichain = np.zeros(n_cells, dtype=bool)

    for i, chains in enumerate(cells):
        # keep only productive chains that have a junction_aa sequence
        keep = [
            k for k, c in enumerate(chains) if bool(c["productive"]) and not is_na(c["junction_aa"])
        ]

        cell_sel: dict[str, dict | None] = {}
        for arm, loci in (("VJ", VJ_LOCI), ("VDJ", VDJ_LOCI)):
            idx = [k for k in keep if chains[k]["locus"] in loci]
            # successive stable sorts, from the least to the most important key
            for key, default in reversed(SORT_CHAINS_BY):
                if key not in AIRR_FIELDS:
                    continue

                def _sort_key(k, key=key, default=default):
                    v = chains[k].get(key, default)
                    return default if v is None else v

                idx = sorted(idx, key=_sort_key, reverse=True)

            if len(idx) > 2:
                is_multichain[i] = True
            for pos in range(2):
                cell_sel[f"{arm}_{pos + 1}"] = chains[idx[pos]] if pos < len(idx) else None
        selected.append(cell_sel)

    return {"chains": selected, "multichain": is_multichain}


# --------------------------------------------------------------------------------------
# ir.tl.chain_qc
# --------------------------------------------------------------------------------------
def chain_qc(indexed: dict) -> pd.DataFrame:
    """Annotate receptor type, receptor subtype and chain pairing (scirpy chain_qc)."""
    sel = indexed["chains"]
    n = len(sel)

    def has(name: str) -> np.ndarray:
        return np.array([s[name] is not None for s in sel], dtype=bool)

    def junction_present(name: str) -> np.ndarray:
        return np.array(
            [s[name] is not None and not is_na(s[name]["junction_aa"]) for s in sel], dtype=bool
        )

    mask_has_ir = has("VJ_1") | has("VJ_2") | has("VDJ_1") | has("VDJ_2")
    mask_multichain = mask_has_ir & indexed["multichain"]

    def loci(arm: str) -> list[tuple]:
        return [
            (
                s[f"{arm}_1"]["locus"] if s[f"{arm}_1"] else None,
                s[f"{arm}_2"]["locus"] if s[f"{arm}_2"] else None,
            )
            for s in sel
        ]

    def any_locus(loc_list: list[tuple], name: str) -> np.ndarray:
        return np.array([name in row for row in loc_list], dtype=bool)

    vj_loci = loci("VJ")
    vdj_loci = loci("VDJ")

    has_tra = any_locus(vj_loci, "TRA")
    has_trg = any_locus(vj_loci, "TRG")
    has_igk = any_locus(vj_loci, "IGK")
    has_igl = any_locus(vj_loci, "IGL")
    has_trb = any_locus(vdj_loci, "TRB")
    has_trd = any_locus(vdj_loci, "TRD")
    has_igh = any_locus(vdj_loci, "IGH")

    has_tr = has_tra | has_trg | has_trb | has_trd
    has_ig = has_igk | has_igl | has_igh

    # ---- receptor_type ----
    receptor_type = np.full(n, "ambiguous", dtype=object)
    receptor_type[~mask_has_ir] = "no IR"
    receptor_type[has_tr & ~has_ig] = "TCR"
    receptor_type[~has_tr & has_ig] = "BCR"
    receptor_type[mask_multichain] = "multichain"

    # ---- receptor_subtype ----
    receptor_subtype = np.full(n, "ambiguous", dtype=object)
    receptor_subtype[~mask_has_ir] = "no IR"
    receptor_subtype[(has_tra | has_trb) & ~(has_trg | has_trd | has_ig)] = "TRA+TRB"
    receptor_subtype[(has_trg | has_trd) & ~(has_tra | has_trb | has_ig)] = "TRG+TRD"
    receptor_subtype[has_igh & ~(has_igk | has_igl | has_tr)] = "IGH"
    receptor_subtype[has_igl & ~(has_tr | has_igk)] = "IGH+IGL"
    receptor_subtype[has_igk & ~(has_tr | has_igl)] = "IGH+IGK"
    receptor_subtype[has_igl & has_igk & ~has_tr & has_igh] = "IGH+IGK/L"
    receptor_subtype[mask_multichain] = "multichain"

    # ---- chain_pairing ----
    mask_ambiguous = receptor_subtype == "ambiguous"
    m_vj1 = junction_present("VJ_1")
    m_vdj1 = junction_present("VDJ_1")
    m_vj2 = junction_present("VJ_2")
    m_vdj2 = junction_present("VDJ_2")

    chain_pairing = np.empty(n, dtype=object)
    chain_pairing[~mask_has_ir] = "no IR"
    chain_pairing[m_vj1] = "orphan VJ"
    chain_pairing[m_vdj1] = "orphan VDJ"
    chain_pairing[m_vj1 & m_vdj1] = "single pair"
    chain_pairing[m_vj1 & m_vdj1 & m_vj2] = "extra VJ"
    chain_pairing[m_vj1 & m_vdj1 & m_vdj2] = "extra VDJ"
    chain_pairing[m_vj1 & m_vdj1 & m_vj2 & m_vdj2] = "two full chains"
    chain_pairing[mask_ambiguous] = "ambiguous"
    chain_pairing[mask_multichain] = "multichain"

    # sanity check from scirpy: a junction_aa implies an immune receptor chain
    for flag in (m_vj1, m_vdj1, m_vj2, m_vdj2):
        assert np.setdiff1d(np.where(flag)[0], np.where(mask_has_ir)[0]).size == 0

    return pd.DataFrame(
        {
            "receptor_type": receptor_type,
            "receptor_subtype": receptor_subtype,
            "chain_pairing": chain_pairing,
        }
    )


# --------------------------------------------------------------------------------------
# plotting:  ir.pl.group_abundance(mdata, groupby="airr:chain_pairing",
#                                  target_col="gex:source")
# --------------------------------------------------------------------------------------
def plot_chain_pairing_by_source(
    qc: pd.DataFrame, source: pd.Series, out_png: str
) -> pd.DataFrame:
    df = pd.DataFrame({"chain_pairing": qc["chain_pairing"].values, "source": source.values})
    df = df.dropna(subset=["chain_pairing", "source"])

    abundance = df.groupby(["chain_pairing", "source"], observed=True).size().unstack(fill_value=0)
    # scirpy sorts both axes by descending total number of cells
    abundance = abundance.loc[abundance.sum(axis=1).sort_values(ascending=False).index, :]
    abundance = abundance.loc[:, abundance.sum(axis=0).sort_values(ascending=False).index]

    fig, ax = plt.subplots(figsize=(5.2, 3.6), dpi=200)
    abundance.plot.bar(
        ax=ax,
        stacked=True,
        grid=False,
        width=0.75,
        color=["#1f77b4", "#ff7f0e", "#279e68", "#d62728", "#9467bd", "#8c564b"],
    )

    ax.set_title("Number of cells in chain_pairing by source", fontsize=10)
    ax.set_xlabel("chain_pairing", fontsize=8)
    ax.set_ylabel("Number of cells", fontsize=8)
    ax.set_xticklabels(ax.get_xticklabels(), fontsize=8, rotation=30, ha="right")
    ax.tick_params(axis="both", labelsize=8)
    ax.get_xaxis().set_tick_params(length=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(
        title="source",
        loc="upper left",
        bbox_to_anchor=(1.02, 1),
        title_fontsize=8,
        fontsize=8,
        frameon=False,
    )
    ax.grid(False)
    fig.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=200)
    plt.close(fig)
    return abundance


def main() -> None:
    h5mu_path = sys.argv[1] if len(sys.argv) > 1 else "benchmark/datasets/cell_3k/3kdata.h5mu"
    out_png = sys.argv[2] if len(sys.argv) > 2 else "pred_results/3k_pred.png"

    # ---- load data ----
    cells = read_airr_chains(h5mu_path)
    obs = read_obs(h5mu_path, "gex", ("source", "sample", "patient"))
    n_cells = len(cells)
    assert len(obs) == n_cells, (len(obs), n_cells)

    # ---- chain QC ----
    indexed = index_chains(cells)
    qc = chain_qc(indexed)
    qc.index = obs.index
    qc["source"] = obs["source"].values

    print("=" * 70)
    print(f"Cells: {n_cells}    chains (total): {sum(len(c) for c in cells)}")
    print("=" * 70)
    print("\nreceptor_type:")
    print(qc["receptor_type"].value_counts().to_string())
    print("\nreceptor_subtype:")
    print(qc["receptor_subtype"].value_counts().to_string())
    print("\nchain_pairing:")
    print(qc["chain_pairing"].value_counts().to_string())

    frac_multi = (
        qc["chain_pairing"].isin(["extra VJ", "extra VDJ", "two full chains", "multichain"]).sum()
        / n_cells
    )
    print(f"\nFraction of cells with more than one pair of TCRs: {frac_multi:.2f}")
    kept = (~qc["chain_pairing"].isin(["multichain", "orphan VJ", "orphan VDJ"])).sum()
    print(f"Cells remaining after removing multichain / orphan chains: {kept}")

    # ---- stacked bar chart ----
    abundance = plot_chain_pairing_by_source(qc, qc["source"], out_png)
    print("\nNumber of cells per chain_pairing and source:")
    print(abundance.to_string())
    print(f"\nFigure saved to: {out_png}")


if __name__ == "__main__":
    main()
