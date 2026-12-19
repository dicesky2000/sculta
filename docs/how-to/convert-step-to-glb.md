# Convert a large STEP assembly to GLB

Sculta imports meshes (`.glb`, `.obj`, `.stl`) and exports analytic B-Rep
`.step`, but it does not read STEP. To bring an existing STEP model (for
example a 200 MB supplier assembly) into the glTF ecosystem, use the bundled
Open CASCADE Technology (OCCT) helper [`scripts/convert_step_to_glb.py`](../../scripts/convert_step_to_glb.py).

It reads the STEP assembly with `STEPCAFControl_Reader` (keeping the assembly
tree, instance names, colors and materials), tessellates every part, and writes
a single binary glTF 2.0 `.glb` with `RWGltf_CafWriter`. Everything runs locally;
nothing is uploaded.

## Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install cadquery-ocp
```

## Convert

```bash
python scripts/convert_step_to_glb.py assembly.stp assembly.glb
```

Typical run on a 199 MB AP214 assembly (482 x 209 x 549 mm, ~1.9M triangles)
takes about 90 seconds on a 32-core machine and produces a ~60 MB GLB:

```text
[    0.0s] reading STEP: assembly.stp
[   10.3s] ReadFile -> IFSelect_ReturnStatus.IFSelect_RetDone
[   65.5s] Transfer ok
[   65.5s] top-level labels: 3
[   65.5s] unique part labels: 2
bbox: (-241.10, -0.23, -274.31) .. (241.10, 209.23, 274.31)  size=482.19 x 209.46 x 548.62 (model units)
[   66.5s] meshing 2 parts (linear=0.25, angular=0.5 rad) ...
[   85.2s] meshed 2/2 parts (warnings=0)
[   85.2s] writing GLB: assembly.glb
[   88.6s] write ok=True
```

## Options

| Flag | Meaning |
| --- | --- |
| `--linear <value>` | Maximum chordal deviation. Model units unless `--relative` is set. Default `0.25` (0.25 mm for a millimetre STEP). Smaller = finer and larger. |
| `--angular <rad>` | Maximum angular deviation in radians. Default `0.5`. |
| `--relative` | Treat `--linear` as a fraction of edge length instead of model units. |
| `--merge-faces` / `--no-merge-faces` | Merge faces that share a material into one glTF primitive (default on) or keep every B-Rep face separate. |
| `--stats-only` | Read the STEP and print assembly and bounding-box statistics without meshing or writing. |

## Viewing the result

The GLB opens in any glTF 2.0 viewer: Blender, Windows 3D Viewer, three.js,
or an online viewer such as <https://gltf-viewer.donmccurdy.com/>.

## Notes

- GLB stores triangles only. Exact B-Rep faces, PMI and parametric history are
  not preserved; keep the original STEP when you need CAD-grade geometry.
- Large assemblies can take a few GB of RAM. If the GLB is too big for your
  target (web, chat, game engine), raise `--linear` (e.g. `0.5` or `1.0`) and
  reconvert, or decimate the mesh in your DCC tool afterwards.
- Coordinates in the GLB are metres, as required by glTF.
