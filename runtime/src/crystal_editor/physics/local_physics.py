"""One CPU worker for new searches. No reference set, ground truth or novelty model."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import importlib.util
import tempfile
from pathlib import Path

import numpy as np
import torch
from ase import units
from ase.filters import FrechetCellFilter
from ase.optimize import FIRE
from chgnet.model import CHGNet
from chgnet.model.dynamics import CHGNetCalculator
from pymatgen.core import Structure
from pymatgen.io.ase import AseAtomsAdaptor
from pymatgen.io.cif import CifWriter

from crystal_editor.physics.crystal_geometry import (
    analyzer,
    condensed,
    odd,
    ti_filling_consistent,
)
from setup_resources import PHASE, RES


# ===========================================================
#                  Model Loading & Relaxation
# ===========================================================
def module(path):
    """Load a verified runtime module by path."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def relax(model, cell, *, pre):
    """Relax a cell and report the optimization steps and residual force."""
    atoms = AseAtomsAdaptor.get_atoms(cell.copy())
    atoms.calc = CHGNetCalculator(
        model=model, use_device="cpu", on_isolated_atoms="error" if pre else "warn"
    )
    filtered = FrechetCellFilter(atoms)
    opt = FIRE(filtered, logfile=None)
    if pre:
        for _ in opt.irun(fmax=0.0, steps=50):
            stress = np.linalg.eigvalsh(atoms.get_stress(voigt=False) / units.GPa)
            if (
                np.linalg.norm(atoms.get_forces(), axis=1).max() < 0.05
                and max(abs(stress)) < 0.5
            ):
                break
    else:
        opt.run(fmax=0.1, steps=500)
    fmax = float(np.linalg.norm(filtered.get_forces(), axis=1).max())
    final = Structure(
        atoms.cell.array,
        atoms.get_chemical_symbols(),
        atoms.get_scaled_positions(wrap=pre),
    )
    return final, dict(optimizer_steps=opt.nsteps, filtered_fmax=fmax)


# ===========================================================
#              Single-Worker Physical Evaluation
# ===========================================================
class CPU:
    """Evaluate static or relaxed cells with one CPU worker."""

    name = "local_cpu"

    def __init__(self, *, static_only=False):
        """Load CHGNet and XBERT, optionally omitting the phase calculator."""
        torch.set_num_threads(1)
        self.xb = next((RES / "kaggle_v5").glob("xbert_*/xbert_topology_screening"))
        self.predict = module(self.xb / "xbert_topology_screen.py").predict_cifs
        self.model = CHGNet.load(model_name="0.3.0", use_device="cpu")
        if not static_only:
            # 仅导入相图计算器，搜索期间不能加载评估器的参考表。
            calculator = module((RES / PHASE).parents[1] / "utils/e_hull_calculator.py")
            self.hull = calculator.EHullCalculator(str(RES / PHASE))

    def views(self, cell):
        """Predict topology in saved, primitive and conventional settings."""
        result = {}
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("saved", "primitive", "conventional"):
                view = (
                    analyzer(cell).get_conventional_standard_structure()
                    if name == "conventional"
                    else cell
                )
                path = Path(tmp) / f"{name}.cif"
                CifWriter(view, significant_figures=10).write_file(path)
                row = self.predict(
                    [path],
                    model_path=self.xb / "models/xbert_topology_classifier.pth",
                    asset_dir=self.xb / "assets",
                    device_name="cpu",
                    batch_size=16,
                    symprec=0.1,
                    conventional_cell=name != "primitive",
                    high_confidence_threshold=0.8,
                )[0]
                if row["status"] != "ok":
                    raise ValueError("XBERT view failed")
                result[name] = dict(
                    label=row["predicted_class"], p=row["probabilities"]
                )
        return result

    def measure(self, cell):
        """Measure energy, force, moments and topology for one geometry."""
        y = self.model.predict_structure(cell)
        energy = float(y["e"])
        forces = float(np.linalg.norm(y["f"], axis=1).max())
        if not np.isfinite([energy, forces, *y["m"]]).all():
            raise ValueError("Nonfinite prediction")
        first, _, _, distances = cell.get_neighbor_list(6.0)
        mins = np.full(len(cell), np.inf)
        np.minimum.at(mins, first, distances)
        degree = np.bincount(
            first[distances <= mins[first] * 1.15], minlength=len(cell)
        )
        return dict(
            nn=[round(float(v), 4) if np.isfinite(v) else None for v in mins],
            cn=degree.tolist(),
            vpa=cell.volume / len(cell),
            energy=energy,
            fmax=forces,
            mu=np.asarray(y["m"]).tolist(),
            sg=int(analyzer(cell).get_space_group_number()),
            filling=bool(ti_filling_consistent(cell)),
            **self.views(cell),
        )

    def evaluate(self, item, formal):
        """Evaluate a candidate and retain an explicit record of failures.

        Args:
            item: Candidate identifier and packed geometry.
            formal: Request the full relaxation path when true.

        Returns:
            Measured properties and quality flags for the candidate.

        Raises:
            ArithmeticError: The reported phase decomposition is inconsistent.
        """
        cell = Structure(*item["xyz"])
        if formal:
            try:
                supplied, pre = relax(self.model, cell, pre=True)
                if not condensed(supplied):
                    supplied = cell
                    pre["outcome"] = "disconnected_raw"
            except (RuntimeError, ValueError, ArithmeticError) as exc:
                supplied, pre = cell, {"outcome": type(exc).__name__}
            cell, opt = relax(self.model, supplied, pre=False)
        result = self.measure(cell)
        energy = result["energy"]
        entry = self.hull.build_up_entry(
            [dict(structure=cell, energy=energy * len(cell))]
        )[0]
        # 固定 MP 凸包作为零点，低于凸包的候选保留负能差，不能截断到零。
        phases, ed = self.hull.ppd_mp.get_decomp_and_e_above_hull(
            entry, allow_negative=True
        )
        mixture = [
            dict(
                phase=p.composition.reduced_formula,
                weight=float(v),
                epa=float(p.energy_per_atom),
            )
            for p, v in phases.items()
            if v > 1e-12
        ]
        if (
            not np.isfinite(ed)
            or abs(sum(p["weight"] * p["epa"] for p in mixture) + ed - energy) > 1e-5
        ):
            raise ArithmeticError("Inconsistent decomposition")
        result["ed"] = float(ed)
        if formal:
            static = float(
                self.model.predict_structure(Structure.from_dict(cell.as_dict()))["e"]
            )
            quality = dict(
                original_valid=True,
                original_generalized_force=opt["filtered_fmax"] < 0.1,
                cartesian_force=result["fmax"] < 0.1,
                same_final_energy_binding=abs(static - energy) <= 1e-5,
            )
            result.update(
                final=cell.as_dict(),
                input=supplied.as_dict(),
                pre=pre,
                optimizer=opt,
                quality=quality,
                static_energy=static,
                valid=True,
                odd=odd(cell),
                condensed=bool(condensed(cell)),
                mixture=mixture,
            )
        return result

    def call(self, kind, items):
        """Process one ordered packet using the requested evaluation mode."""
        if kind not in ("parents", "v3_formal"):
            raise ValueError("Unknown measurement")
        formal = kind == "v3_formal"
        rows = []
        for item in items:
            try:
                value = self.evaluate(item, formal)
            except (RuntimeError, ValueError, ArithmeticError) as exc:
                value = dict(failure=type(exc).__name__)
                if formal:
                    value["valid"] = False
            rows.append(dict(value, id=item["id"]))
        return rows
