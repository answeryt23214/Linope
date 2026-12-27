"""Compute TCR chain quality control information and plot chain-pairing usage.

Reads the single-cell TCR/RNA-seq MuData file, runs the scirpy chain indexing /
chain QC logic manually from the stored AIRR rearrangements, and draws a
stacked bar chart of the number of cells in each chain-pairing category,
coloured by tissue source (Tumor, NAT, Blood).

The HDF5 file is read through the HDF5 C library bundled with rasterio so the
program does not require h5py, muon, or scirpy at runtime.
"""

from __future__ import annotations

import ctypes
import glob
import importlib.util
import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Minimal read-only HDF5 access through the HDF5 library shipped with rasterio
# ---------------------------------------------------------------------------
class HDF5Reader:
    def __init__(self, path: str | os.PathLike[str]):
        lib_dir = self._find_hdf5_lib_dir()
        self._dll_dir_handle = os.add_dll_directory(str(lib_dir))
        dll_candidates = sorted(glob.glob(str(lib_dir / "hdf5-*.dll")))
        if not dll_candidates:
            dll_candidates = sorted(glob.glob(str(lib_dir / "hdf5*.dll")))
        if not dll_candidates:
            raise RuntimeError(f"Could not find the HDF5 DLL in {lib_dir}")

        lib = ctypes.WinDLL(dll_candidates[0])
        self._lib = lib

        lib.H5open.argtypes = []
        lib.H5open.restype = ctypes.c_int
        lib.H5Fopen.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_int64]
        lib.H5Fopen.restype = ctypes.c_int64
        lib.H5Dopen2.argtypes = [ctypes.c_int64, ctypes.c_char_p, ctypes.c_int64]
        lib.H5Dopen2.restype = ctypes.c_int64
        lib.H5Dget_space.argtypes = [ctypes.c_int64]
        lib.H5Dget_space.restype = ctypes.c_int64
        lib.H5Sget_simple_extent_ndims.argtypes = [ctypes.c_int64]
        lib.H5Sget_simple_extent_ndims.restype = ctypes.c_int
        lib.H5Sget_simple_extent_dims.argtypes = [
            ctypes.c_int64,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        lib.H5Sget_simple_extent_dims.restype = ctypes.c_int
        lib.H5Dget_type.argtypes = [ctypes.c_int64]
        lib.H5Dget_type.restype = ctypes.c_int64
        lib.H5Tget_class.argtypes = [ctypes.c_int64]
        lib.H5Tget_class.restype = ctypes.c_int
        lib.H5Tget_size.argtypes = [ctypes.c_int64]
        lib.H5Tget_size.restype = ctypes.c_size_t
        lib.H5Tis_variable_str.argtypes = [ctypes.c_int64]
        lib.H5Tis_variable_str.restype = ctypes.c_int
        lib.H5Dread.argtypes = [
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_void_p,
        ]
        lib.H5Dread.restype = ctypes.c_int
        lib.H5Sclose.argtypes = [ctypes.c_int64]
        lib.H5Sclose.restype = ctypes.c_int
        lib.H5Dclose.argtypes = [ctypes.c_int64]
        lib.H5Dclose.restype = ctypes.c_int
        lib.H5Fclose.argtypes = [ctypes.c_int64]
        lib.H5Fclose.restype = ctypes.c_int

        lib.H5open()
        self._fid = lib.H5Fopen(os.fsencode(str(path)), 0, 0)
        if self._fid < 0:
            raise RuntimeError(f"Could not open HDF5 file: {path}")

    @staticmethod
    def _find_hdf5_lib_dir() -> Path:
        candidates: list[Path] = []
        spec = importlib.util.find_spec("rasterio")
        if spec is not None and spec.origin is not None:
            pkg_dir = Path(spec.origin).resolve().parent
            candidates.extend(
                [
                    pkg_dir.parent / "rasterio.libs",
                    pkg_dir / ".deps" / "rasterio.libs",
                ]
            )
        for base in (Path(sys.prefix), Path(sys.base_prefix)):
            candidates.extend(
                [
                    base / "Lib" / "site-packages" / "rasterio.libs",
                    base / "lib" / "rasterio.libs",
                ]
            )
        for candidate in candidates:
            if candidate.is_dir():
                return candidate
        raise RuntimeError("Could not locate rasterio's bundled HDF5 library directory")

    def read(self, name: str, dtype=None) -> np.ndarray:
        lib = self._lib
        did = lib.H5Dopen2(self._fid, name.encode("utf-8"), 0)
        if did < 0:
            raise KeyError(f"Could not open HDF5 dataset {name}")
        try:
            sid = lib.H5Dget_space(did)
            ndims = lib.H5Sget_simple_extent_ndims(sid)
            dims = (ctypes.c_uint64 * max(ndims, 1))()
            lib.H5Sget_simple_extent_dims(sid, dims, None)
            shape = tuple(int(dims[i]) for i in range(ndims))
            tid = lib.H5Dget_type(did)
            tclass = lib.H5Tget_class(tid)

            n_elements = int(np.prod(shape)) if shape else 1
            if tclass == 3:  # H5T_STRING
                is_var = lib.H5Tis_variable_str(tid) > 0
                if is_var:
                    buf = (ctypes.c_void_p * n_elements)()
                    rc = lib.H5Dread(
                        did,
                        tid,
                        0,
                        0,
                        0,
                        ctypes.cast(buf, ctypes.c_void_p),
                    )
                    if rc < 0:
                        raise RuntimeError(f"Failed to read string dataset {name}")
                    values = [
                        ctypes.string_at(ptr).decode("utf-8") if ptr else None
                        for ptr in buf
                    ]
                    return np.array(values, dtype=object).reshape(shape)
                # Fixed-length UTF-8 strings fallback
                raw = np.zeros((n_elements, lib.H5Tget_size(tid)), dtype=np.uint8)
                rc = lib.H5Dread(did, tid, 0, 0, 0, raw.ctypes.data)
                if rc < 0:
                    raise RuntimeError(f"Failed to read string dataset {name}")
                values = [
                    row.tobytes().rstrip(b"\x00").decode("utf-8") for row in raw
                ]
                return np.array(values, dtype=object).reshape(shape)

            if dtype is None:
                tsize = int(lib.H5Tget_size(tid))
                if tclass == 8:  # enum (boolean stored this way by anndata)
                    dtype = np.bool_
                elif tclass == 0:  # integer
                    dtype = {
                        1: np.int8,
                        2: np.int16,
                        4: np.int32,
                        8: np.int64,
                    }[tsize]
                elif tclass == 1:  # floating point
                    dtype = {4: np.float32, 8: np.float64}[tsize]
                else:
                    raise TypeError(f"Unsupported HDF5 datatype for {name}")
            arr = np.zeros(shape, dtype=dtype)
            rc = lib.H5Dread(did, tid, 0, 0, 0, arr.ctypes.data)
            if rc < 0:
                raise RuntimeError(f"Failed to read dataset {name}")
            return arr
        finally:
            try:
                lib.H5Sclose(sid)
            except Exception:
                pass
            lib.H5Dclose(did)

    def close(self) -> None:
        try:
            self._lib.H5Fclose(self._fid)
        except Exception:
            pass
        try:
            self._dll_dir_handle.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Decode categorical/awkward arrays stored in the MuData file
# ---------------------------------------------------------------------------
def _decode_optional_string(
    reader: HDF5Reader, base: str, idx_node: str, off_node: str, data_node: str
):
    idx = reader.read(f"{base}{idx_node}-index", np.int64)
    offsets = reader.read(f"{base}{off_node}-offsets", np.int64)
    data = reader.read(f"{base}{data_node}-data", np.uint8)
    raw = data.tobytes()
    content = [
        raw[int(offsets[i]) : int(offsets[i + 1])].decode("utf-8")
        for i in range(len(offsets) - 1)
    ]
    return [content[int(j)] if int(j) >= 0 else None for j in idx]


def _decode_categorical(reader: HDF5Reader, group: str):
    codes = reader.read(f"{group}/codes")
    categories = reader.read(f"{group}/categories")
    categories = [str(c) for c in categories]
    values = [categories[int(code)] if int(code) >= 0 else None for code in codes]
    return values, categories


# ---------------------------------------------------------------------------
# scirpy-compatible chain indexing and chain QC
# ---------------------------------------------------------------------------
VJ_LOCI = ("TRA", "TRG", "IGK", "IGL")
VDJ_LOCI = ("TRB", "TRD", "IGH")


def compute_chain_qc(reader: HDF5Reader):
    source, source_categories = _decode_categorical(reader, "mod/gex/obs/source")

    airr = "mod/airr/obsm/airr/"
    cell_offsets = reader.read(airr + "node0-offsets", np.int64)
    locus = _decode_optional_string(reader, airr, "node31", "node32", "node33")
    junction = _decode_optional_string(reader, airr, "node25", "node26", "node27")
    junction_aa = _decode_optional_string(reader, airr, "node28", "node29", "node30")
    productive = reader.read(airr + "node34-data", np.bool_)
    duplicate_count = reader.read(airr + "node17-data", np.int64)
    consensus_count = reader.read(airr + "node11-data", np.int64)

    n_cells = len(source)
    chain_pairing = []
    receptor_subtype = []
    receptor_type = []

    # Sort chains per cell/arm using scirpy's default priority:
    # duplicate_count, consensus_count, junction, junction_aa (descending).
    def sort_key(record: int):
        return (
            int(duplicate_count[record]),
            int(consensus_count[record]),
            junction[record] or "",
            junction_aa[record] or "",
        )

    for cell in range(n_cells):
        records = range(int(cell_offsets[cell]), int(cell_offsets[cell + 1]))
        # Default scirpy filter: productive and require_junction_aa
        filtered = [
            r
            for r in records
            if bool(productive[r]) and junction_aa[r] is not None
        ]
        vj = sorted(
            [r for r in filtered if locus[r] in VJ_LOCI], key=sort_key, reverse=True
        )
        vdj = sorted(
            [r for r in filtered if locus[r] in VDJ_LOCI], key=sort_key, reverse=True
        )

        has_ir = bool(vj or vdj)
        multichain = len(vj) > 2 or len(vdj) > 2

        vj_loci = [locus[r] for r in vj[:2]]
        vdj_loci = [locus[r] for r in vdj[:2]]

        has_tra = "TRA" in vj_loci
        has_trg = "TRG" in vj_loci
        has_igk = "IGK" in vj_loci
        has_igl = "IGL" in vj_loci
        has_trb = "TRB" in vdj_loci
        has_trd = "TRD" in vdj_loci
        has_igh = "IGH" in vdj_loci

        has_tr = has_tra or has_trg or has_trb or has_trd
        has_ig = has_igk or has_igl or has_igh

        type_t = has_tr and not has_ig
        type_b = (not has_tr) and has_ig
        subtype_tab = (has_tra or has_trb) and not (
            has_trg or has_trd or has_ig
        )
        subtype_tgd = (has_trg or has_trd) and not (
            has_tra or has_trb or has_ig
        )
        subtype_ighk = has_igk and not (has_tr or has_igl)
        subtype_ighl = has_igl and not (has_tr or has_igk)
        subtype_ighkl = has_igl and has_igk and not has_tr and has_igh
        subtype_igh = has_igh and not (has_igk or has_igl or has_tr)

        rtype = "ambiguous"
        if not has_ir:
            rtype = "no IR"
        elif type_t:
            rtype = "TCR"
        elif type_b:
            rtype = "BCR"
        if multichain:
            rtype = "multichain"
        receptor_type.append(rtype)

        subtype = "ambiguous"
        if not has_ir:
            subtype = "no IR"
        elif subtype_tab:
            subtype = "TRA+TRB"
        elif subtype_tgd:
            subtype = "TRG+TRD"
        elif subtype_igh:
            subtype = "IGH"
        elif subtype_ighl:
            subtype = "IGH+IGL"
        elif subtype_ighk:
            subtype = "IGH+IGK"
        elif subtype_ighkl:
            subtype = "IGH+IGK/L"
        if multichain:
            subtype = "multichain"
        receptor_subtype.append(subtype)

        mask_ambiguous = subtype == "ambiguous"
        has_vj1 = len(vj) >= 1
        has_vdj1 = len(vdj) >= 1
        has_vj2 = len(vj) >= 2
        has_vdj2 = len(vdj) >= 2

        pairing = "no IR"
        if has_ir:
            pairing = ""
            if has_vj1:
                pairing = "orphan VJ"
            if has_vdj1:
                pairing = "orphan VDJ"
            if has_vj1 and has_vdj1:
                pairing = "single pair"
            if has_vj1 and has_vdj1 and has_vj2:
                pairing = "extra VJ"
            if has_vj1 and has_vdj1 and has_vdj2:
                pairing = "extra VDJ"
            if has_vj1 and has_vdj1 and has_vj2 and has_vdj2:
                pairing = "two full chains"
            if mask_ambiguous:
                pairing = "ambiguous"
            if multichain:
                pairing = "multichain"
        chain_pairing.append(pairing)

    qc = pd.DataFrame(
        {
            "source": source,
            "receptor_type": receptor_type,
            "receptor_subtype": receptor_subtype,
            "chain_pairing": chain_pairing,
        }
    )
    return qc, source_categories


def main() -> None:
    data_path = Path("benchmark/datasets/cell_3k/3kdata.h5mu")
    reader = HDF5Reader(data_path)
    try:
        qc, source_categories = compute_chain_qc(reader)
    finally:
        reader.close()

    # Report chain QC summary
    print("Chain QC summary (chain pairing x source):")
    count_df = pd.crosstab(qc["chain_pairing"], qc["source"])
    print(count_df)

    # Order rows by total number of cells (descending), columns likewise,
    # matching scirpy.pl.group_abundance defaults.
    row_order = (
        count_df.sum(axis=1)
        .sort_values(ascending=False, kind="mergesort")
        .index.tolist()
    )
    # Deterministic tie-break for equal totals (multichain before two full chains)
    row_totals = count_df.sum(axis=1)
    row_order = sorted(
        count_df.index.tolist(),
        key=lambda r: (-int(row_totals[r]), r),
    )
    col_order = (
        count_df.sum(axis=0)
        .sort_values(ascending=False, kind="mergesort")
        .index.tolist()
    )
    plot_df = count_df.loc[row_order, col_order]

    # scanpy's default categorical palette assigned in source category order
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b"]
    color_map = {
        cat: palette[i % len(palette)]
        for i, cat in enumerate(source_categories)
    }
    colors = [color_map[col] for col in col_order]

    # Replicate scirpy.pl.group_abundance / base.bar default styling
    fig, ax = plt.subplots(figsize=(3.44, 2.58), dpi=120)
    plot_df.plot.bar(
        ax=ax,
        stacked=True,
        grid=False,
        color=colors,
        legend=True,
    )
    ax.set_title(
        "Number of cells in airr:chain_pairing by gex:source",
        fontdict={"fontsize": 10},
        loc="center",
    )
    ax.set_xlabel("airr:chain_pairing", fontsize=8)
    ax.set_ylabel("Number of cells", fontsize=8)
    ax.set_xticklabels(ax.get_xticklabels(), fontsize=8, rotation=30, ha="right")
    ax.get_xaxis().set_tick_params(length=0)
    ax.tick_params(axis="both", labelsize=8)
    ax.set_ylabel("Number of cells", fontsize=8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(
        title="",
        loc="upper left",
        bbox_to_anchor=(1.2, 1),
        title_fontsize=8,
        fontsize=8,
        frameon=False,
    )

    out_path = Path("pred_results/3k_pred.png")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved figure to {out_path}")


if __name__ == "__main__":
    main()
