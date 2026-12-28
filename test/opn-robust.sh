#!/bin/sh
# Run on the OPNsense VM; helpers for robustness.sh.
#
#   status            counters used for leak and consistency checks
#   params KEY=VAL..  set cake sysctl defaults (limit, flows, quantum, diffserv)
#   churn SECONDS     keep switching scheduler type, diffserv, isolation
#                     mode and pipe rate
#   allocfail SECONDS change the tin count with every table allocation
#                     failing for SECONDS, then with one flow and one host
#                     allocation failing (CAKE_DEBUG)
#   vnet SECONDS      two vnet jails joined by an epair, each with its own
#                     dummynet and a CAKE pipe (7 and 8): traffic between
#                     them, reconfigurations and scheduler deletions, and
#                     statistics read in a loop in both and in the host;
#                     prints which pipes each vnet saw, then removes them
#   v6up              IPv6 on the test links, shaped like IPv4
#   cpu SECONDS       all-CPU busy share over SECONDS, from kern.cp_time
#   prof SCHED SECONDS  time SCHED_enqueue/SCHED_dequeue (cake, fq_codel)
#                     with DTrace: calls, average and maximum ns
SYSCTL=net.inet.ip.dummynet.cake

case "$1" in
status)
	echo "mbufs $(netstat -m | sed -n 's|^\([0-9]*\)/.*mbufs in use.*|\1|p')"
	echo "dnmem $(vmstat -m | awk '$1 == "dummynet" { n += $2; b += $3 } END { print n, b }')"
	echo "check_errors $(sysctl -n $SYSCTL.check_errors 2>/dev/null || echo n/a)"
	echo "drops $(sysctl -n net.inet.ip.dummynet.io_pkt_drop)"
	echo "cake_loaded $(kldstat -q -n dn_cake.ko && echo yes || echo no)"
	echo "sched_backlog $(ipfw sched show 2>/dev/null |
	    awk '$1 ~ /^[0-9]+$/ && NF >= 9 { p += $(NF-2) } END { print p + 0 }')"
	echo "dmesg_bad $(dmesg | grep -cE 'cake_check|has backlog|panic')"
	# packets CAKE sent on the bench pipes, from the statistics
	echo "cake_pkts $(sysctl -n $SYSCTL.stats 2>/dev/null |
	    awk '$2 == 1 || $2 == 2 { p += $16 } END { print p + 0 }')"
	;;
params)
	shift
	for kv in "$@"; do
		sysctl -q "$SYSCTL.$kv" >/dev/null || exit 1
	done
	;;
churn)
	end=$(( $(date +%s) + ${2:-30} ))
	i=0
	while [ "$(date +%s)" -lt "$end" ]; do
		# cake -> cake steps reconfigure live instances in place
		case $(( i % 6 )) in
		0) t=cake; d=0 ;; 1) t=cake; d=1 ;; 2) t=fq_codel; d=1 ;;
		3) t=cake; d=2 ;; 4) t=cake; d=2 ;; 5) t=fifo; d=0 ;;
		esac
		sysctl -q $SYSCTL.diffserv=$d >/dev/null
		sysctl -q $SYSCTL.flowmode=$(( i % 8 )) >/dev/null
		[ $(( i % 2 )) -eq 0 ] && bw=50Mbit/s || bw=30Mbit/s
		ipfw -q pipe 1 config bw $bw
		/root/work/lul-sched.sh $t >/dev/null || exit 1
		i=$(( i + 1 ))
		sleep 1
	done
	echo "churn: $i reconfigurations"
	;;
allocfail)
	# the instances must keep their old tables while rebuilds fail, then
	# rebuild once allocations work again
	n() { sysctl -n $SYSCTL.$1; }
	# idle instances are expired: wait for traffic to bring them back,
	# or the failures hit new_sched instead of a rebuild
	i=0
	until [ "$("$0" status | sed -n 's/^sched_backlog //p')" -gt 0 ]; do
		i=$((i + 1))
		[ $i -gt 40 ] && { echo "allocfail: no backlog"; exit 1; }
		sleep 0.5
	done
	r0=$(n rebuilds); f0=$(n rebuild_failures)
	sysctl -q $SYSCTL.fail_alloc_all=1 >/dev/null
	sysctl -q $SYSCTL.diffserv=2 >/dev/null
	/root/work/lul-sched.sh cake >/dev/null || exit 1
	sleep "${2:-8}"
	r1=$(n rebuilds); f1=$(n rebuild_failures)
	b=$("$0" status | sed -n 's/^sched_backlog //p')
	# bits 1 and 2: the first attempt loses its hosts, the second its flows
	sysctl -q $SYSCTL.fail_alloc=6 $SYSCTL.fail_alloc_all=0 >/dev/null
	sleep 3
	echo "held_rebuilds $((r1 - r0)) held_failures $((f1 - f0))" \
	    "held_backlog $b after_wait ${i}" \
	    "rebuilds $(($(n rebuilds) - r1))" \
	    "failures $(($(n rebuild_failures) - f1)) left $(n fail_alloc)"
	;;
vnet)
	D=/usr/local/libexec/cake/dnctl		# a dnctl that knows CAKE
	[ -x $D ] || D=/root/work/bin/ipfw
	secs=${2:-30}
	jail -c name=cva vnet persist path=/ >/dev/null || exit 1
	jail -c name=cvb vnet persist path=/ >/dev/null || exit 1
	ep=$(ifconfig epair create)
	ifconfig $ep vnet cva
	ifconfig ${ep%a}b vnet cvb
	jexec cva ifconfig $ep 10.98.0.1/24 up
	jexec cvb ifconfig ${ep%a}b 10.98.0.2/24 up
	n=7
	for j in cva cvb; do
		jexec $j ipfw -q add 65000 allow ip from any to any
		jexec $j $D pipe $n config bw 20Mbit/s
		jexec $j $D sched $n config pipe $n type cake
		jexec $j $D queue $n config sched $n queue 100
		jexec $j ipfw -q add 100 queue $n ip from any to any out
		n=8
	done
	rm -f /tmp/vnet-*.txt
	end=$(( $(date +%s) + secs ))
	jexec cva ping -q -i 0.005 -s 1200 -t "$secs" 10.98.0.2 >/tmp/vnet-ping.txt 2>&1 &
	for j in host cva cvb; do
		(while [ "$(date +%s)" -lt $end ]; do
			if [ $j = host ]; then sysctl -n $SYSCTL.stats
			else jexec $j sysctl -n $SYSCTL.stats; fi
		done | sed -n 's/^sched \([0-9]*\) .*/\1/p' |	# not the host lines
		    sort -u >/tmp/vnet-$j.txt) &
	done
	i=0
	while [ "$(date +%s)" -lt $end ]; do
		[ $((i % 2)) -eq 0 ] && d=diffserv4 || d=besteffort
		jexec cva $D sched 7 config pipe 7 type cake $d
		if [ $((i % 5)) -eq 4 ]; then
			jexec cvb $D sched 8 delete
			jexec cvb $D sched 8 config pipe 8 type cake
			jexec cvb $D queue 8 config sched 8 queue 100
		fi
		i=$((i + 1))
		sleep 0.5
	done
	wait
	echo "vnet_reconfigurations $i"
	for j in host cva cvb; do
		echo "${j}_pipes $(grep -v '^$' /tmp/vnet-$j.txt | tr '\n' ' ' | sed 's/ $//')"
	done
	echo "vnet_ping $(grep -o '[0-9.]*% packet loss' /tmp/vnet-ping.txt)"
	# removing the jails destroys their dummynet, CAKE state included
	jail -r cva cvb >/dev/null
	ifconfig $ep destroy 2>/dev/null
	echo vnet_done
	;;
v6up)
	sysctl -q net.inet6.ip6.forwarding=1
	ifconfig vtnet2 inet6 fd00:1::1/64 alias
	ifconfig vtnet3 inet6 fd00:2::1/64 alias
	ipfw -q delete 101 111 2>/dev/null
	ipfw -q add 101 queue 1 ip6 from any to fd00:1::/64 out xmit vtnet2
	ipfw -q add 111 queue 2 ip6 from fd00:1::/64 to any out xmit vtnet3
	;;
cpu)
	a=$(sysctl -n kern.cp_time)
	sleep "${2:-10}"
	b=$(sysctl -n kern.cp_time)
	# cp_time: user nice sys intr idle
	echo $a $b | awk '{
		for (i = 1; i <= 5; i++) { d[i] = $(i + 5) - $i; t += d[i] }
		printf "cpu busy %.1f sys %.1f intr %.1f user %.1f\n",
		    100 * (t - d[5]) / t, 100 * d[3] / t, 100 * d[4] / t,
		    100 * (d[1] + d[2]) / t
	}'
	;;
prof)
	kldstat -q -m dtraceall || kldload dtraceall
	d=$(mktemp -t prof)
	cat >"$d" <<EOD
fbt:dummynet:${2}_enqueue:entry { self->e = vtimestamp; }
fbt:dummynet:${2}_enqueue:return /self->e/ {
	@ec = count(); @ea = avg(vtimestamp - self->e);
	@em = max(vtimestamp - self->e); self->e = 0;
}
fbt:dummynet:${2}_dequeue:entry { self->d = vtimestamp; }
fbt:dummynet:${2}_dequeue:return /self->d/ {
	@dc = count(); @da = avg(vtimestamp - self->d);
	@dm = max(vtimestamp - self->d); self->d = 0;
}
tick-${3:-10}s { exit(0); }
END {
	printa("prof enqueue calls %@d", @ec); printa(" avg %@d", @ea);
	printa(" max %@d\n", @em);
	printa("prof dequeue calls %@d", @dc); printa(" avg %@d", @da);
	printa(" max %@d\n", @dm);
}
EOD
	# the OPNsense kernel has no CTF, which the D libraries need
	dtrace -x nolibs -q -s "$d" | grep '^prof' | tr -s ' '
	rm -f "$d"
	;;
*)
	echo "usage: $0 status|params|churn|v6up|cpu|prof" >&2
	exit 1
	;;
esac
