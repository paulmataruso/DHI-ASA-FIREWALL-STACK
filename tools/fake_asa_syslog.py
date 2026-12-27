#!/usr/bin/env python3
"""
Send synthetic Cisco ASA syslog messages to the Vector collector, so the
log pipeline can be built & tested before the real ASA is pointed at it.

Usage:
  python3 fake_asa_syslog.py --host 127.0.0.1 --port 5514 --count 300
  python3 fake_asa_syslog.py --rate 20          # continuous, 20 msgs/sec
"""
import argparse
import random
import socket
import time
from datetime import datetime

HOST_NAME = "ciscoasa"


def rip():
    return f"{random.randint(1,223)}.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,254)}"


def pub():
    return f"140.235.{random.choice([236,237])}.{random.randint(1,254)}"


# (severity, msgid, text-template) — weighted by how often they appear
TEMPLATES = [
    (6, "302013", lambda: f"Built outbound TCP connection 123 for lan-outside:{rip()}/{random.randint(1024,65000)} ({rip()}/{random.randint(1024,65000)}) to lan-inside:{pub()}/443 ({pub()}/443)"),
    (6, "302014", lambda: f"Teardown TCP connection 123 for lan-outside:{rip()}/{random.randint(1024,65000)} to lan-inside:{pub()}/443 duration 0:01:23 bytes {random.randint(200,5000000)} TCP FINs"),
    (6, "302015", lambda: f"Built outbound UDP connection 456 for lan-outside:{rip()}/{random.randint(1024,65000)} to lan-inside:{pub()}/53 ({pub()}/53)"),
    (6, "302016", lambda: f"Teardown UDP connection 456 for lan-outside:{rip()}/53 to lan-inside:{pub()}/53 duration 0:00:30 bytes {random.randint(100,9000)}"),
    (4, "106023", lambda: f"Deny tcp src lan-outside:{rip()}/{random.randint(1024,65000)} dst lan-inside:{pub()}/{random.choice([23,3389,445,1433,22])} by access-group \"ACL_LAN_OUT_IN\""),
    (4, "106023", lambda: f"Deny tcp src dmz-outside:{rip()}/{random.randint(1024,65000)} dst dmz-inside:{pub()}/{random.choice([25,110,8080])} by access-group \"ACL_DMZ_OUT_IN\""),
    (6, "106100", lambda: f"access-list ACL_LAN_OUT_IN permitted tcp lan-outside/{rip()}({random.randint(1024,65000)}) -> lan-inside/{pub()}(443) hit-cnt 1"),
    (3, "313001", lambda: f"Denied ICMP type=8, code=0 from {rip()} on interface lan-outside"),
    (4, "733100", lambda: f"Object drop rate 1 exceeded. Current burst rate is {random.randint(1,50)} per second, max configured rate is 10"),
    (5, "111008", lambda: "User 'paulmataruso' executed the 'write memory' command."),
    (6, "605005", lambda: f"Login permitted from {rip()}/{random.randint(1024,65000)} to management:192.168.99.100/ssh for user \"paulmataruso\""),
    (6, "302020", lambda: f"Built inbound ICMP connection for faddr {rip()}/0 gaddr {pub()}/0 laddr {pub()}/0"),
    (6, "713120", lambda: f"Group {rip()} IP {rip()} PHASE 2 COMPLETED on tunnel to 140.235.236.97"),
    (2, "199010", lambda: "Signature 2000 0 Echo Reply exceeded threshold"),
]

WEIGHTS = [25, 25, 10, 10, 8, 5, 6, 4, 2, 1, 1, 2, 1, 1]


def make_msg():
    sev, msgid, fn = random.choices(TEMPLATES, weights=WEIGHTS, k=1)[0]
    pri = 20 * 8 + sev  # facility local4 (20)
    ts = datetime.now().strftime("%b %d %Y %H:%M:%S")
    return f"<{pri}>{ts} {HOST_NAME} : %ASA-{sev}-{msgid}: {fn()}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5514)
    ap.add_argument("--count", type=int, default=0, help="number to send then stop (0 = continuous)")
    ap.add_argument("--rate", type=float, default=50.0, help="messages per second")
    args = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    delay = 1.0 / args.rate if args.rate > 0 else 0
    sent = 0
    try:
        while True:
            sock.sendto(make_msg().encode(), (args.host, args.port))
            sent += 1
            if args.count and sent >= args.count:
                break
            if delay:
                time.sleep(delay)
    except KeyboardInterrupt:
        pass
    print(f"sent {sent} messages to {args.host}:{args.port}")


if __name__ == "__main__":
    main()
