#!/bin/sh
# Packet-level egress check for the W4 spike (runs inside w4spike/cc-hrk-egress).
# tcpdump captures every packet on every interface while egress_probe.py
# imports headroom, warms Kompress and compresses a mixed request twice.
# Prints the probe's JSON, then every non-loopback packet seen.
#   docker run --rm --cap-add NET_RAW --cap-add NET_ADMIN -v <this dir>:/spike:ro \
#     w4spike/cc-hrk-egress sh /spike/run_egress_docker.sh
tcpdump -i any -nn -U -w /tmp/cap.pcap 2>/dev/null &
TP=$!
sleep 2
python -I /spike/egress_probe.py --preload 2>/tmp/stderr.txt
sleep 2
kill $TP; sleep 1
echo "--- stderr (last 5 lines)"; tail -5 /tmp/stderr.txt
echo "--- non-loopback TCP/UDP packets:"
tcpdump -nn -r /tmp/cap.pcap '(tcp or udp) and not host 127.0.0.1 and not host ::1' 2>/dev/null | head -40
echo "--- total non-loopback TCP/UDP packets: $(tcpdump -nn -r /tmp/cap.pcap '(tcp or udp) and not host 127.0.0.1 and not host ::1' 2>/dev/null | wc -l)"
