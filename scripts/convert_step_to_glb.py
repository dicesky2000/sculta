#!/usr/bin/env python3
"""Convert a STEP (ISO 10303-21) CAD assembly to binary glTF (.glb).

Sculta itself is a headless polyhedral modeler that imports only meshes
(``.glb`` / ``.obj`` / ``.stl``) and exports analytic B-Rep ``.step``; it does
not read STEP. This helper fills that gap by using the Open CASCADE Technology
(OCCT) kernel through its Python bindings (``cadquery-ocp``):

1. Read the STEP file into an XCAF document with ``STEPCAFControl_Reader``
   (assembly tree, instance names, colors and materials are kept).
2. Tessellate every unique part with ``BRepMesh_IncrementalMesh``.
3. Write a single binary glTF 2.0 ``.glb`` with ``RWGltf_CafWriter``
   (assembly structure, names and PBR metallic-roughness materials preserved;
   coordinates are converted to metres as required by glTF).

Everything runs locally; the STEP file is never uploaded anywhere.

Requirements
------------
Python 3.9+ and::

    pip install cadquery-ocp

Usage
-----
::

    python convert_step_to_glb.py input.step output.glb
    python convert_step_to_glb.py assembly.stp out.glb --linear 0.5 --angular 0.5
    python convert_step_to_glb.py assembly.stp out.glb --stats-only

``--linear`` is the maximum chordal deviation of the tessellation, expressed in
the model's length unit unless ``--relative`` is given (``0.25`` = 0.25 mm for a
millimetre STEP file). Smaller values give a finer mesh and a larger GLB.
``--angular`` is the maximum angular deviation in radians.

Notes
-----
* A few hundred MB STEP assemblies with millions of faces can take a minute or
  two and several GB of RAM; a 32-core machine is used in parallel by OCCT.
* ``--stats-only`` reads the file and prints assembly/bounding-box statistics
  without meshing or writing anything, which is useful to pick a deflection.
* GLB stores triangles only; exact B-Rep faces are lost. Keep the original STEP
  if you need CAD-grade geometry.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IFSelect import IFSelect_ReturnStatus
from OCP.Message import Message_ProgressRange
from OCP.RWGltf import RWGltf_CafWriter
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool
from OCP.collections import (
    IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString,
    Sequence_TDF_Label,
)


def _label_key(lab: TDF_Label) -> tuple[int, ...]:
    """Stable path key for a TDF label (tag chain from the document root)."""
    tags = []
    cur = lab
    while not cur.IsNull() and not cur.IsRoot():
        tags.append(cur.Tag())
        cur = cur.Father()
    return tuple(reversed(tags))


def _collect_parts(lab: TDF_Label, visited: set, parts: list) -> None:
    """Collect unique leaf part labels, walking XCAF assembly components."""
    key = _label_key(lab)
    if key in visited:
        return
    visited.add(key)

    if XCAFDoc_ShapeTool.IsAssembly_s(lab):
        comps = Sequence_TDF_Label()
        if XCAFDoc_ShapeTool.GetComponents_s(lab, comps, False):
            for i in range(1, comps.Length() + 1):
                comp = comps.Value(i)
                ref = TDF_Label()
                if XCAFDoc_ShapeTool.GetReferredShape_s(comp, ref) and not ref.IsNull():
                    _collect_parts(ref, visited, parts)
                else:
                    parts.append(comp)
            return
    parts.append(lab)


def _fmt_seconds(t0: float) -> str:
    return f"[{time.time() - t0:7.1f}s]"


def convert(
    src: str,
    dst: str,
    linear: float = 0.25,
    angular: float = 0.5,
    relative: bool = False,
    merge_faces: bool = True,
    stats_only: bool = False,
) -> bool:
    """Convert *src* STEP to *dst* GLB. Returns True on success."""
    t0 = time.time()
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.InitDocument(doc)

    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    reader.SetPropsMode(False)
    reader.SetMatMode(True)
    reader.SetGDTMode(False)
    reader.SetViewMode(False)

    print(f"{_fmt_seconds(t0)} reading STEP: {src}", flush=True)
    status = reader.ReadFile(src)
    print(f"{_fmt_seconds(t0)} ReadFile -> {status}", flush=True)
    if status != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise RuntimeError(f"STEP read failed: {status}")

    print(f"{_fmt_seconds(t0)} transferring to XCAF (assembly tree) ...", flush=True)
    if not reader.Transfer(doc):
        raise RuntimeError("STEP transfer failed")
    print(f"{_fmt_seconds(t0)} Transfer ok", flush=True)

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = Sequence_TDF_Label()
    shape_tool.GetShapes(roots)
    print(f"{_fmt_seconds(t0)} top-level labels: {roots.Length()}", flush=True)

    visited: set = set()
    parts: list = []
    for i in range(1, roots.Length() + 1):
        _collect_parts(roots.Value(i), visited, parts)
    print(f"{_fmt_seconds(t0)} unique part labels: {len(parts)}", flush=True)

    bbox = Bnd_Box()
    for i in range(1, roots.Length() + 1):
        shp = shape_tool.GetShape_s(roots.Value(i))
        if not shp.IsNull():
            try:
                BRepBndLib.Add_s(shp, bbox, False)
            except Exception as exc:  # pragma: no cover - defensive
                print(f"  bbox warning: {exc}", flush=True)
    if bbox.IsVoid():
        print("bbox: void", flush=True)
    else:
        pmin = bbox.CornerMin()
        pmax = bbox.CornerMax()
        print(
            "bbox: "
            f"({pmin.X():.2f}, {pmin.Y():.2f}, {pmin.Z():.2f}) .. "
            f"({pmax.X():.2f}, {pmax.Y():.2f}, {pmax.Z():.2f})  "
            f"size={pmax.X() - pmin.X():.2f} x {pmax.Y() - pmin.Y():.2f} x "
            f"{pmax.Z() - pmin.Z():.2f} (model units)",
            flush=True,
        )

    if stats_only:
        return True

    print(
        f"{_fmt_seconds(t0)} meshing {len(parts)} parts "
        f"(linear={linear}{' relative' if relative else ''}, "
        f"angular={angular} rad) ...",
        flush=True,
    )
    failed = 0
    report_every = max(1, len(parts) // 20)
    for idx, lab in enumerate(parts, start=1):
        try:
            shape = XCAFDoc_ShapeTool.GetShape_s(lab)
            if shape.IsNull():
                continue
            BRepMesh_IncrementalMesh(
                shape, linear, relative, angular, True
            ).Perform()
        except Exception as exc:  # pragma: no cover - defensive
            failed += 1
            if failed <= 10:
                print(f"  mesh warning part #{idx}: {exc}", flush=True)
        if idx % report_every == 0 or idx == len(parts):
            print(
                f"{_fmt_seconds(t0)} meshed {idx}/{len(parts)} parts "
                f"(warnings={failed})",
                flush=True,
            )

    out_dir = os.path.dirname(os.path.abspath(dst))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    writer = RWGltf_CafWriter(TCollection_AsciiString(dst), True)
    writer.SetParallel(True)
    writer.SetMergeFaces(merge_faces)
    writer.SetForcedUVExport(False)
    writer.SetToEmbedTexturesInGlb(True)
    info = IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString()
    print(f"{_fmt_seconds(t0)} writing GLB: {dst}", flush=True)
    ok = writer.Perform(doc, info, Message_ProgressRange())
    print(f"{_fmt_seconds(t0)} write ok={ok}", flush=True)
    if not ok:
        raise RuntimeError("GLB write failed")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Convert a STEP (ISO 10303-21) assembly to a binary glTF (.glb) "
            "with Open CASCADE Technology. Local-only; nothing is uploaded."
        )
    )
    ap.add_argument("src", help="input .step/.stp/.stpz file")
    ap.add_argument("dst", help="output .glb file")
    ap.add_argument(
        "--linear",
        type=float,
        default=0.25,
        help="maximum chordal deviation (model units unless --relative; default: 0.25)",
    )
    ap.add_argument(
        "--angular",
        type=float,
        default=0.5,
        help="maximum angular deviation in radians (default: 0.5)",
    )
    ap.add_argument(
        "--relative",
        action="store_true",
        help="treat --linear as a fraction of each edge length instead of model units",
    )
    ap.add_argument(
        "--merge-faces",
        dest="merge_faces",
        action="store_true",
        default=True,
        help="merge faces sharing a material into one primitive (default: on)",
    )
    ap.add_argument(
        "--no-merge-faces",
        dest="merge_faces",
        action="store_false",
        help="keep every B-Rep face as its own glTF primitive",
    )
    ap.add_argument(
        "--stats-only",
        action="store_true",
        help="read the STEP and print assembly/bounding-box stats, then exit",
    )
    args = ap.parse_args(argv)

    if not os.path.isfile(args.src):
        print(f"error: input file not found: {args.src}", file=sys.stderr)
        return 1
    try:
        convert(
            args.src,
            args.dst,
            linear=args.linear,
            angular=args.angular,
            relative=args.relative,
            merge_faces=args.merge_faces,
            stats_only=args.stats_only,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
