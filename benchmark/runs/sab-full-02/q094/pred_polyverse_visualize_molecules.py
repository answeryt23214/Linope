"""Visualize a molecule stored as an RDKit Mol object with a NetworkX graph.

Loads `molecule_ZINC001754572633.pkl` (rdkit.Chem.rdchem.Mol), converts it to a
NetworkX graph, and draws it with a spring layout (seed=10).

Color scheme:
    Carbon  (C) -> orange
    Oxygen  (O) -> magenta
    Nitrogen(N) -> cyan
"""

import os
import pickle

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx
from rdkit import Chem

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INPUT_PATH = os.path.join(
    BASE_DIR,
    "benchmark",
    "datasets",
    "polyverse_viz",
    "molecule_ZINC001754572633.pkl",
)
OUTPUT_PATH = os.path.join(
    BASE_DIR, "pred_results", "polyverse_visualize_molecules_pred.png"
)

# Atom type -> color
COLOR_MAP = {
    "C": "orange",
    "O": "magenta",
    "N": "cyan",
}
DEFAULT_COLOR = "lightgray"


def load_molecule(path):
    """Load the pickled RDKit Mol object."""
    with open(path, "rb") as fh:
        mol = pickle.load(fh)
    if isinstance(mol, (bytes, bytearray)):
        mol = pickle.loads(mol)
    if not isinstance(mol, Chem.Mol):
        raise TypeError(f"Expected rdkit.Chem.rdchem.Mol, got {type(mol)}")
    return mol


def mol_to_graph(mol):
    """Convert an RDKit Mol into a NetworkX graph.

    Nodes are the atom indices; node attributes carry the element symbol and
    atom index. Edges mirror the bonds of the molecule.
    """
    graph = nx.Graph()

    for atom in mol.GetAtoms():
        idx = atom.GetIdx()
        symbol = atom.GetSymbol()
        graph.add_node(
            idx,
            symbol=symbol,
            label=symbol,
            color=COLOR_MAP.get(symbol, DEFAULT_COLOR),
        )

    for bond in mol.GetBonds():
        begin = bond.GetBeginAtomIdx()
        end = bond.GetEndAtomIdx()
        graph.add_edge(begin, end, bond_type=str(bond.GetBondType()))

    return graph


def main():
    mol = load_molecule(INPUT_PATH)
    graph = mol_to_graph(mol)

    # Spring layout with a fixed random seed for reproducibility
    pos = nx.spring_layout(graph, seed=10)

    # Keep node ordering stable so that colors/labels align with the layout
    node_list = list(graph.nodes())
    node_colors = [graph.nodes[n]["color"] for n in node_list]
    node_labels = {n: graph.nodes[n]["label"] for n in node_list}

    fig, ax = plt.subplots(figsize=(10, 8))

    nx.draw_networkx_edges(graph, pos, ax=ax, edge_color="dimgray", width=1.5)
    nx.draw_networkx_nodes(
        graph,
        pos,
        nodelist=node_list,
        node_color=node_colors,
        node_size=800,
        ax=ax,
    )
    nx.draw_networkx_labels(
        graph,
        pos,
        labels=node_labels,
        font_size=9,
        font_color="black",
        ax=ax,
    )

    # Legend for the atom color scheme
    from matplotlib.lines import Line2D

    legend_handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            color="none",
            markerfacecolor=color,
            markersize=12,
            label=f"{elem}: {color}",
        )
        for elem, color in COLOR_MAP.items()
    ]
    ax.legend(handles=legend_handles, loc="best", frameon=True)

    ax.set_title("Molecule ZINC001754572633 (spring layout, seed=10)")
    ax.set_axis_off()
    fig.tight_layout()

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=300, bbox_inches="tight")
    plt.close(fig)

    print(f"Saved molecule graph visualization to: {OUTPUT_PATH}")
    print(
        "Nodes: {}  Edges: {}".format(
            graph.number_of_nodes(), graph.number_of_edges()
        )
    )
    print("SMILES:", Chem.MolToSmiles(mol))


if __name__ == "__main__":
    main()
