#!/bin/sh
# Parking the idle tick (patch 0014, SUBTICK.md) on the bench, with a
# dummynet_st.ko that has it (KO, on the router; CAKE_DEBUG or not):
#
#   idle     no traffic for 10 s, tick_park 1 then 0: cpu0's timer
#            interrupts must stay well below kern.hz parked and come back
#            to about kern.hz unparked
#   sparse   a ping through CAKE at 10 and 100 per second, release_us 250:
#            the tick must stay parked (few tick_wakes), as a packet on an
#            idle pipe is released by dn_fine, not the tick
#   restart  at release_us 250 and at the tick (0: the tick is the
#            release, so packets must wake it): parked through 5 s of idle
#            (cpu0's timer well below kern.hz), then a greedy download must
#            get 45 of the 50 Mbit/s and a ping under it must lose nothing
#   tickdiff the tick parks, 6 s of pings at 10/s reach dummynet without
#            waking it (release_us 250), then a download wakes it: tick_diff,
#            dummynet's count of late ticks, must gain under 200 (it gained
#            every parked tick before 0014 resynced on a wake)
#   clock    dummynet's clock (curr_time, which RED's idle time reads)
#            keeps time while the tick is parked: 6 s of pings at 10/s that
#            do not wake it must move it by 85-105% of the wall time in
#            ticks (before the fix it moved at the first packet only)
#   debt     (patch 0015) pipes at 1 Mbit/s, paced 1400-byte UDP
#            (udppace.py; ping paces itself) every 20 and 12 ms (each after
#            the last is paid for: all delivered), 10 ms (each finds the last
#            one's debt), 8 and 4 ms (more than the pipe takes: delivered at
#            0.9-1.05 Mbit/s), release_idle_debt 1 and 0: the counts within
#            3% of each other
#   ab       a ping under a greedy download, tick_park 1 and 0, release_us
#            250: the medians must be within 0.5 ms of each other
#
# Each must leave CAKE's check_errors at 0 (CAKE_DEBUG) and dmesg free of
# panics and cake_check lines.
#
# SCHED=fq_codel runs them on FQ-CoDel instead of CAKE (lul-sched.sh).
#
#   KO=/root/park/debug/dummynet_st.ko [TESTS='idle restart'] [SCHED=fq_codel] \
#       test/subtick-park.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
. "${HERE}/bench.sh"
KO=${KO:?KO: a dummynet_st.ko with tick_park, on the router}
TESTS=${TESTS:-idle sparse restart tickdiff clock debt ab}
SCHED=${SCHED:-cake}
DN=net.inet.ip.dummynet
fails=0

want() { case " ${TESTS} " in *" $1 "*) return 0 ;; esac; return 1; }
result() { # name ok detail
	if [ "$2" = 1 ]; then echo "PASS  $1  $3"; else echo "FAIL  $1  $3"; fails=$((fails + 1)); fi
}
setup() {
	opn "cd /root/work && DOWN=50Mbit/s UP=10Mbit/s ./lul-setup.sh &&
	    /root/work/lul-sched.sh ${SCHED} >/dev/null" 60 | grep lul-setup
}
bad() { opn 'dmesg | grep -ci -e panic -e cake_check -e witness -e lock.order'; }
errs() { opn "sysctl -n $DN.cake.check_errors 2>/dev/null || echo 0"; }
downrate() { # seconds -> Mbit/s of a greedy download through the pipes
	cli "sudo ip netns exec cli netperf -H 10.10.2.2 -t TCP_MAERTS -l ${1:-5} -P 0 -- -o THROUGHPUT" |
	    awk '{ printf "%d", $1 }'
}
# ping from the cli netns to srv: COUNT INTERVAL [SIZE] -> "median_ms loss%"
pingstat() {
	cli "sudo ip netns exec cli ping -n -c $1 -i $2 -s ${3:-56} 10.10.2.2" 2>/dev/null > /tmp/park-pingstat.$$
	med=$(sed -n 's/.*time=\([0-9.]*\).*/\1/p' /tmp/park-pingstat.$$ | sort -n |
	    awk '{ v[NR] = $1 } END { printf "%.2f", NR ? v[int(NR / 2) + 1] : -1 }')
	loss=$(grep -o '[0-9.]*% packet loss' /tmp/park-pingstat.$$ | cut -d' ' -f1)
	rm -f /tmp/park-pingstat.$$
	echo "$med $loss"
}
# cpu0's timer interrupts per second over SECONDS, and tick_parks/wakes deltas
timers() {
	opn "vmstat -i | awk '/cpu0:timer/ { print \$2 }' > /tmp/pk0
	p0=\$(sysctl -n $DN.tick_parks); w0=\$(sysctl -n $DN.tick_wakes)
	sleep $1
	t1=\$(vmstat -i | awk '/cpu0:timer/ { print \$2 }')
	echo \$(( (t1 - \$(cat /tmp/pk0)) / $1 )) \$(( \$(sysctl -n $DN.tick_parks) - p0 )) \$(( \$(sysctl -n $DN.tick_wakes) - w0 ))" 60
}

opn "sh /root/work/subtick-swap.sh fork $KO" 120
setup
opn "sysctl -n $DN.tick_park >/dev/null" || { echo "no $DN.tick_park: not a tick-park build"; exit 1; }
HZ=$(opn 'sysctl -n kern.hz')
base=$(bad)
types=$(opn "ipfw sched show" | awk '$1 == "sched" && $2 < 65536 { print tolower($4) }' | sort -u | tr '\n' ' ')
echo "kern.hz $HZ, schedulers: $types"
[ "$types" = "$SCHED " ] || { echo "the pipes do not run $SCHED"; exit 1; }

if want idle; then
	echo "== idle"
	opn "sysctl -q $DN.release_us=250 $DN.tick_park=1" >/dev/null; sleep 3
	set -- $(timers 10); on=$1 onp=$2
	opn "sysctl -q $DN.tick_park=0" >/dev/null; sleep 2
	set -- $(timers 10); off=$1
	opn "sysctl -q $DN.tick_park=1" >/dev/null
	[ "$on" -lt $((HZ / 4)) ] && [ "$off" -gt $((HZ * 8 / 10)) ] && ok=1 || ok=0
	result idle $ok "cpu0 timer ${on}/s parked, ${off}/s unparked (kern.hz $HZ)"
fi

if want sparse; then
	echo "== sparse"
	opn "sysctl -q $DN.release_us=250 $DN.tick_park=1" >/dev/null; sleep 3
	d=""; ok=1
	for iv in 0.1 0.01; do
		n=$(awk -v i=$iv 'BEGIN { printf "%d", 10 / i }')
		cli "sudo ip netns exec cli ping -n -q -c $n -i $iv 10.10.2.2 >/tmp/park-ping.txt 2>&1 &"
		set -- $(timers 10)
		loss=$(cli "for i in 1 2 3 4 5 6 7 8 9 10; do grep -q 'packet loss' /tmp/park-ping.txt && break; sleep 1; done; grep -o '[0-9.]*% packet loss' /tmp/park-ping.txt")
		pps=$(awk -v i=$iv 'BEGIN { printf "%d", 1 / i }')
		d="$d ${pps}/s ping: cpu0 timer $1/s, wakes $3, $loss;"
		# each ping and its reply may wake the tick at most once a packet
		[ "$1" -lt $((HZ / 4 + 2 * pps)) ] && [ "$3" -le $((20 * pps)) ] || ok=0
		case "$loss" in 0.0%*|0%*) ;; *) ok=0 ;; esac
	done
	result sparse $ok "$d"
fi

if want restart; then
	echo "== restart"
	d=""; ok=1
	for r in 250 0; do
		opn "sysctl -q $DN.release_us=$r $DN.tick_park=1" >/dev/null; sleep 1
		set -- $(timers 5); idle=$1
		cli "sudo ip netns exec cli ping -n -q -c 40 -i 0.1 10.10.2.2 >/tmp/park-ping.txt 2>&1 &"
		m=$(downrate 5)
		loss=$(cli "for i in 1 2 3 4 5 6 7 8 9 10; do grep -q 'packet loss' /tmp/park-ping.txt && break; sleep 1; done; grep -o '[0-9.]*% packet loss' /tmp/park-ping.txt")
		d="$d release_us $r: cpu0 timer ${idle}/s idle (parked), then ${m} Mbit/s, ping $loss;"
		[ "$idle" -lt $((HZ / 4)) ] && [ "${m:-0}" -ge 45 ] || ok=0
		case "$loss" in 0.0%*|0%*) ;; *) ok=0 ;; esac
	done
	opn "sysctl -q $DN.release_us=250" >/dev/null
	result restart $ok "$d"
fi

if want tickdiff; then
	echo "== tickdiff"
	opn "sysctl -q $DN.release_us=250 $DN.tick_park=1" >/dev/null; sleep 3
	t0=$(opn "sysctl -n $DN.tick_diff")
	cli "sudo ip netns exec cli ping -n -q -c 60 -i 0.1 10.10.2.2 >/dev/null 2>&1"
	m=$(downrate 3)
	sleep 2
	t1=$(opn "sysctl -n $DN.tick_diff")
	[ $((t1 - t0)) -lt 200 ] && [ "${m:-0}" -ge 45 ] && ok=1 || ok=0
	result tickdiff $ok "tick_diff +$((t1 - t0)) over ~13 s (parked, pings, download ${m} Mbit/s)"
fi

if want clock; then
	echo "== clock"
	opn "sysctl -q $DN.release_us=250 $DN.tick_park=1" >/dev/null; sleep 3
	# one packet first: a parked clock is only brought up to date by one
	cli "sudo ip netns exec cli ping -n -q -c 1 10.10.2.2 >/dev/null 2>&1"
	set -- $(opn "sysctl -n $DN.curr_time $DN.tick_wakes")
	c0=$1 w0=$2 s0=$(date +%s.%N)
	cli "sudo ip netns exec cli ping -n -q -c 60 -i 0.1 10.10.2.2 >/dev/null 2>&1"
	set -- $(opn "sysctl -n $DN.curr_time $DN.tick_wakes")
	c1=$1 w1=$2 s1=$(date +%s.%N)
	want=$(awk -v a="$s0" -v b="$s1" -v h="$HZ" 'BEGIN { printf "%d", (b - a) * h }')
	got=$((c1 - c0))
	ok=$(awk -v g=$got -v w=$want -v k=$((w1 - w0)) 'BEGIN { print (g > w * 0.85 && g < w * 1.05 && k <= 5) ? 1 : 0 }')
	result clock "$ok" "curr_time +$got over ~$want ticks of wall time with the tick parked (wakes +$((w1 - w0)), pings at 10/s)"
fi

if want debt; then
	echo "== debt"
	if ! opn "sysctl -n $DN.release_idle_debt" >/dev/null 2>&1; then
		result debt 0 "no $DN.release_idle_debt: not built with patch 0015"
	else
	# shellcheck disable=SC2086
	scp -q $_BENCH_CLI_SSH "${HERE}/udppace.py" "${CLI}:/tmp/udppace.py"
	opn "cd /root/work && DOWN=1Mbit/s UP=1Mbit/s ./lul-setup.sh &&
	    /root/work/lul-sched.sh ${SCHED} >/dev/null" 60 | grep lul-setup
	opn "sysctl -q $DN.release_us=250" >/dev/null
	d=""; ok=1
	# a 1400-byte datagram takes 11.4 ms at 1 Mbit/s with headers
	for iv in 0.02 0.012 0.010 0.008 0.004; do
		r=""
		for v in 1 0 1 0; do
			opn "sysctl -q $DN.release_idle_debt=$v" >/dev/null; sleep 1
			x=$(cli "sudo ip netns exec srv python3 /tmp/udppace.py recv 5301 9 >/tmp/udppace.txt & R=\$!; sleep 0.5;
			    sudo ip netns exec cli python3 /tmp/udppace.py send 10.10.2.2 5301 $iv 6 1400; wait \$R; cat /tmp/udppace.txt" |
			    awk '/^sent/ { s = $2 } /^recv/ { printf "%d/%d/%.3f", $2, s, $4 }')
			r="$r $v:$x"
		done
		d="$d ${iv}s:$r;"
		ok1=$(echo "$r" | awk -v iv=$iv '{ for (i = 1; i <= NF; i++) { split($i, a, ":"); split(a[2], b, "/"); g[a[1]] += b[1]; s[a[1]] += b[2]; m[a[1]] += b[3]; n[a[1]]++ }
		    ok = 1
		    if (g[1] < g[0] * 0.97 || g[0] < g[1] * 0.97) ok = 0
		    if (iv >= 0.012 && (g[1] != s[1] || g[0] != s[0])) ok = 0
		    if (iv <= 0.010 && (m[1] / n[1] > 1.05 || m[1] / n[1] < 0.9 || m[0] / n[0] > 1.05)) ok = 0
		    print ok }')
		[ "$ok1" = 1 ] || ok=0
	done
	opn "sysctl -q $DN.release_idle_debt=1" >/dev/null
	setup >/dev/null
	result debt $ok "interval: debt:received/sent/Mbit_s each run;$d"
	fi
fi

if want ab; then
	echo "== ab"
	d=""; meds=""
	for p in 1 0 1 0; do
		opn "sysctl -q $DN.release_us=250 $DN.tick_park=$p" >/dev/null; sleep 2
		cli "sudo ip netns exec cli netperf -H 10.10.2.2 -t TCP_MAERTS -l 12 -P 0 >/dev/null 2>&1 &"
		sleep 2
		set -- $(pingstat 80 0.1)
		d="$d park $p: median $1 ms, loss $2;"
		meds="$meds $p:$1"
		sleep 2
	done
	opn "sysctl -q $DN.tick_park=1" >/dev/null
	ok=$(echo "$meds" | awk '{ for (i = 1; i <= NF; i++) { split($i, a, ":"); s[a[1]] += a[2]; n[a[1]]++ } d = s[1] / n[1] - s[0] / n[0]; print (d < 0.5 && d > -0.5) ? 1 : 0 }')
	result ab "$ok" "$d"
fi

e=$(errs); b=$(bad)
[ "$e" = 0 ] && [ "$b" = "$base" ] && ok=1 || ok=0
result clean $ok "check_errors $e, dmesg findings $b (before $base)"
echo
[ $fails = 0 ] && echo "all tests passed" || echo "$fails test(s) failed"
exit $fails
