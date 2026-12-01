#!/usr/bin/env python3
# Paced UDP for test/subtick-park.sh (debt): one datagram every INTERVAL seconds,
# and a receiver that counts them and reports the delivered rate.
import socket, sys, time
# udppace.py send HOST PORT INTERVAL_S SECS SIZE | recv PORT SECS
if sys.argv[1] == 'send':
    h, p, iv, secs, size = sys.argv[2], int(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5]), int(sys.argv[6])
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); d = b'x' * size; n = 0
    t0 = time.monotonic(); nxt = t0
    while nxt - t0 < secs:
        s.sendto(d, (h, p)); n += 1; nxt += iv
        w = nxt - time.monotonic()
        if w > 0: time.sleep(w)
    print('sent', n)
else:
    p, secs = int(sys.argv[2]), float(sys.argv[3])
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('0.0.0.0', p)); s.settimeout(1.0)
    n = b = 0; first = last = None; end = time.monotonic() + secs
    while time.monotonic() < end:
        try: x = s.recv(65535)
        except socket.timeout: continue
        t = time.monotonic(); first = first or t; last = t; n += 1; b += len(x)
    rate = (b * 8 / (last - first) / 1e6) if n > 1 else 0
    print('recv %d pkts %.3f Mbit/s' % (n, rate))
