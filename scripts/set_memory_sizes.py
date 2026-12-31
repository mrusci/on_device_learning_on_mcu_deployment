#!/usr/bin/env python3
"""Set the L1 and L2 memory sizes of the pulp_open platform.

The sizes are hardcoded, in a handful of different notations, in two
independent repositories:

  * gvsoc    - the simulated memory maps (what the hardware actually has)
  * pulp-sdk - the linker script and the archi headers (what the runtime
               believes the hardware has)

Both have to agree, and raising one without the other either wastes the extra
memory or produces a build that silently writes outside the simulated banks.
This script rewrites every one of those sites from a single pair of numbers,
and can put them all back to their pre-change values.

match is deliberately not touched: test/targets/pulp_open.py holds the match
side of the configuration (and the cluster libs derive L1_SCRATCHPAD_SIZE from
it via PulpCluster.module_options), so it stays hand-edited.

Usage
-----
The script resolves the repository root from its own location, so it can be
invoked from the repository root (recommended) or any other directory:

  # show what is currently configured
  python3 scripts/set_memory_sizes.py --show

  # set L1 to 1 MiB and L2 to 16 MiB (the current working configuration)
  python3 scripts/set_memory_sizes.py --l1 1MiB --l2 16MiB

  # only touch L1, leave L2 as it is
  python3 scripts/set_memory_sizes.py --l1 512KiB

  # back to the upstream values (L1 128 KiB / L2 4 MiB)
  python3 scripts/set_memory_sizes.py --restore

  # list the size units that --l1/--l2 accept
  python3 scripts/set_memory_sizes.py --units

After changing the sizes, gvsoc and pulp-sdk must be rebuilt (and the match
build directory regenerated) for the new values to take effect -- see the
reminder printed at the end of a run.
"""

import argparse
import re
import sys
from pathlib import Path

# The script lives in <repo>/scripts/, while the dependency checkouts are at
# the repository root, so resolve one level above the script directory.
ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Layout constants
# ---------------------------------------------------------------------------

# L2 is split into two 32 KiB private banks followed by the shared region, so
# the shared region is always the total minus this offset.
L2_SHARED_OFFSET = 0x10000

# Upstream ("original") configuration, i.e. the values in git before any of
# the local memory changes: L1 = 128 KiB, L2 = 4 MiB.
ORIG_L1_TOTAL = 0x00020000
ORIG_L2_TOTAL = 0x00400000


class Site:
    """One hardcoded size, as a regex whose group 1 is the value to rewrite."""

    def __init__(self, path, label, pattern, value, original, count=1):
        self.path = path            # repo-relative path
        self.label = label          # human readable description
        self.pattern = pattern      # regex, group(1) == the literal to replace
        self.value = value          # fn(Cfg) -> replacement literal
        self.original = original    # fn()    -> pre-change literal
        self.count = count          # how many matches are expected

    def resolve(self):
        return ROOT / self.path


class Cfg:
    """The derived numbers every site is rendered from."""

    def __init__(self, l1_total, l2_total):
        self.l1_total = l1_total
        self.l2_total = l2_total

    @property
    def l2_shared(self):
        return self.l2_total - L2_SHARED_OFFSET


def h8(value, upper=True):
    """Format as the 8-digit hex literal these files use."""
    return ("0x%08X" if upper else "0x%08x") % value


# ---------------------------------------------------------------------------
# Every place a size is written down
# ---------------------------------------------------------------------------

GVSOC_CLUSTER = "gvsoc/pulp/pulp/chips/pulp_open/cluster.json"
GVSOC_SOC = "gvsoc/pulp/pulp/chips/pulp_open/soc.json"
GVSOC_L2SUB = "gvsoc/pulp/pulp/chips/pulp_open/l2_subsystem.py"
SDK_LINK = "pulp-sdk/rtos/pulpos/pulp/kernel/chips/pulp/link.ld"
SDK_MEMMAP = "pulp-sdk/rtos/pulpos/pulp_archi/include/archi/chips/pulp/memory_map.h"
SDK_PROPS = "pulp-sdk/rtos/pulpos/pulp_archi/include/archi/chips/pulp/properties.h"

SITES = [
    # --- gvsoc: the simulated memories -----------------------------------
    Site(GVSOC_CLUSTER, "gvsoc cluster L1 bank",
         r'"l1"\s*:\s*\{\s*"mapping"\s*:\s*\{\s*"base"\s*:\s*"0x10000000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l1_total), lambda: h8(ORIG_L1_TOTAL)),
    Site(GVSOC_CLUSTER, "gvsoc cluster L1 test-and-set alias",
         r'"ts_mapping"\s*:\s*\{\s*"base"\s*:\s*"0x10100000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l1_total), lambda: h8(ORIG_L1_TOTAL)),
    Site(GVSOC_SOC, "gvsoc soc L2 total",
         r'"l2"\s*:\s*\{\s*"base"\s*:\s*"0x1C000000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l2_total), lambda: h8(ORIG_L2_TOTAL)),
    Site(GVSOC_SOC, "gvsoc soc L2 shared banks",
         r'"base"\s*:\s*"0x1C010000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l2_shared),
         lambda: h8(ORIG_L2_TOTAL - L2_SHARED_OFFSET)),
    Site(GVSOC_L2SUB, "gvsoc L2 shared range",
         r"Area\(self,\s*'range',\s*0x1C010000,\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_shared),
         lambda: h8(ORIG_L2_TOTAL - L2_SHARED_OFFSET)),
    Site(GVSOC_L2SUB, "gvsoc L2 whole range",
         r"Area\(self,\s*'range',\s*0x1C000000,\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_total), lambda: h8(ORIG_L2_TOTAL)),

    # --- pulp-sdk: linker script and archi headers ------------------------
    # The regions end 4 bytes short of the bank: the first word is reserved.
    Site(SDK_LINK, "link.ld L2 region",
         r"L2\s+:\s*ORIGIN\s*=\s*0x1c000004,\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_total - 4, upper=False),
         lambda: h8(ORIG_L2_TOTAL - 4, upper=False)),
    Site(SDK_LINK, "link.ld L1 region",
         r"L1\s+:\s*ORIGIN\s*=\s*0x10000004,\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l1_total - 4, upper=False),
         lambda: h8(ORIG_L1_TOTAL - 4, upper=False)),
    Site(SDK_LINK, "link.ld L1_aliased region",
         r"L1_aliased\s+:\s*ORIGIN\s*=\s*0x00000004,\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l1_total - 4, upper=False),
         lambda: h8(ORIG_L1_TOTAL - 4, upper=False)),
    Site(SDK_MEMMAP, "memory_map.h ARCHI_L2_SHARED_SIZE",
         r"#define\s+ARCHI_L2_SHARED_SIZE\s+(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_shared, upper=False),
         lambda: h8(ORIG_L2_TOTAL - L2_SHARED_OFFSET, upper=False)),
    Site(SDK_PROPS, "properties.h ARCHI_L2_SHARED_SIZE",
         r"#define\s+ARCHI_L2_SHARED_SIZE\s+(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_shared, upper=False),
         lambda: h8(ORIG_L2_TOTAL - L2_SHARED_OFFSET, upper=False)),
]


# ---------------------------------------------------------------------------
# Size parsing / reporting
# ---------------------------------------------------------------------------

# Only binary (power-of-two) units are supported: KiB, MiB, GiB.
# Decimal units (KB, MB, GB) are not accepted because memory banks require
# power-of-two alignment on 4 KiB boundaries.
BINARY_UNITS = {"k": 2 ** 10, "m": 2 ** 20, "g": 2 ** 30}

SIZE_RE = re.compile(r"^\s*(\d+)\s*(?:([kKmMgG])[iI][bB]|([bB]))?\s*$")

UNITS_HELP = """\
Supported size units
--------------------
  binary (powers of two)
    KiB  1024 B
    MiB  1048576 B
    GiB  1073741824 B
  """


def parse_size(text):
    """Parse a size into bytes.

    Accepts 1GiB / 512MiB / 16MiB / 1024KiB (binary) and 1048576 (plain bytes).
    Decimal units (KB, MB, GB) are not accepted.
    """
    m = SIZE_RE.match(text)
    if not m:
        raise argparse.ArgumentTypeError(
            "cannot parse size %r\n\n%s" % (text, UNITS_HELP))
    number, unit = m.group(1), m.group(2)
    value = int(number)
    if unit:
        value *= BINARY_UNITS[unit.lower()]
    if value <= 0:
        raise argparse.ArgumentTypeError("size must be positive: %r" % text)
    return value


def human(num_bytes):
    """Describe a byte count in binary units."""
    for suffix, factor in (("GiB", 2 ** 30), ("MiB", 2 ** 20), ("KiB", 2 ** 10)):
        if num_bytes >= factor and num_bytes % factor == 0:
            return "%d %s" % (num_bytes // factor, suffix)
    return "%d B" % num_bytes


def read_current():
    """Read back the L1/L2 totals the stack is configured with right now.

    Returns (l1_total, l2_total); either may be None if it could not be read.
    """
    def grab(path, pattern):
        full = ROOT / path
        if not full.is_file():
            return None
        m = re.search(pattern, full.read_text())
        return int(m.group(1), 16) if m else None

    l1 = grab(GVSOC_CLUSTER,
              r'"l1"\s*:\s*\{\s*"mapping"\s*:\s*\{\s*"base"\s*:\s*"0x10000000"'
              r'\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"')
    l2 = grab(GVSOC_SOC,
              r'"l2"\s*:\s*\{\s*"base"\s*:\s*"0x1C000000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"')
    return l1, l2


def show_current():
    l1, l2 = read_current()
    print("Currently configured (from the gvsoc memory maps):")
    print("  L1 total : %s" % (human(l1) if l1 else "<could not read>"))
    print("  L2 total : %s" % (human(l2) if l2 else "<could not read>"))
    print()
    print("Per-site values:")
    for site in SITES:
        full = site.resolve()
        if not full.is_file():
            print("  %-46s %s" % (site.label, "<missing file>"))
            continue
        found = re.findall(site.pattern, full.read_text())
        print("  %-46s %s" % (site.label, ", ".join(found) or "<no match>"))


# ---------------------------------------------------------------------------
# Rewriting
# ---------------------------------------------------------------------------

def apply_site(site, new_literal):
    full = site.resolve()
    if not full.is_file():
        print("  SKIP  %s (file not found: %s)" % (site.label, site.path))
        return
    text = full.read_text()
    matches = list(re.finditer(site.pattern, text))
    if len(matches) != site.count:
        print("  WARN  %s: expected %d match(es) in %s, found %d -- left untouched"
              % (site.label, site.count, site.path, len(matches)))
        return

    # Rewrite from the end so earlier spans stay valid.
    old_values = []
    for m in reversed(matches):
        start, end = m.span(1)
        old_values.append(text[start:end])
        text = text[:start] + new_literal + text[end:]
    old_values.reverse()

    if all(v == new_literal for v in old_values):
        print("  ok    %-46s %s (unchanged)" % (site.label, new_literal))
        return
    print("  set   %-46s %s -> %s"
          % (site.label, ", ".join(old_values), new_literal))
    full.write_text(text)


def validate(cfg):
    errors = []
    if cfg.l1_total % 4096:
        errors.append("L1 total (%s) must be a multiple of 4 KiB" % human(cfg.l1_total))
    if cfg.l2_total % 4096:
        errors.append("L2 total (%s) must be a multiple of 4 KiB" % human(cfg.l2_total))
    if cfg.l2_total <= L2_SHARED_OFFSET:
        errors.append("L2 total must exceed the %s of private banks"
                      % human(L2_SHARED_OFFSET))
    # The L1 banks are aliased into the cluster's low address space, and gvsoc
    # maps the test-and-set region at a fixed 1 MiB offset above the banks.
    if cfg.l1_total > 0x00100000:
        errors.append("L1 total above 1 MiB would overlap the test-and-set alias "
                      "at 0x10100000")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Set the pulp_open L1/L2 sizes across gvsoc and pulp-sdk.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=UNITS_HELP,
    )
    parser.add_argument("--l1", type=parse_size, metavar="SIZE",
                        help="total L1 (cluster TCDM) size")
    parser.add_argument("--l2", type=parse_size, metavar="SIZE",
                        help="total L2 size (private banks included)")
    parser.add_argument("--restore", action="store_true",
                        help="restore the original, pre-change values "
                             "(L1 %s / L2 %s)" % (human(ORIG_L1_TOTAL),
                                                  human(ORIG_L2_TOTAL)))
    parser.add_argument("--show", action="store_true",
                        help="print the values currently configured and exit")
    parser.add_argument("--units", action="store_true",
                        help="print the size units --l1/--l2 accept and exit")
    args = parser.parse_args(argv)

    if args.units:
        print(UNITS_HELP)
        return 0

    if args.show:
        show_current()
        return 0

    if args.restore:
        if args.l1 or args.l2:
            parser.error("--restore cannot be combined with --l1/--l2")
        print("Restoring the original pulp_open memory configuration "
              "(L1 %s / L2 %s)"
              % (human(ORIG_L1_TOTAL), human(ORIG_L2_TOTAL)))
        for site in SITES:
            apply_site(site, site.original())
    else:
        if not args.l1 and not args.l2:
            parser.error("give --l1 and/or --l2, or use --restore / --show / --units")
        # A partial request keeps whatever the other level is set to now, so
        # --l1 alone does not quietly reset L2.
        cur_l1, cur_l2 = read_current()
        l1_total = args.l1 or cur_l1
        l2_total = args.l2 or cur_l2
        if l1_total is None or l2_total is None:
            parser.error("could not read the current size of the level you left "
                         "unspecified; pass both --l1 and --l2")
        cfg = Cfg(l1_total, l2_total)

        errors = validate(cfg)
        if errors:
            for err in errors:
                print("error: %s" % err, file=sys.stderr)
            return 1

        print("Setting the pulp_open memory configuration")
        print("  L1 total %s" % human(cfg.l1_total))
        print("  L2 total %s (shared %s)"
              % (human(cfg.l2_total), human(cfg.l2_shared)))
        for site in SITES:
            apply_site(site, site.value(cfg))

    print()
    print("Rebuild for the new sizes to take effect:")
    print("  * gvsoc:    make -C gvsoc build  (or your usual gvsoc build target)")
    print("  * pulp-sdk: re-source configs/pulp-open.sh and rebuild the SDK")
    print("  * match:    update L1_TOTAL_KB_SIZE / L2_TOTAL_KB_SIZE in")
    print("              match/test/targets/pulp_open.py to match, then "
          "regenerate the build directory")
    return 0


if __name__ == "__main__":
    sys.exit(main())
