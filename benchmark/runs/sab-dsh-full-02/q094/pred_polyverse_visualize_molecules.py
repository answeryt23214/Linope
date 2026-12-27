"""Visualize a pickled RDKit molecule as a networkx graph."""

import pickle
from pathlib import Path

import matplotlib.pyplot as plt
import networkx as nx
from rdkit import Chem


def main():
    base_dir = Path(__file__).resolve().parent
    input_path = (
        base_dir
        / "benchmark"
        / "datasets"
        / "polyverse_viz"
        / "molecule_ZINC001754572633.pkl"
    )
    output_path = (
        base_dir / "pred_results" / "polyverse_visualize_molecules_pred.png"
    )

    with open(input_path, "rb") as f:
        mol = pickle.load(f)

    if not isinstance(mol, Chem.Mol):
        raise TypeError(f"Expected an RDKit Mol object, got {type(mol)}")

    graph = nx.Graph()
    for atom in mol.GetAtoms():
        graph.add_node(atom.GetIdx(), label=atom.GetSymbol())

    for bond in mol.GetBonds():
        graph.add_edge(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx())

    pos = nx.spring_layout(graph, seed=10)

    atom_colors = {
        "C": "orange",
        "O": "magenta",
        "N": "cyan",
    }
    node_colors = [
        atom_colors.get(graph.nodes[node]["label"], "gray")
        for node in graph.nodes()
    ]
    labels = {
        node: graph.nodes[node]["label"] for node in graph.nodes()
    }

    plt.figure(figsize=(8, 8))
    nx.draw_networkx(
        graph,
        pos=pos,
        node_color=node_colors,
        node_size=800,
        labels=labels,
        with_labels=True,
        font_color="black",
        edge_color="black",
    )
    plt.axis("off")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close()


if __name__ == "__main__":
    main()
