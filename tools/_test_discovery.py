import sys
sys.path.insert(0, ".")
from app.core import drone_discovery as dd
print("local ips:", dd.local_ipv4s())
print("subnets  :", dd.subnets_from_ips(dd.local_ipv4s()))
print("tcp self :", dd.tcp_open("127.0.0.1", 1234, 0.5))
found = dd.discover_rtsp_host(force=True, timeout_total=6)
print("discovered:", found)
