"""Validador granular de cobertura sobre Cobertura XML (global y por módulo crítico).

Uso:
    python scripts/check_coverage.py backend/coverage.xml --global-min 75 \\
        --module modules/auth=80 --module modules/sandbox=75 --module modules/reports=80
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def _parse_module_specs(specs: list[str]) -> list[tuple[str, float]]:
    parsed: list[tuple[str, float]] = []
    for raw in specs:
        if "=" not in raw:
            raise ValueError(f"Formato inválido para --module '{raw}'. Usa <prefijo>=<porcentaje>.")
        prefix, threshold_str = raw.split("=", 1)
        parsed.append((prefix.strip().replace("\\", "/"), float(threshold_str)))
    return parsed


def _compute_coverage_stats(xml_path: Path) -> tuple[float, float, dict[str, tuple[int, int]]]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    global_line_rate = float(root.attrib.get("line-rate", "0.0")) * 100.0
    global_branch_rate = float(root.attrib.get("branch-rate", "0.0")) * 100.0

    per_file: dict[str, tuple[int, int]] = {}
    for cls in root.findall(".//class"):
        filename = cls.attrib.get("filename", "").replace("\\", "/")
        lines = cls.findall("./lines/line")
        total = len(lines)
        covered = sum(1 for ln in lines if int(ln.attrib.get("hits", "0")) > 0)
        prev_cov, prev_tot = per_file.get(filename, (0, 0))
        per_file[filename] = (prev_cov + covered, prev_tot + total)
    return global_line_rate, global_branch_rate, per_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifica umbrales globales y por módulo crítico.")
    parser.add_argument("coverage_xml", type=Path, help="Ruta al archivo coverage.xml (Cobertura).")
    parser.add_argument(
        "--global-min",
        type=float,
        default=75.0,
        help="Umbral mínimo global de cobertura de líneas (%).",
    )
    parser.add_argument(
        "--module",
        action="append",
        default=[],
        help="Umbral por prefijo/archivo crítico con formato <ruta>=<min_pct>.",
    )
    args = parser.parse_args(argv)

    if not args.coverage_xml.is_file():
        print(f"ERROR: archivo de cobertura no encontrado: {args.coverage_xml}", file=sys.stderr)
        return 2

    try:
        module_specs = _parse_module_specs(args.module)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    global_line, global_branch, per_file = _compute_coverage_stats(args.coverage_xml)
    failed = False

    print(
        f"Cobertura global ({args.coverage_xml}): líneas={global_line:.2f}% "
        f"(mínimo={args.global_min:.2f}%), ramas={global_branch:.2f}%"
    )
    if global_line < args.global_min:
        print(f"  [FALLO] Global {global_line:.2f}% < {args.global_min:.2f}%", file=sys.stderr)
        failed = True

    for prefix, min_pct in module_specs:
        matched = [
            stats
            for fname, stats in per_file.items()
            if fname == prefix
            or fname.startswith(f"{prefix}/")
            or f"/{prefix}/" in f"/{fname}"
            or fname.endswith(f"/{prefix}")
        ]
        tot_cov = sum(c for c, _ in matched)
        tot_lines = sum(t for _, t in matched)
        if tot_lines == 0:
            print(
                f"  [FALLO] Módulo crítico '{prefix}' no encontrado en {args.coverage_xml}.",
                file=sys.stderr,
            )
            failed = True
            continue
        pct = (tot_cov / tot_lines) * 100.0
        status = "OK" if pct >= min_pct else "FALLO"
        print(f"  [{status}] {prefix}: {pct:.2f}% ({tot_cov}/{tot_lines} líneas, mínimo={min_pct:.2f}%)")
        if pct < min_pct:
            failed = True

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
