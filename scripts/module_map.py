"""
Module map of a hardened layout: one panel per module of the core, its cells
in colour on the grey of all the others (docs/module_map.png).

The layout is flat (the hierarchy is not kept in synthesis), so a cell's
module is read from names: a cell whose output net is named after a module
(u_core.u_lane.state...) belongs to it, and a cell with a generated net name
(_1234_, a buffer) takes the module most of its neighbours on the same nets
belong to, repeated until nothing changes. Clock nets and nets with more than
64 pins do not count as neighbours. The core's own glue is too small to show:
its cells go to the module they connect to. What is left is the clock tree
and the tie cells (the row on the SRAMs' inputs among them).

Two steps, because odb lives in OpenROAD's Python and matplotlib does not:

  # 1. cells and their modules, from the final odb (LibreLane docker image)
  docker run --rm -v $PWD:$PWD -w $PWD ghcr.io/librelane/librelane:3.1.0.dev8 \\
      openroad -python -exit scripts/module_map.py dump runs/wokwi/final/odb/tt_um_supreetgulavani_reflex.odb cells.csv
  # 2. the picture (a Python with matplotlib)
  python scripts/module_map.py plot cells.csv docs/module_map.png
"""
import collections
import csv
import re
import sys

# module groups, in panel order; seq and mem are small and live with rules
GROUPS = [
    ("host", "host port", ("u_core.u_host",)),
    ("io", "pin sync, filter, outputs", ("u_core.u_io",)),
    ("rules", "rules, sequencer, rule memory", ("u_core.u_rules", "u_core.u_seq", "u_core.u_mem")),
    ("timer", "timers", ("u_core.u_timer",)),
    ("lane", "serial lane", ("u_core.u_lane",)),
    ("data", "data path, FIFOs", ("u_core.u_data",)),
    ("frame", "frame buffer control", ("u_core.u_frame",)),
    ("core", "clock tree, tie cells", ()),
]
NET_RE = re.compile(r"^u_core\.u_[a-z]+")
MAX_PINS = 64


def group_of_net(name):
    # nets named at the core level (u_core.act...) run between modules: their
    # drivers sit in a module, so they are left to the neighbour vote
    m = NET_RE.match(name)
    if m is None:
        return None
    prefix = m.group(0)
    for key, _, prefixes in GROUPS:
        if prefix in prefixes:
            return key
    return None


def dump(odb_path, csv_path):
    import odb

    db = odb.dbDatabase.create()
    odb.read_db(db, odb_path)
    block = db.getChip().getBlock()
    dbu = block.getDbUnitsPerMicron()

    cells, label, nbrs = {}, {}, collections.defaultdict(list)
    for inst in block.getInsts():
        master = inst.getMaster()
        if master.isBlock() or any(k in master.getName() for k in ("fill", "decap", "tap", "antenna")):
            continue
        x, y = inst.getLocation()
        name = inst.getName()
        cells[name] = (x / dbu, y / dbu, master.getWidth() / dbu, master.getHeight() / dbu)
        for it in inst.getITerms():
            net = it.getNet()
            if net and it.isOutputSignal():
                g = group_of_net(net.getName())
                if g:
                    label[name] = g
    direct = len(label)

    for net in block.getNets():
        if net.getSigType() in ("POWER", "GROUND", "CLOCK"):
            continue
        names = [it.getInst().getName() for it in net.getITerms() if it.getInst().getName() in cells]
        if 2 <= len(names) <= MAX_PINS:
            for n in names:
                nbrs[n].extend(m for m in names if m != n)

    for _ in range(50):
        new = {}
        for n in cells:
            if n in label:
                continue
            votes = collections.Counter(label[m] for m in nbrs[n] if m in label)
            if votes:
                new[n] = votes.most_common(1)[0][0]
        if not new:
            break
        label.update(new)

    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cell", "group", "x", "y", "w", "h"])
        for n, (x, y, cw, ch) in cells.items():
            w.writerow([n, label.get(n, "core"), f"{x:.2f}", f"{y:.2f}", f"{cw:.2f}", f"{ch:.2f}"])
        die = block.getDieArea()
        w.writerow(["#die", "", die.xMax() / dbu, die.yMax() / dbu, "", ""])
        for inst in block.getInsts():
            if inst.getMaster().isBlock():
                b = inst.getBBox()
                w.writerow(["#macro", inst.getName(), b.xMin() / dbu, b.yMin() / dbu,
                            (b.xMax() - b.xMin()) / dbu, (b.yMax() - b.yMin()) / dbu])
    print(f"{len(cells)} cells, {direct} named after their module, "
          f"{len(label) - direct} by neighbours, {len(cells) - len(label)} left (core)")


def plot(csv_path, png_path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from matplotlib.patches import Rectangle

    # categorical slots in fixed order, dark-surface steps (dataviz default palette)
    SURFACE, TEXT, TEXT2 = "#191919", "#efefef", "#9c9c9c"
    OTHER, MACRO = "#3a3a3a", "#2a2a2a"
    SLOTS = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]

    cells, macros, die = collections.defaultdict(list), [], None
    with open(csv_path) as f:
        for row in csv.DictReader(f):
            if row["cell"] == "#die":
                die = (float(row["x"]), float(row["y"]))
            elif row["cell"] == "#macro":
                macros.append([float(row[k]) for k in ("x", "y", "w", "h")])
            else:
                cells[row["group"]].append([float(row[k]) for k in ("x", "y", "w", "h")])
    total = sum(len(v) for v in cells.values())

    def polys(rects):
        return [[(x, y), (x + w, y), (x + w, y + h), (x, y + h)] for x, y, w, h in rects]

    cols, rows = 2, (len(GROUPS) + 1) // 2
    fig, axes = plt.subplots(rows, cols, figsize=(14, 3.35 * rows), facecolor=SURFACE)
    for ax, (key, title, _), colour in zip(axes.flat, GROUPS, SLOTS):
        ax.set_facecolor(SURFACE)
        ax.add_patch(Rectangle((0, 0), die[0], die[1], fill=False, ec=TEXT2, lw=0.6))
        for x, y, w, h in macros:
            ax.add_patch(Rectangle((x, y), w, h, fc=MACRO, ec="#555555", lw=0.5))
        rest = [r for k, v in cells.items() if k != key for r in v]
        ax.add_collection(PolyCollection(polys(rest), facecolors=OTHER, edgecolors="none"))
        ax.add_collection(PolyCollection(polys(cells[key]), facecolors=colour, edgecolors="none"))
        ax.set_xlim(-10, die[0] + 10)
        ax.set_ylim(-10, die[1] + 10)
        ax.set_aspect("equal")
        ax.axis("off")
        share = 100 * len(cells[key]) / total
        count = f"{len(cells[key]):,}".replace(",", " ")
        ax.set_title(f"{title}: {count} cells, {share:.0f}%",
                     color=TEXT, fontsize=11, loc="left", pad=4)
    for ax in list(axes.flat)[len(GROUPS):]:
        ax.axis("off")
    fig.suptitle("REFLEX layout by module (grey: the rest of the logic; dark boxes: the two SRAMs, "
                 "rule memory left, frame buffer right; pins at the top left)",
                 color=TEXT2, fontsize=10, x=0.012, ha="left", y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 0.985))
    fig.savefig(png_path, dpi=110, facecolor=SURFACE)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "dump":
        dump(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "plot":
        plot(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
