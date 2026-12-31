#!/usr/bin/env python3
"""Parse ODL experiment results for the on-device-learning deployment project.

New project layout:
  results/<target>/<model>/<direction>/<target_dir>/
    compilation.log
    run.log
    build/models/test_bp_tvm/metadata/memory_plan_metadata.json
    build/models/test_bp_tvm/metadata/memory_plan_on_off_chip_summary.json

For target=pulp_open: results/pulp_open/<model>/<direction>/popen/
For target=GAP9/gap : results/gap9/<model>/<direction>/gap/
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None


class _NullSheet:
    def write(self, *args, **kwargs):
        pass


class _NullWorkbook:
    def add_worksheet(self, *args, **kwargs):
        return _NullSheet()

    def close(self):
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent

# Where the default results directory for a target lives under <repo>/results/.
TARGET_RESULTS_DIR = {
    "pulp_open": "pulp_open",
    "popen": "pulp_open",
    "GAP9": "gap9",
    "gap": "gap9",
}

# Leaf directory below <model>/<direction>/.
TARGET_SUBDIR = {
    "pulp_open": "popen",
    "popen": "popen",
    "GAP9": "gap",
    "gap": "gap",
}


def get_memory_map_data(mem_plan_metadata_path):
    with open(mem_plan_metadata_path, "r") as mod_file:
        mem_plan_metadata = json.load(mod_file)

    nodes = []
    for value in mem_plan_metadata.values():
        nodes += value["used_at"]
    nodes = sorted(set(nodes))
    mem_at_nodes = {node: 0 for node in nodes}
    mem_at_nodes_dyn = {node: 0 for node in nodes}
    mem_at_nodes_nodyn = {node: 0 for node in nodes}
    for mem_tensor_name, value in mem_plan_metadata.items():
        for offset in value["mem_offset_at"].keys():
            mem_at_nodes[int(offset)] += value["num_bytes"]
            if "DYNAMIC_BUFFER" in mem_tensor_name:
                mem_at_nodes_dyn[int(offset)] += value["num_bytes"]
            else:
                mem_at_nodes_nodyn[int(offset)] += value["num_bytes"]

    max_mem_at_nodes = 0
    max_mem_at_nodes_dyn = 0
    max_mem_at_nodes_nodyn = 0
    for key, value in mem_at_nodes.items():
        if value > max_mem_at_nodes:
            max_mem_at_nodes = value
            max_mem_at_nodes_dyn = mem_at_nodes_dyn[key]
            max_mem_at_nodes_nodyn = mem_at_nodes_nodyn[key]

    mem_plan_stats = {
        "L2_parameters": 0,
        "L2_activations": 0,
        "L2_data": 0,
        "L2_labels": 0,
        "L2_dynamic_buffers": 0,
        "L2_max_mem": max_mem_at_nodes,
        "L2_max_mem_dyn": max_mem_at_nodes_dyn,
        "L2_max_mem_nodyn": max_mem_at_nodes_nodyn,
        "L2_outputs": 0,
        "L3_parameters": 0,
        "L3_activations": 0,
        "L3_data": 0,
        "L3_labels": 0,
        "L3_dynamic_buffers": 0,
        "L3_outputs": 0,
    }

    for mem_tensor_name, value in mem_plan_metadata.items():
        n_bytes = value["num_bytes"]
        stored_in_external_memory = value["stored_in_external_memory"]
        if "DYNAMIC_BUFFER" in mem_tensor_name:
            if stored_in_external_memory:
                mem_plan_stats["L3_dynamic_buffers"] += n_bytes
            else:
                mem_plan_stats["L2_dynamic_buffers"] += n_bytes
        elif value["is_input"]:
            if stored_in_external_memory:
                mem_plan_stats["L3_data"] += n_bytes
            else:
                mem_plan_stats["L2_data"] += n_bytes
        elif "label" in mem_tensor_name:
            if stored_in_external_memory:
                mem_plan_stats["L3_labels"] += n_bytes
            else:
                mem_plan_stats["L2_labels"] += n_bytes
        elif "node_" in mem_tensor_name:
            if stored_in_external_memory:
                mem_plan_stats["L3_activations"] += n_bytes
            else:
                mem_plan_stats["L2_activations"] += n_bytes
        elif "out" in mem_tensor_name:
            if stored_in_external_memory:
                mem_plan_stats["L3_outputs"] += n_bytes
            else:
                mem_plan_stats["L2_outputs"] += n_bytes
        elif "p" in mem_tensor_name or value["is_constant"]:
            if stored_in_external_memory:
                mem_plan_stats["L3_parameters"] += n_bytes
            else:
                mem_plan_stats["L2_parameters"] += n_bytes
        else:
            print(f"WARNING: unknown memory-plan tensor type for {mem_tensor_name}")
    return mem_plan_stats


def _to_bytes(value, unit):
    unit = unit.upper()
    factors = {"B": 1, "KB": 1024, "KIB": 1024, "MB": 1024 * 1024, "MIB": 1024 * 1024, "GB": 1024 ** 3}
    return int(value) * factors.get(unit, 1)


def find_metadata_dir(model_dir):
    candidates = [
        model_dir / "build" / "models" / "test_bp_tvm" / "metadata",
        model_dir / "app" / "models" / "test_bp_tvm" / "metadata",
        model_dir / "models" / "test_bp_tvm" / "metadata",
    ]
    for candidate in candidates:
        if (candidate / "memory_plan_metadata.json").is_file():
            return candidate
    for found in model_dir.rglob("memory_plan_metadata.json"):
        return found.parent
    return None


def parse_compilation_log(compilation_log):
    compilation_metadata = {}
    with open(compilation_log, "r") as f:
        reading_memory = False
        for line in f:
            if reading_memory:
                parts = line.strip().split()
                if len(parts) != 6:
                    break
                mem_name = parts[0].rstrip(":")
                compilation_metadata[mem_name] = {
                    "used": _to_bytes(parts[1], parts[2]),
                    "total": _to_bytes(parts[3], parts[4]),
                    "used_percentage": float(parts[5].strip("%")),
                }
            if "Memory region" in line:
                reading_memory = True
    return compilation_metadata


def parse_run_log(run_log):
    run_metadata = {
        "nodes": [],
        "mem_transfers": {},
        "peak_dynamic_on_chip": 0,
        "input_loading_cycles": 0,
    }
    reading_nodes = False
    with open(run_log, "r") as f:
        for line in f:
            stripped = line.strip()
            m = re.search(r"Input files loading took\s+(\d+)\s+cycles", stripped)
            if m:
                run_metadata["input_loading_cycles"] = int(m.group(1))

            if "Node\tCycle" in line or "Node Cycle" in line:
                reading_nodes = True
                continue
            if reading_nodes:
                m_node = re.match(r"^\[(.+?)\]\s+(\d+)$", stripped)
                if m_node:
                    run_metadata["nodes"].append((m_node.group(1), int(m_node.group(2))))
                    continue
                if stripped:
                    reading_nodes = False

            # PULP Open transfer lines:
            # [tvmgen_... p29 LOAD] Bytes: 256 Cycles: 1050
            m_transfer = re.match(
                r"^\[(.+?)\]\s+Bytes:\s*(\d+)\s+Cycles:\s*(\d+)\s*$", stripped
            )
            if m_transfer:
                label = m_transfer.group(1).strip()
                tokens = label.split()
                if tokens and tokens[-1] in ("LOAD", "STORE"):
                    transfer_type = tokens[-1]
                    name_transfer = "_".join(tokens[:-1]) if len(tokens) > 1 else label
                else:
                    transfer_type = "UNKNOWN"
                    name_transfer = "_".join(tokens) if tokens else label
                key = name_transfer
                suffix = 2
                while key in run_metadata["mem_transfers"]:
                    key = f"{name_transfer}_{suffix}"
                    suffix += 1
                run_metadata["mem_transfers"][key] = {
                    "transfer_type": transfer_type,
                    "bytes": int(m_transfer.group(2)),
                    "cycles": int(m_transfer.group(3)),
                }
                continue

            m_peak = re.search(r"Peak dynamic memory allocated.*?:\s*(\d+)\s*bytes", stripped)
            if m_peak:
                run_metadata["peak_dynamic_on_chip"] = int(m_peak.group(1))

    run_metadata["node_cycles"] = sum(c for _, c in run_metadata["nodes"])
    run_metadata["mem_transfer_cycles"] = sum(
        t["cycles"] for t in run_metadata["mem_transfers"].values()
    )
    return run_metadata


def safe_sheet_name(*parts):
    name = "_".join(str(p) for p in parts)
    name = re.sub(r"[\[\]:*?/\\]", "_", name)
    return name[:31]


def get_results(name_exp, target, base_dir, directions, models, results_file, output_dir, cores=0):
    target_dir = TARGET_SUBDIR.get(target, target)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    csv_path = None
    if xlsxwriter is None:
        print("WARNING: xlsxwriter not installed; writing CSV and JSON only.")
        workbook = _NullWorkbook()
        csv_path = Path(results_file).with_suffix(".csv")
    else:
        workbook = xlsxwriter.Workbook(str(results_file))
    results_main_sheet = workbook.add_worksheet("results")
    main_rows = []
    main_sheet_headers = [
        "name_exp", "model", "direction", "target", "node_cycles",
        "mem_transfer_cycles", "peak_dynamic_on_chip", "binary_l2_size",
        "total_on_chip", "static_on_chip", "constants_on_chip", "io_on_chip",
        "dynamic_on_chip", "tvm_buffers_extra_dynamic", "total_off_chip",
        "dynamic_off_chip", "io_off_chip", "inp_off_chip_files",
        "constants_off_chip",
    ]
    nodes_headers = ["name_node", "cycles"]
    mem_transfer_headers = ["name_transfer", "transfer_type", "bytes", "cycles"]
    compilation_headers = ["memory_name", "used", "total", "used_percentage"]
    for idx, header in enumerate(main_sheet_headers):
        results_main_sheet.write(0, idx, header)
    row_number = 1

    for model in models:
        for direction in directions:
            model_dir = base_dir / model / direction / target_dir
            if not model_dir.exists():
                print(f"Directory {model_dir} does not exist. Skipping.")
                continue
            compilation_log = model_dir / "compilation.log"
            run_log = model_dir / "run.log"
            if cores > 0:
                cand = model_dir / f"compilation_core{cores}.log"
                if cand.is_file():
                    compilation_log = cand
                cand = model_dir / f"run_core{cores}.log"
                if cand.is_file():
                    run_log = cand
            if not compilation_log.is_file() or not run_log.is_file():
                print(f"Log files for {model_dir} are missing. Skipping.")
                continue

            compilation_metadata = parse_compilation_log(compilation_log)
            run_metadata = parse_run_log(run_log)

            metadata_dir = find_metadata_dir(model_dir)
            if metadata_dir is None:
                print(f"Memory plan metadata for {model_dir} not found. Skipping.")
                continue
            mem_plan_metadata_path = metadata_dir / "memory_plan_metadata.json"
            on_chip_off_chip_metadata_path = metadata_dir / "memory_plan_on_off_chip_summary.json"

            result_entry = {
                "name_exp": name_exp, "model": model, "direction": direction,
                "target": target, "compilation_metadata": compilation_metadata,
                "run_metadata": run_metadata,
            }
            json_suffix = f"_core{cores}" if cores > 0 else ""
            json_file = output_dir / f"{name_exp}_results_{model}_{direction}_{target}{json_suffix}.json"
            with open(json_file, "w") as out_f:
                json.dump(result_entry, out_f, indent=4)

            on_chip_off_chip_metadata = {}
            if on_chip_off_chip_metadata_path.is_file():
                with open(on_chip_off_chip_metadata_path, "r") as mod_file:
                    on_chip_off_chip_metadata = json.load(mod_file)
            else:
                print(f"WARNING: {on_chip_off_chip_metadata_path} missing")
            summary_defaults = {
                "total_on_chip": 0, "static_on_chip": 0, "constants_on_chip": 0,
                "io_on_chip": 0, "dynamic_on_chip": 0, "tvm_buffers_extra_dynamic": 0,
                "total_off_chip": 0, "dynamic_off_chip": 0, "io_off_chip": 0,
                "inp_off_chip_files": 0, "constants_off_chip": 0,
            }
            l2_entry = compilation_metadata.get("L2_shared") or compilation_metadata.get("L2") or {}
            flat_entry = {
                "name_exp": name_exp, "model": model, "direction": direction,
                "target": target,
                "node_cycles": run_metadata.get("node_cycles", 0),
                "mem_transfer_cycles": run_metadata.get("mem_transfer_cycles", 0),
                "peak_dynamic_on_chip": run_metadata.get("peak_dynamic_on_chip", 0),
                "binary_l2_size": l2_entry.get("used", 0),
            }
            mem_plan_stats = get_memory_map_data(mem_plan_metadata_path)
            flat_entry = {
                **flat_entry, **summary_defaults,
                **on_chip_off_chip_metadata, **mem_plan_stats,
            }
            for key, value in flat_entry.items():
                if key in main_sheet_headers:
                    print(f"{key}\t {value}")
            row_val = [flat_entry.get(header, 0) for header in main_sheet_headers]
            for idx, row_it in enumerate(row_val):
                results_main_sheet.write(row_number, idx, row_it)
            main_rows.append(row_val)
            row_number += 1

            comp_name = safe_sheet_name(model, direction, target_dir, "compilation")
            comp_sheet = workbook.add_worksheet(comp_name)
            for idx, header in enumerate(compilation_headers):
                comp_sheet.write(0, idx, header)
            for idx, (memory_name, memory_data) in enumerate(compilation_metadata.items()):
                comp_sheet.write(idx + 1, 0, memory_name)
                comp_sheet.write(idx + 1, 1, memory_data["used"])
                comp_sheet.write(idx + 1, 2, memory_data["total"])
                comp_sheet.write(idx + 1, 3, memory_data["used_percentage"])

            nodes_name = safe_sheet_name(model, direction, target_dir, "nodes")
            nodes_sheet = workbook.add_worksheet(nodes_name)
            for idx, header in enumerate(nodes_headers):
                nodes_sheet.write(0, idx, header)
            for idx, (node_name, node_cycles) in enumerate(run_metadata["nodes"]):
                nodes_sheet.write(idx + 1, 0, node_name)
                nodes_sheet.write(idx + 1, 1, node_cycles)

            mem_name = safe_sheet_name(model, direction, target_dir, "mem_transfers")
            mem_sheet = workbook.add_worksheet(mem_name)
            for idx, header in enumerate(mem_transfer_headers):
                mem_sheet.write(0, idx, header)
            for idx, (transfer_name, transfer_data) in enumerate(run_metadata["mem_transfers"].items()):
                mem_sheet.write(idx + 1, 0, transfer_name)
                mem_sheet.write(idx + 1, 1, transfer_data["transfer_type"])
                mem_sheet.write(idx + 1, 2, transfer_data["bytes"])
                mem_sheet.write(idx + 1, 3, transfer_data["cycles"])

    workbook.close()
    if csv_path is not None:
        with open(csv_path, "w", newline="") as csv_f:
            writer = csv.writer(csv_f)
            writer.writerow(main_sheet_headers)
            writer.writerows(main_rows)
        print(f"Results saved to {csv_path}")
        print(f"JSON results saved in {output_dir}")
    else:
        print(f"Results saved to {results_file}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Parse ODL experiment results")
    parser.add_argument("--target", default="pulp_open",
                        help="Target: pulp_open (default), popen, GAP9 or gap")
    parser.add_argument("--base-dir", type=Path, default=None,
                        help="Experiment results directory containing <model>/<direction>/<popen|gap>/")
    parser.add_argument("--name_exp", default=None,
                        help="Experiment name (default: target). If --base-dir is omitted, looks under <repo>/results/<name_exp>")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="Directory for xlsx/json outputs (default: base dir)")
    parser.add_argument("--directions", nargs="+", default=["fw", "bw"])
    parser.add_argument("--models", nargs="+", default=["kws", "imcls", "vww"])
    parser.add_argument("--cores", type=int, default=0,
                        help="Optional core suffix for __core<N>.log files")
    args = parser.parse_args(argv)

    if not args.directions or any(d not in ["fw", "bw"] for d in args.directions):
        raise ValueError("Directions must be 'fw', 'bw' or both.")
    if len(args.directions) != len(set(args.directions)):
        raise ValueError("Directions must be unique.")
    if not args.models or len(args.models) != len(set(args.models)):
        raise ValueError("At least one unique model must be specified.")

    experiment_name = args.name_exp or args.target
    if args.base_dir is not None:
        base_dir = args.base_dir
    elif args.name_exp is not None:
        candidates = [
            Path(args.name_exp),
            REPO_ROOT / "results" / args.name_exp,
            REPO_ROOT / args.name_exp,
            Path(__file__).resolve().parent / args.name_exp,
        ]
        base_dir = next((c for c in candidates if c.is_dir()), candidates[1])
    else:
        base_dir = REPO_ROOT / "results" / TARGET_RESULTS_DIR.get(args.target, args.target)

    if not base_dir.exists():
        raise FileNotFoundError(f"Base directory {base_dir} does not exist.")
    if not base_dir.is_dir():
        raise NotADirectoryError(f"{base_dir} is not a directory.")

    output_dir = args.output_dir or base_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    if args.cores > 0 and "cluster" in experiment_name:
        results_file = output_dir / f"{experiment_name}_cores{args.cores}_results.xlsx"
    else:
        results_file = output_dir / f"{experiment_name}_results.xlsx"

    get_results(
        name_exp=experiment_name,
        target=args.target,
        base_dir=base_dir,
        directions=args.directions,
        models=args.models,
        results_file=results_file,
        output_dir=output_dir,
        cores=args.cores,
    )


if __name__ == "__main__":
    sys.exit(main())



