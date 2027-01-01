# opnsense-cake: the CAKE scheduler for FreeBSD dummynet and OPNsense

CAKE (Common Applications Kept Enhanced) is the traffic scheduler behind
Linux's `sch_cake` and OpenWrt's SQM. It keeps latency low on a busy
connection, so calls, games and browsing stay responsive while something
else saturates the link, and it shares bandwidth fairly between devices,
not just between connections. FreeBSD's dummynet, and with it the OPNsense
traffic shaper, offers FQ-CoDel but not CAKE. This repository is a port of
CAKE to dummynet, and an OPNsense plugin to use it.

CAKE is the work of Jonathan Morton, Toke Høiland-Jørgensen, Dave Taht,
Sebastian Moeller, Kevin Darbyshire-Bryant and Ryan Mounce, who wrote
Linux's `sch_cake`; this port follows their code, under its BSD-3-Clause
license option, and is checked against it packet by packet. The dummynet
side follows FreeBSD's FQ-CoDel scheduler by Rasool Al-Saadi (Centre for
Advanced Internet Architectures, Swinburne University of Technology).

What it adds over FQ-CoDel:

- **Host isolation**: bandwidth is shared per device first, then per
  connection, so a machine with dozens of connections (game updates,
  backups, torrents) can't crowd out the others.
- **Link-layer overhead compensation** (Ethernet, DOCSIS, VDSL2, ADSL
  presets): packets are charged what they take on the line, so the shaper
  can be set closer to the real line rate.
- **Diffserv tins**: DSCP-marked traffic such as voice gets priority within
  a capped share.
- **ACK filter**, for asymmetric links where download ACKs fill the uplink.
- COBALT AQM, DSCP wash, ingress mode and a byte memory limit.

**Status:** tested on OPNsense 26.7 (FreeBSD 15.1) in a VM with the test
suites in [VERIFICATION.md](VERIFICATION.md), on bare metal on a small
Intel Atom box with a Realtek NIC (see
[Small multi-core firewalls](#small-multi-core-firewalls-receive-side-scaling-if-one-cpu-runs-out)),
and in use on one OPNsense 26.7 router (a Proxmox VM) on a 2 Gbit/s
symmetric fiber link. **Running
OPNsense in a VM? Set `kern.hz=1000`**
([why](#opnsense-in-a-vm-set-kernhz1000)); it helps FQ-CoDel too. `dn_cake.ko` is an unofficial kernel module: it runs
in your firewall's kernel and is not supported by OPNsense or FreeBSD. If
it can't be used, the plugin leaves the shaper on each pipe's own
scheduler.

This project was written and tested with the help of an AI coding
assistant (Claude): code, tests and documentation. The author directed
the work, ran the tests on the systems described here, and is
responsible for what is in the repository.

To install on OPNsense, see [Install on OPNsense](#install-on-opnsense) and
[`plugin/README.md`](plugin/README.md). Read [Security notes](#security-notes)
first; vulnerabilities can be reported as described in
[`SECURITY.md`](SECURITY.md).

More documentation:

- [`plugin/README.md`](plugin/README.md): building the packages, upgrading
  and removing them
- [`FREEBSD.md`](FREEBSD.md): CAKE on FreeBSD without the plugin: building
  the module, its `dnctl` options, and the patches that build it into
  dummynet
- [`DESIGN.md`](DESIGN.md): what is implemented compared with Linux's
  sch_cake, how, and why it differs where it does; the roadmap
- [`VERIFICATION.md`](VERIFICATION.md): the test suites, the comparisons
  with sch_cake and their results

## Install on OPNsense

The plugin route changes none of OPNsense's own files and survives its
updates. By default it uses the stock dummynet with `dn_cake.ko`. Ticking
*Sub-tick release* on the CAKE page and pressing Apply replaces part of the
kernel at runtime: the wrapper swaps a forked dummynet (`dummynet_st.ko`, in
beta) in for the stock `dummynet.ko`. There are three packages:

- **`cake-kmod`**: `dn_cake.ko`, one for each OPNsense kernel the release
  is built for (`/usr/local/libexec/cake/kernels/<kernel>/`, from 1.5.19), and a
  dnctl that can set CAKE parameters, in `/usr/local/libexec/cake/`. It is
  built for one OPNsense series (26.7 is FreeBSD 15.1) and records that
  release.
- **`dummynet-st`** (beta, off by default): `/boot/modules/dummynet_st.ko`,
  dummynet with CAKE built in that releases packets between clock ticks
  ([SUBTICK.md](SUBTICK.md)), built and checked like `cake-kmod`, one for
  each kernel. Nothing
  loads it at boot: the wrapper swaps it in for the stock `dummynet.ko`
  while CAKE entries are enabled (or, with *Sub-tick release for* set to
  *All pipes*, whenever the shaper has pipes, so FQ-CoDel and the other
  schedulers release between ticks too), if *Sub-tick release* is
  ticked on the CAKE page, and uses the stock dummynet and
  `dn_cake.ko` when it does not match the kernel or does not load.
- **`os-cake`**: a **Firewall → Shaper → CAKE** page and a dnctl wrapper.
  It depends on `cake-kmod` and `dummynet-st`.

`rc.d/dnctl` loads the shaper rules through the wrapper (`dnctl_program`, set
in `/usr/local/etc/rc.conf.d/dnctl`). The wrapper switches the pipes listed on
the CAKE page to `type cake` with their options, loads `dn_cake.ko` and runs
the CAKE capable dnctl. If no pipe uses CAKE, or the module is missing or was
built for another FreeBSD release or another `dummynet.ko`, it passes the rules on unchanged to
`/sbin/dnctl`, logs why, and the shaper keeps running with each pipe's own
scheduler.

### Install the packages

The packages are ready built for **OPNsense 26.7 (amd64)**, so there is
nothing to build. From 1.5.19, a release carries modules for the kernel of
the current OPNsense release and, once OPNsense has published it ahead of
its release, for the next one, so updating OPNsense and the packages in
either order keeps CAKE. Up to 1.5.17, a release matched one kernel's
`dummynet.ko` (1.5.17: 26.7.8's, which 26.7.9 and 26.7.10 also ship).
On a kernel a release has no modules for, the plugin leaves the pipes on
their own scheduler. They are in a signed
package repository, and attached to
the [releases](https://github.com/pletch/opnsense-cake/releases).

**From the repository** (recommended): bring OPNsense up to date first (the
Plugins page won't install a plugin on an out-of-date firewall). Then, as root
on the firewall (console or ssh, shell option 8), trust the repository's key
and add the repository:

```sh
mkdir -p /usr/local/etc/pkg/fingerprints/cake/trusted /usr/local/etc/pkg/fingerprints/cake/revoked
fetch -o /usr/local/etc/pkg/fingerprints/cake/trusted/cake-repo https://raw.githubusercontent.com/pletch/opnsense-cake/main/plugin/keys/cake-repo.fingerprint
fetch -o /usr/local/etc/pkg/repos/cake.conf https://raw.githubusercontent.com/pletch/opnsense-cake/main/plugin/cake.conf
pkg update
```

`pkg update` must say `3 packages processed` the first time. If it prints `No
trusted public keys found` or `No trusted certificate`, the catalogue does not
match the fingerprint, and pkg installs nothing from the repository, even
though the command still ends with `All repositories are up to date`. The
fingerprint is in `/usr/local/etc/pkg/fingerprints/cake/trusted/cake-repo`:
check it against [Security notes](#security-notes) and the release notes. Both
files come from this repository on GitHub rather than from the package host,
so the host alone can't supply a key of its own.

Then, on **System → Firmware → Plugins**, click **Click to view the community
plugins** at the bottom of the list (`os-cake` is hidden until you do, and the
search box won't find it), and press **+** on `os-cake`. OPNsense shows its
*Third party software* notice, as it does for any package not from OPNsense;
press **Install**. pkg checks every package it installs against the signed
catalogue, and `os-cake` brings `cake-kmod` and `dummynet-st` along.

Without the GUI, the same install from the shell, after the commands above:

```sh
pkg install -r cake os-cake
/usr/local/opnsense/scripts/firmware/register.php install os-cake
```

The last command registers the plugin, as the Plugins page does when it
installs one; from the shell, `pkg` skips that, and the Plugins page would
list `os-cake` as *misconfigured*. A firewall that installed the packages from
files moves over to the repository with
`pkg install -fy -r cake cake-kmod dummynet-st os-cake`.

**From the files:** with the versions of the latest release,

```sh
cd /tmp
fetch https://github.com/pletch/opnsense-cake/releases/download/v1.5.20/cake-kmod-1.5.20.pkg
fetch https://github.com/pletch/opnsense-cake/releases/download/v1.5.20/dummynet-st-1.0.20.pkg
fetch https://github.com/pletch/opnsense-cake/releases/download/v1.5.20/os-cake-1.4.20.pkg
fetch https://github.com/pletch/opnsense-cake/releases/download/v1.5.20/SHA256SUMS
sha256sum -c SHA256SUMS
pkg add cake-kmod-1.5.20.pkg
pkg add dummynet-st-1.0.20.pkg
pkg add os-cake-1.4.20.pkg
/usr/local/opnsense/scripts/firmware/register.php install os-cake
```

`sha256sum -c` must say `OK` for the three packages; `SHA256SUMS.sig` on the
release signs `SHA256SUMS` (see [`SECURITY.md`](SECURITY.md#verifying-packages)).
Install `cake-kmod` and `dummynet-st` first: `os-cake` depends on them. Registered, the plugin
is listed as *orphaned*, as any plugin installed from a file. That is
expected. Building the packages yourself (for another series, or from
source) is in [`plugin/README.md`](plugin/README.md).

### Set up the shaper

Then:

1. On **Firewall → Shaper**, set up pipes and queues as for FQ-CoDel, and point
   the shaper rules at the **queues**. Rules that target a pipe itself go
   through its internal FIFO: the pipe still limits the rate, but CAKE never
   sees the traffic. For a pipe with CAKE, the CAKE page warns of such a
   rule and **System → Services** shows CAKE stopped. FQ-CoDel's target,
   interval, quantum, limit and flows on the pipe also apply to CAKE; the
   quantum is the most a flow gets per round, and tins with a low rate share
   get less, as in sch_cake. The **FQ-CoDel limit** becomes CAKE's packet
   limit for the whole pipe, 10240 when empty: a value set for FQ-CoDel,
   such as 1000, caps the queue at about 13 ms at 900 Mbit/s and may drop
   in bursts that CAKE's default would absorb. Leave it empty unless you
   want a smaller queue. FQ-CoDel flows sets CAKE's flows per tin, at most 1024 as
   in sch_cake, which is also the value when empty.
2. On **Firewall → Shaper → CAKE**, add an entry for each pipe that should use
   CAKE: diffserv mode, isolation, link type (overhead), ACK filter and so on.
   Then **Apply**. The status line at the top says whether the module is in
   use, or why not.
3. With a link type set, the pipe bandwidth can be close to the line or sync
   rate; without one, set it 5–15% below. If the WAN carries a VLAN tag, add
   4 bytes: for Ethernet with a VLAN, set Overhead to 42 (the Ethernet link
   type's 38 plus 4) and keep its MPU of 84.
4. **If OPNsense runs in a VM, set `kern.hz` to 1000.** See below.

### Sub-tick release and OPNsense's CAKE test kernel

**Sub-tick release** on the CAKE page is off by default. Off, CAKE runs on the
stock dummynet with `dn_cake.ko`. Ticked, `dummynet-st` and its own CAKE release
packets between clock ticks. A setting already saved as on stays on through an
upgrade: from os-cake 1.4.15 the default only applies where none is saved.
From `dummynet-st` 1.0.19 its clock tick also stops while no pipe has anything
to release, so an idle firewall's CPU can sleep instead of waking 1000 times a
second; `sysctl net.inet.ip.dummynet.tick_park=0` keeps it ticking as before.

An OPNsense maintainer has built a snapshot kernel with this project's CAKE
inside its `dummynet.ko`, as a step towards CAKE in OPNsense itself. It is a test
build, from the `cake` branch of `opnsense/src` and based on 26.7.8, not a supported
release. To try it:

```
opnsense-update -zbkr 26.7.8_4
reboot
```

With the plugin installed, the CAKE page then works as usual, and its status line
says which CAKE is in use:

| *Sub-tick release* | What runs | Status line |
|---|---|---|
| Off | the kernel's built-in CAKE, with no module | "CAKE is built into this kernel" |
| On | `dummynet-st` and its own CAKE, **in place of** the built-in one | "It replaces the CAKE built into this kernel." |

So to test the kernel's own CAKE, leave the box unticked, and untick it if it was
already on. `dummynet-st` lists this one kernel, `26.7.8_4`: on any other kernel
with CAKE built in, the plugin stays on that kernel's CAKE and the page says why.

Without the plugin, remove it (`pkg delete os-cake dummynet-st cake-kmod`) and set
up the pipes, queues and rules on **Firewall → Shaper**, with the rules pointing at
the **queues**: traffic from a rule aimed at a pipe never reaches CAKE. Then set CAKE
on each pipe, using the numbers `dnctl pipe show` lists. For example, a download pipe
and an upload pipe with the ACK filter:

```
dnctl sched 10000 config pipe 10000 type cake diffserv4 triple-isolate
dnctl sched 10001 config pipe 10001 type cake diffserv3 triple-isolate ack-filter
```

Rates and queues stay as they were. Other options include `besteffort`, `flows`,
`dual-srchost`, `dual-dsthost`, `wash`, `ingress`, `overhead 18 mpu 64`, and presets
such as `docsis` and `pppoe-ptm`; see `man dnctl`. To check it:

```
dnctl sched show
sysctl net.inet.ip.dummynet.cake.stats
kldstat | grep -E 'dummynet|dn_cake'
```

`dnctl sched show` should say `type CAKE`, and `kldstat` should list only
`dummynet.ko`. A reboot, or Apply on the Shaper page, puts the pipe's own scheduler
back, so run the commands again after either.

Back to the stock kernel:

```
opnsense-update -bkr 26.7.10
reboot
```

One tester reported the console stopping at "Starting device manager" on this
kernel, with the system still coming up; going back to the stock kernel cleared it.
This has not been reproduced or explained. Tested here on a VM only.

### OPNsense in a VM: set `kern.hz=1000`

FreeBSD runs its clock at 100 Hz instead of 1000 when it detects a
hypervisor (`HZ_VM` in `kern/subr_param.c`): Proxmox, KVM, ESXi, Hyper-V,
bhyve and others. dummynet does all its timing in clock ticks, so at 100 Hz
every shaper suffers, not only CAKE:

- A saturated pipe sends 10 ms of traffic at once, e.g. 2.5 MB at
  2 Gbit/s, instead of 1 ms worth.
- dummynet's own FQ-CoDel and CoDel measure queue delay in ticks, so they
  see it in 10 ms steps against a 5 ms target.
- CAKE measures delay with a precise clock, but has to raise its target to
  15 ms (1.5 ticks), or the release bursts alone would look like a
  standing queue.

Check with `sysctl kern.hz`. To set it to 1000:

1. On **System → Settings → Tunables**, add `kern.hz` with value `1000`,
   and save.
2. Reboot, then check `sysctl kern.hz`. OPNsense writes the tunable to
   `/boot/loader.conf` during boot, so the first reboot may still come up
   at 100; if so, reboot once more.

On a 2 Gbit/s link at 1000 Hz, the timer cost is negligible (measured on a
Proxmox VM; see *Release bursts on real hardware* in
[DESIGN.md](DESIGN.md)). Bare-metal installs already run at 1000 Hz.

**Give the firewall VM CPU time it does not have to wait for.** dummynet
releases packets only when its tick runs. When the hypervisor runs
something else on the firewall's virtual CPU, ticks come late, then
release several ticks' traffic at once. Packets wait longer, and CAKE's
AQM, like FQ-CoDel's, sees that as a standing queue and drops more. On
the test bench, one busy process on the router VM's host CPU made
dummynet miss about half of its ticks (about 800 in 14 s ran over 5 ms
late, against 2 to 4 otherwise). The sender's loss recoveries rose from
about 25 to about 40, and a TCP download with the ACK filter fell from
47 to 43 Mbit/s (33 with the VMs not pinned to separate host CPUs). On
a busy host, pin the VM's vCPUs or give them a reservation. To check,
compare the change in `net.inet.ip.dummynet.tick_diff` over a minute with
60 × `kern.hz`: that's the share of ticks dummynet had to catch up, a
few percent or less on an idle host. The bench scripts in `test/` print it
with their results (`test/ticks.sh`).

### Small multi-core firewalls: receive side scaling, if one CPU runs out

A NIC with a single receive queue, as most Realtek and many small boxes'
NICs have, hands every packet it receives to one thread: pf, ipfw and the
queueing into the pipes all run on one CPU. On a small firewall that CPU
is the first to run out. Packets then wait in the NIC's receive ring,
ahead of the shaper, where CAKE cannot see or manage them: latency climbs
to tens of milliseconds while CAKE's own queues stay short.

OPNsense's kernel has software receive side scaling (RSS): it hashes the
packets itself and spreads that work over one netisr thread per CPU. It
is off by default, and it costs CPU, so turn it on only if one CPU is
really running out: `top -HS` shows one thread near 100% while latency
under load climbs. At 200 Mbit/s each way, the box below used 161 points
of busy CPU out of 400 without RSS and 254 with it, at the same latency.
"CPU" here means a logical CPU, as `sysctl hw.ncpu`
counts them: a core, or each of its threads with hyperthreading (SMT).
That is what netisr and RSS count. On **System → Settings → Tunables**,
add:

| tunable | value |
|---|---|
| `net.isr.bindthreads` | `1` |
| `net.isr.maxthreads` | `-1` (one thread per CPU) |
| `net.inet.rss.enabled` | `1` |
| `net.inet.rss.bits` | log2 of the number of CPUs, rounded up: `2` for 4, `3` for 6 or 8 |
| `net.isr.dispatch` | `hybrid` |

and reboot. `netstat -Q` should then list `ip` with policy `cpu`.

Measured on an Intel Atom x5-Z8350 (4 cores, 1.44 GHz) with an RTL8111,
CAKE on both directions of traffic forwarded through its one port
(`test/hw-subtick.sh`), ping RTT median under 4 greedy TCP flows each way:

| each way | without RSS | with RSS |
|---|---|---|
| 200 Mbit/s, stock dummynet | 5.4 ms | 2.4–2.6 ms |
| 250 Mbit/s, stock dummynet | 36 ms | 2.6 ms |
| 250 Mbit/s, dummynet-st | 7–11 ms | 1.2 ms |
| 300 Mbit/s, dummynet-st | 17–18 ms | 1.4–1.6 ms |

Without RSS, the figures from 250 Mbit/s up are with Realtek's driver, as
FreeBSD's hung there (below); with RSS, FreeBSD's own `re(4)`.

The dummynet-st figures are from 1.0.9 on (patch 0008 of
[SUBTICK.md](SUBTICK.md)'s series), which matters more with RSS: several
netisr threads then queue into the pipes at once, and before it they
waited on dummynet's lock.

NICs with several receive queues of their own (most Intel ones: `igb`,
`igc`, `ix`) already spread the receiving work over the CPUs: **leave RSS
off on those**. On an i5-4690 with Intel `igb` NICs on two ports, with NAT,
RSS brought no lower latency up to 860 Mbit/s each way and cost "in" rules
about 50 more points (152 against 102, of 400; the link was the limit
there, not the CPU).

**If you do turn on RSS, shape on the out direction**: download on LAN out,
upload on WAN out. A packet released from an "in" rule goes back through
the input path, which RSS spreads over the netisr threads at some cost; one
from an "out" rule goes straight out from dummynet's own thread. Busy CPU
out of 400, ping RTT median:

| box, each way, with RSS | "in" rules | "out" rules |
|---|---|---|
| Z8350, one port, 200 Mbit/s | 254, 0.99 ms | 192, 0.97 ms |
| Z8350, one port, 300 Mbit/s | 314, 1.25 ms | 251, 1.21 ms |
| i5, two ports, 860 Mbit/s | 152, 2.01 ms | 99, 1.98 ms |

The limit of "out" rules is dummynet's one thread: on the Z8350 at
300 Mbit/s each way it reached 88% of a CPU, and 2 of 5 runs fell short of
the rate. If yours gets there, "in" rules spread the load and hold the rate
at the higher cost. Without RSS, on the i5, the direction made no
difference to CPU.
The host isolation of CAKE is not affected: ipfw runs before pf's NAT on
output, so an "out" rule on WAN still sees LAN addresses (with NAT on two
ports, 1 flow against 8, each host got its half both ways, with "in" and
with "out" rules).

If you keep only "in" rules, also tick **Skip ipfw on output for traffic
shaped inbound** on the CAKE page (dummynet-st 1.0.11 on). A packet released
from an "in" rule then passes the shaper's rules (ipfw) on its way out at
once, instead of being checked against every rule again, none of which
would act on it: about a tenth of a CPU less at 200 Mbit/s each way on
the Z8350. It takes effect only while every enabled shaper rule is an
"in" rule on a single interface and no captive portal zone exists;
otherwise the page says why not.

FreeBSD's `re(4)` driver on the same box sometimes stopped transmitting
under sustained load (`re0: watchdog timeout` in `dmesg`, then again
every few seconds until a reboot): without RSS at 200–250 Mbit/s each
way, with the stock dummynet as well as the fork, and with RSS once, with
the stock dummynet and "out" rules at 300 Mbit/s each way. With RSS and
"in" rules it ran 20 runs up to 300 Mbit/s each way without one.
Realtek's driver, the **os-realtek-re** plugin, did not stop in any run:
use it if you run a Realtek NIC without RSS, or with "out" rules.

## Upgrade, roll back and remove

- **Upgrade:** from the repository, **System → Firmware → Updates** or
  `pkg upgrade -r cake`; from files,
  `pkg add` the new packages over the old ones. The plugin registration is
  kept. The install reloads the shaper, which swaps the loaded module for
  the new one (from os-cake 1.3.4: upgrading to it already does). Before
  1.3.4, the module already loaded stays in use until the pipes let go of
  it: disable the CAKE entries and Apply, then enable them and Apply again,
  or reboot.
- **Roll back** to an earlier release with `pkg add -f` and that release's
  packages (the repository has only the latest).
- **Turn CAKE off** without uninstalling: disable the CAKE entries and
  Apply. The pipes go back to their own scheduler and the module is
  unloaded.
- **Remove:** the trash icon on the Plugins page, which also removes
  `cake-kmod` and `dummynet-st` if the page or `pkg install -r cake os-cake`
  brought them along. From the shell, or after installing from files:
  `pkg delete os-cake dummynet-st cake-kmod`, then
  `/usr/local/opnsense/scripts/firmware/register.php remove os-cake`. The
  CAKE entries stay in the configuration, unused. To drop the repository
  too: `rm -r /usr/local/etc/pkg/repos/cake.conf /usr/local/etc/pkg/fingerprints/cake`.
- **If the firewall doesn't come up** after enabling CAKE, run
  `pkg delete -y os-cake dummynet-st cake-kmod` from the console, or
  restore a VM snapshot. A crash while the forked dummynet is loaded or
  its rules go in leaves `/conf/dummynet-st.loading` behind. From os-cake
  1.4.5, `/conf/dummynet-st.active` marks it in use, and a clean shutdown
  removes it; a boot that finds it left after a panic (from the kernel's
  message buffer, or a crash dump saved at boot on a machine that clears
  its memory), or after the second boot in a row that ended without a
  clean shutdown or an orderly `reboot` (power cuts, resets, hangs;
  `/conf/dummynet-st.unclean` counts them), does not load the fork either,
  and keeps it out across later boots (`/conf/dummynet-st.held`).
  The wrapper then uses the stock dummynet, and the CAKE page says why,
  until *Try again after the crash* there (from os-cake 1.4.8; before, Apply).
  From os-cake 1.4.22, `dn_cake.ko` has the same guard (`/conf/cake-kmod.*`);
  while it is held, each pipe uses its own scheduler.

Details, and building the packages yourself, are in
[`plugin/README.md`](plugin/README.md).

## FAQ

**How do I know CAKE is in use?** The status line on Firewall → Shaper →
CAKE says whether the module is loaded and how many pipes use it, or why
it can't be used. Below it, each pipe's statistics per tin, as
`tc -s qdisc` shows them on Linux.

![The CAKE page under load: the status line, the settings, the CAKE entries and each pipe's statistics per tin](docs/cake-page.png)

**What happens when OPNsense updates?** If the update changes
`dummynet.ko`, or moves to a new FreeBSD release, the plugin no longer
loads the module: the pipes keep running with their own scheduler (FQ-CoDel
or whatever they are set to), and the CAKE page says why. A `cake-kmod`
built for the new kernel brings CAKE back. Updates that leave
`dummynet.ko` unchanged, which are most of them, keep CAKE. A kernel with
CAKE built in, such as a test build from `opnsense-src-cake.patch`, needs no
module: the plugin uses that CAKE. Ticking *Sub-tick release* there replaces it
with `dummynet-st` and its own CAKE, if `dummynet-st` lists that kernel.

**Why does the firmware page say it can't find the repository?** If this
project's package repository can't be reached, `pkg update` fails as a whole,
even when the OPNsense mirror is fine: System → Firmware can report *Could
not find the repository on the selected mirror* and list no updates, and
`pkg upgrade` refuses to run. To confirm, run `pkg update -f` and look for
`Unable to update repository cake`. CAKE itself keeps running, as it needs
nothing from the repository. To get OPNsense updates in the meantime, turn
the repository off, and set it back to `yes` once it is reachable:

```sh
sed -i '' 's/enabled: yes/enabled: no/' /usr/local/etc/pkg/repos/cake.conf
```

**Why do the `net.inet.ip.dummynet.cake.*` sysctls show other values than
my pipes?** They are defaults, used only for a parameter that a scheduler's
configuration leaves out, not the values a pipe runs with. Each pipe's own
parameters are in `dnctl sched show` and on the CAKE page.

**Which diffserv mode?** `besteffort` if you don't mark traffic, otherwise
`diffserv3` or `diffserv4`. `diffserv8` and `precedence` are experimental:
under load, busy higher tins can starve a lower one.

**Why does my pipe show a mask warning?** A pipe with a mask gets a
scheduler instance per host, so the plugin doesn't use CAKE on it. Set the
mask to none: CAKE's host isolation shares bandwidth between hosts itself.

**Why is `os-cake` listed as orphaned on the Plugins page?** It was
installed from a file, not from one of the firewall's package
repositories. That is expected; see *Install the packages*.

**Does it work on real hardware?** It is built for any amd64 OPNsense
26.7. It has been tested in VMs and on a bare-metal Intel Atom x5-Z8350
with a Realtek NIC (see *Status*), and a user runs it in production on
bare metal with Intel `em` and `igb` NICs on gigabit fibre
([test reports](https://github.com/pletch/opnsense-cake/discussions/10)).
Reports from other hardware, and from cable and DSL links, are welcome
there.

**Where do I report a problem?** Bugs in the GitHub issues, with the
OPNsense version, the CAKE settings and the status line. Vulnerabilities
privately, as described in [`SECURITY.md`](SECURITY.md).

## Security notes

- **It runs in the kernel.** A bug in `dn_cake.ko` can crash the firewall.
  `dummynet_st.ko`, which replaces all of dummynet, more so. Keep a way
  back: a VM snapshot, or console access to run
  `pkg delete -y os-cake dummynet-st cake-kmod`.
- **Compatibility is checked against the exact `dummynet.ko`.** The module
  depends on dummynet's internal structures, which no interface version
  covers. From `cake-kmod` 1.3, the package records the SHA256 of the
  `dummynet.ko` it was built against (from 1.5.19, one per kernel it has a
  module for), and the plugin only loads CAKE if the `dummynet.ko` in use
  matches (as well as the FreeBSD release). OPNsense
  builds its kernels reproducibly: 26.7 and 26.7.7, 485 commits apart, ship
  a byte-identical `dummynet.ko`. So the file changes only when dummynet or
  a header it uses does, and an OPNsense update that changes it switches
  the pipes back to their own scheduler, with the reason on the CAKE page,
  until `cake-kmod` is rebuilt. A CI job checks every day which kernel
  the current OPNsense release installs, and the next kernel OPNsense has
  published ahead of its release, and opens an issue when the latest
  release has no modules for either, so a release with them can come
  before OPNsense's. No release is built without modules for the kernel
  of the current OPNsense release (a check in CI). With `cake-kmod` 1.0 or 1.1 only the
  release is checked.
- **CAKE is not used on pipes with a mask.** A mask creates a scheduler
  instance per host, and each CAKE instance allocates its flow tables (up to
  about 60 MB with 8 tins and 65536 flows). Allocation fails cleanly, but a
  mask on traffic from the Internet lets outsiders create instances. CAKE's
  host isolation does what masks were used for. From `os-cake` 1.3.3 the
  wrapper leaves a pipe with a mask on its own scheduler, logs why and
  shows it on the CAKE page; with `dnctl` directly, it is still up to you.
- **The plugin's memory limit is at most 256 MB** per pipe (`os-cake`
  1.3.3; 4096 MB before, and a larger configured value is lowered to 256
  with a warning on the CAKE page). Without one, the byte limit is four
  times what the pipe sends in an interval, at least 4 MB, and at most the
  packet limit (10240 by default) in full-size packets, about 15 MB.
- **Floods past the packet or byte limit** pick the fattest flow from a
  max-heap, as sch_cake does (from 1.4; before, a scan of the active
  flows): each drop costs O(log n), and the heap is rebuilt, O(n), only on
  the first overflow after 65535 packets without one.
- **The ACK filter** looks at no more than 128 queued packets of a flow per
  new ACK, so its cost per packet is bounded.
- **Packets are parsed defensively:** headers outside the first mbuf are
  copied out with bounds checks, and short or non-IP packets, and IPv4
  headers shorter than 20 bytes, go to a fixed flow. The ACK filter only
  takes a packet for TCP if its IP length covers the TCP header and fits
  in the packet. `test/fuzz.sh` runs the parsers and the scheduling core in
  userland under AddressSanitizer and UndefinedBehaviorSanitizer with
  millions of malformed packets (see [VERIFICATION.md](VERIFICATION.md)).
- **The plugin's dnctl wrapper** runs as root at every shaper start. It
  checks every value it takes from `config.xml` against what the GUI allows,
  so a hand-edited or restored configuration can't inject dnctl commands, and
  on any error it loads the shaper rules unchanged.
- **The package repository is signed** with the key in
  [`plugin/keys/cake-repo.pub`](plugin/keys/cake-repo.pub), kept offline,
  whose fingerprint (the SHA256 of that file) is
  `5f20160ba5f94441e79af9f1f1c2fe8ad8dd52cdea612efa838cdc798d2eb502`.
  The same key signs each release's `SHA256SUMS` (`SHA256SUMS.sig`).
  Releases after 1.4.4 are also built by CI with provenance attestations,
  and the builds are reproducible; see
  [`SECURITY.md`](SECURITY.md#verifying-packages).

## Layout

```
sys/netpfil/ipfw/dn_sched_cake.[ch]   kernel scheduler (type "cake", id 8)
sys/modules/dn_sched_cake/Makefile    out-of-tree kld build -> dn_cake.ko
plugin/net/cake/                      os-cake, an opnsense/plugins plugin (GUI page, dnctl wrapper)
plugin/kmod/                          cake-kmod package build (dn_cake.ko + a CAKE capable dnctl)
plugin/dummynet-st/                   dummynet-st package build (dummynet_st.ko)
plugin/build.sh                       builds the three packages on an OPNsense machine
patches/dummynet-subtick/             the forked dummynet: patches on opnsense-src-cake.patch, build.sh
patches/ipfw-cake.patch               ipfw(8)/dnctl(8): "type cake" parameters, display, manual
patches/opnsense-src-cake.patch       opnsense/src: scheduler in dummynet.ko, wire_len hook, ipfw patch
upstream/                             the build proposed to FreeBSD: resolve.sh, patches, build.sh
patches/opnsense-core-cake.patch      opnsense/core: Traffic Shaper support (older option set)
test/                                 latency, robustness, isolation, overhead, feature, perf and fuzz tests
docs/cake-page.png                    the CAKE page, shown in the FAQ
LICENSE                               BSD-3-Clause (scheduler) and BSD-2-Clause (everything else)
SECURITY.md                           how to report vulnerabilities, verifying packages
FREEBSD.md                            CAKE on FreeBSD without the plugin, patches
DESIGN.md                             what is implemented, design notes, roadmap
VERIFICATION.md                       tests and results
RELEASING.md                          how releases are built, signed and published
.github/workflows/                    CI: userland tests, package builds, OPNsense kernel watch
```
