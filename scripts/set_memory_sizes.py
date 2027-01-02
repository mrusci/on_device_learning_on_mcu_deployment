#!/usr/bin/env python3
"""Set the L1/L2 memory sizes, FC stack size and FC icache option of the pulp_open platform.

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

FC stack (pulp-sdk link.ld)
---------------------------
In rtos/pulpos/pulp/kernel/chips/pulp/link.ld, .stack was 0x800 (2 KiB) and
sits immediately after .rodata. Large backward/training graphs (e.g. vww_bw at
~2.7 KiB and vww training loop at ~4.1 KiB FC call-chain frames) overflowed
downward past stack_start, corrupting .rodata constants and causing errors up
to 3.7e6 across 320/505 nodes. Raising .stack to 0x4000 (16 KiB) with
--fc-stack 16KiB eliminates the overflow (0/505 errors).

FC instruction cache (gvsoc soc.json)
------------------------------------
The pulp_open SoC configuration includes an fc_icache block. The script can
enable the cache at reset (--icache, adds "enabled": true) or restore the
upstream disabled default (--no-icache/--restore, removes the field).

Usage
-----
  # show what is currently configured
  python3 scripts/set_memory_sizes.py --show

  # set L1 to 1 MiB and L2 to 16 MiB (the current working configuration)
  python3 scripts/set_memory_sizes.py --l1 1MiB --l2 16MiB

  # only touch L1, leave L2 as it is
  python3 scripts/set_memory_sizes.py --l1 512KiB

  # restore all upstream settings (L1/L2, FC stack 2 KiB, FC icache disabled)
  python3 scripts/set_memory_sizes.py --restore

  # set the FC stack size in pulp-sdk link.ld (e.g. 16 KiB for vww_bw / training loops)
  python3 scripts/set_memory_sizes.py --fc-stack 16KiB

  # enable / disable the gvsoc FC instruction cache at reset
  python3 scripts/set_memory_sizes.py --icache
  python3 scripts/set_memory_sizes.py --no-icache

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

# Upstream ("original") values in gvsoc and pulp-sdk before local changes:
#   gvsoc    : L1 = 64 KiB, L2 = 1600 KiB (shared 1536 KiB)
#   pulp-sdk : L1 = 64 KiB, L2 = 512 KiB  (shared 448 KiB), FC stack = 2 KiB
ORIG_GVSOC_L1 = 0x00010000
ORIG_GVSOC_L2 = 0x00190000
ORIG_SDK_L1 = 0x00010000
ORIG_SDK_L2 = 0x00080000
ORIG_FC_STACK = 0x800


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
         lambda c: h8(c.l1_total), lambda: h8(ORIG_GVSOC_L1)),
    Site(GVSOC_CLUSTER, "gvsoc cluster L1 test-and-set alias",
         r'"ts_mapping"\s*:\s*\{\s*"base"\s*:\s*"0x10100000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l1_total), lambda: h8(ORIG_GVSOC_L1)),
    Site(GVSOC_SOC, "gvsoc soc L2 total",
         r'"l2"\s*:\s*\{\s*"base"\s*:\s*"0x1C000000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l2_total), lambda: h8(ORIG_GVSOC_L2)),
    Site(GVSOC_SOC, "gvsoc soc L2 shared banks",
         r'"base"\s*:\s*"0x1C010000"\s*,\s*"size"\s*:\s*"(0x[0-9A-Fa-f]+)"',
         lambda c: h8(c.l2_shared),
         lambda: h8(ORIG_GVSOC_L2 - L2_SHARED_OFFSET)),
    Site(GVSOC_L2SUB, "gvsoc L2 shared range",
         r"Area\(self,\s*'range',\s*0x1C010000,\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_shared),
         lambda: h8(ORIG_GVSOC_L2 - L2_SHARED_OFFSET)),
    Site(GVSOC_L2SUB, "gvsoc L2 whole range",
         r"Area\(self,\s*'range',\s*0x1C000000,\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_total), lambda: h8(ORIG_GVSOC_L2)),

    # --- pulp-sdk: linker script and archi headers ------------------------
    # The regions end 4 bytes short of the bank: the first word is reserved.
    Site(SDK_LINK, "link.ld L2 region",
         r"L2\s+:\s*ORIGIN\s*=\s*0x1c000004,\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_total - 4, upper=False),
         lambda: h8(ORIG_SDK_L2 - 4, upper=False)),
    Site(SDK_LINK, "link.ld L1 region",
         r"L1\s+:\s*ORIGIN\s*=\s*0x10000004,\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l1_total - 4, upper=False),
         lambda: h8(ORIG_SDK_L1 - 4, upper=False)),
    Site(SDK_LINK, "link.ld L1_aliased region",
         r"L1_aliased\s+:\s*ORIGIN\s*=\s*0x00000004,\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l1_total - 4, upper=False),
         lambda: h8(ORIG_SDK_L1 - 4, upper=False)),
    Site(SDK_MEMMAP, "memory_map.h ARCHI_L2_SHARED_SIZE",
         r"#define\s+ARCHI_L2_SHARED_SIZE\s+(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_shared, upper=False),
         lambda: h8(ORIG_SDK_L2 - L2_SHARED_OFFSET, upper=False)),
    Site(SDK_PROPS, "properties.h ARCHI_L2_SHARED_SIZE",
         r"#define\s+ARCHI_L2_SHARED_SIZE\s+(0x[0-9A-Fa-f]+)",
         lambda c: h8(c.l2_shared, upper=False),
         lambda: h8(ORIG_SDK_L2 - L2_SHARED_OFFSET, upper=False)),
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


FC_STACK_RE = (
    r"(stack_start\s*=\s*\.;\s*\n\s*\.\s*=\s*\.\s*\+\s*)(0x[0-9A-Fa-f]+)(;\s*\n\s*stack\s*=\s*\.;)"
)


def read_fc_stack():
    """Return the FC stack size in bytes from pulp-sdk link.ld, or None if unreadable."""
    full = ROOT / SDK_LINK
    if not full.is_file():
        return None
    m = re.search(FC_STACK_RE, full.read_text())
    return int(m.group(2), 16) if m else None


def apply_fc_stack(size_bytes):
    """Set the FC stack size in pulp-sdk link.ld."""
    full = ROOT / SDK_LINK
    if not full.is_file():
        print("  SKIP  link.ld FC stack (file not found: %s)" % SDK_LINK)
        return
    text = full.read_text()
    matches = list(re.finditer(FC_STACK_RE, text))
    if len(matches) != 1:
        print("  WARN  link.ld FC stack: expected 1 match in %s, found %d -- left untouched"
              % (SDK_LINK, len(matches)))
        return
    m = matches[0]
    old_literal = m.group(2)
    new_literal = "0x%x" % size_bytes
    if int(old_literal, 16) == size_bytes:
        print("  ok    %-46s %s (unchanged)" % ("link.ld FC stack", new_literal))
        return
    new_text = text[:m.start(2)] + new_literal + text[m.end(2):]
    full.write_text(new_text)
    print("  set   %-46s %s -> %s" % ("link.ld FC stack", old_literal, new_literal))


def read_fc_icache():
    """Return True if fc_icache has 'enabled': true in soc.json, False otherwise, or None if missing."""
    full = ROOT / GVSOC_SOC
    if not full.is_file():
        return None
    m = re.search(
        r'"fc_icache"\s*:\s*\{[^{}]*"config"\s*:\s*\{([^{}]*)\}',
        full.read_text(),
    )
    if not m:
        return None
    em = re.search(r'"enabled"\s*:\s*(true|false)', m.group(1))
    return em.group(1) == "true" if em else False


def apply_fc_icache(enable):
    """Enable or disable (restore upstream default) fc_icache in gvsoc soc.json."""
    full = ROOT / GVSOC_SOC
    if not full.is_file():
        print("  SKIP  gvsoc soc fc_icache (file not found: %s)" % GVSOC_SOC)
        return
    text = full.read_text()
    pat = re.compile(
        r'("fc_icache"\s*:\s*\{[^{}]*"config"\s*:\s*\{)([^{}]*)(\})',
    )
    matches = list(pat.finditer(text))
    if len(matches) != 1:
        print("  WARN  gvsoc soc fc_icache: expected 1 match in %s, found %d -- left untouched"
              % (GVSOC_SOC, len(matches)))
        return

    m = matches[0]
    body = m.group(2)
    cur = read_fc_icache()
    if cur == enable:
        state = "enabled" if enable else "disabled"
        print("  ok    %-46s %s (unchanged)" % ("gvsoc soc fc_icache", state))
        return

    if enable:
        if re.search(r'"enabled"\s*:\s*(?:true|false)', body):
            new_body = re.sub(r'("enabled"\s*:\s*)(?:true|false)', r'\1true', body, count=1)
        else:
            # Insert `"enabled": true` after the last entry, matching its indentation.
            new_body = re.sub(
                r'([ \t]+)("[^"]+"\s*:\s*[^,\n]+)(\s*)$',
                r'\1\2,\n\1"enabled": true\3',
                body,
                count=1,
            )
    else:
        # Remove the `"enabled": ...` entry so the file matches upstream cleanly.
        new_body = re.sub(r',\s*\n[ \t]*"enabled"\s*:\s*(?:true|false)', '', body, count=1)
        new_body = re.sub(r'[ \t]*"enabled"\s*:\s*(?:true|false)\s*,?\s*\n?', '', new_body, count=1)

    new_text = text[:m.start(2)] + new_body + text[m.end(2):]
    full.write_text(new_text)
    print("  set   %-46s %s -> %s"
          % ("gvsoc soc fc_icache",
             "enabled" if cur else "disabled",
             "enabled" if enable else "disabled"))


def show_current():
    l1, l2 = read_current()
    fc_stack = read_fc_stack()
    icache = read_fc_icache()
    print("Currently configured (from the gvsoc memory maps):")
    print("  L1 total : %s" % (human(l1) if l1 else "<could not read>"))
    print("  L2 total : %s" % (human(l2) if l2 else "<could not read>"))
    print("  FC stack : %s" % ("%s (0x%x)" % (human(fc_stack), fc_stack) if fc_stack else "<could not read>"))
    print("  FC icache: %s" % ("<could not read>" if icache is None else ("enabled" if icache else "disabled")))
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
    elif cfg.l2_shared % (12 * 4 * 4):
        # gvsoc l2_subsystem.py divides l2_shared across 12 regions x 4 banks = 48 cuts.
        # Unaligned cut sizes truncate in int(...) and hang GVSoC on boot.
        step = 12 * 1024  # lcm(4 KiB, 192 B)
        sug_shared = ((cfg.l2_shared + step - 1) // step) * step
        sug_total = sug_shared + L2_SHARED_OFFSET
        errors.append(
            "L2 shared (%s = %s total - %s private) must be divisible by 48*4 bytes "
            "(gvsoc 12 regions x 4 banks); try --l2 %s (%s shared)"
            % (human(cfg.l2_shared), human(cfg.l2_total), human(L2_SHARED_OFFSET),
               human(sug_total).replace(" ", ""), human(sug_shared))
        )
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
    parser.add_argument("--fc-stack", type=parse_size, metavar="SIZE",
                        help="FC stack size in pulp-sdk link.ld (default upstream: %s)"
                             % human(ORIG_FC_STACK))
    icache_grp = parser.add_mutually_exclusive_group()
    icache_grp.add_argument("--icache", dest="icache", action="store_true", default=None,
                            help="enable the gvsoc FC instruction cache at reset")
    icache_grp.add_argument("--no-icache", dest="icache", action="store_false",
                            help="disable the gvsoc FC instruction cache at reset (upstream default)")
    parser.add_argument("--restore", action="store_true",
                        help="restore all upstream values (L1/L2, FC stack %s, FC icache disabled)"
                             % human(ORIG_FC_STACK))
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
        if args.l1 or args.l2 or args.fc_stack or args.icache is not None:
            parser.error("--restore cannot be combined with --l1/--l2/--fc-stack/--icache/--no-icache")
        print("Restoring upstream pulp_open configuration "
              "(gvsoc L1 %s / L2 %s, pulp-sdk L1 %s / L2 %s, FC stack %s, FC icache disabled)"
              % (human(ORIG_GVSOC_L1), human(ORIG_GVSOC_L2),
                 human(ORIG_SDK_L1), human(ORIG_SDK_L2), human(ORIG_FC_STACK)))
        for site in SITES:
            apply_site(site, site.original())
        apply_fc_stack(ORIG_FC_STACK)
        apply_fc_icache(False)
    else:
        if not args.l1 and not args.l2 and not args.fc_stack and args.icache is None:
            parser.error("give --l1, --l2, --fc-stack, and/or --icache/--no-icache, "
                         "or use --restore / --show / --units")
        if args.fc_stack and args.fc_stack % 16:
            print("error: FC stack (%s) must be a multiple of 16 bytes"
                  % human(args.fc_stack), file=sys.stderr)
            return 1
        if args.l1 or args.l2:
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
        if args.fc_stack:
            apply_fc_stack(args.fc_stack)
        if args.icache is not None:
            apply_fc_icache(args.icache)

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
