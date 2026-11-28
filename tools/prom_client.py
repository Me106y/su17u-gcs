#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prometheus 地面站最小客户端（asyncio 版），演示 连接→收遥测→发控制→触发脚本。

用法:
    python prom_client.py --ip 192.168.1.88
    python prom_client.py --ip 192.168.1.88 --script "roslaunch su17_experiment mid360_ego.launch"
    python prom_client.py --ip 192.168.1.88 --goal 3.0 2.0 1.5     # MSG 255（旧固件才有效）
    python prom_client.py --ip 192.168.1.88 --xyz 2.0 1.0 1.5      # MSG 108 XYZ_POS

端口约定（机载端为服务端）:
    55555/tcp  地面站 -> 机载   每条消息一次短连接
    55556/tcp  机载 -> 地面站   心跳，每条消息一次短连接（地面端必须 listen，否则约 5s 后机载自动降落）
    8889/udp   机载 -> 地面站   UAVState/TextInfo/UAVControlState/UAVCommand（10Hz 左右）

说明：机载端每收到一条 TCP 消息就 close(recv_sock)，且一次只 decode 一帧，
      因此本客户端每条消息都新建连接（不要复用一个连接连续写多帧）。
"""
import argparse
import asyncio
import json
import socket
import struct
import sys

import prom_protocol as P

UAV_ID = 1
ROBOT_ID = 1


class PromClient:
    def __init__(self, ip, uav_id=1, robot_id=1):
        self.ip = ip
        self.uav_id = uav_id
        self.robot_id = robot_id
        self.telemetry = {}
        self.last_hb = 0

    # ---------------- 发送（短连接）
    async def send(self, msg_id, payload):
        frame = P.encode(msg_id, payload, self.robot_id)
        reader, writer = await asyncio.open_connection(self.ip, 55555)
        try:
            writer.write(frame)
            await writer.drain()
            writer.close()                       # 机载端 recv 到 0 / 超时后才 decode
            try:
                await writer.wait_closed()
            except Exception:
                pass
        finally:
            pass
        return len(frame)

    # ---------------- 收：心跳 (55556/tcp，每条消息一条连接)
    async def heartbeat_server(self):
        async def handle(reader, writer):
            try:
                buf = await asyncio.wait_for(reader.read(65536), timeout=5)
            except Exception:
                buf = b""
            finally:
                writer.close()
            if not buf:
                return
            try:
                mid, sid, pl = P.decode(buf)
            except P.ProtocolError as e:
                print("[hb] bad frame:", e)
                return
            if mid == P.MsgId.HEARTBEAT:
                self.last_hb = pl.get("count", 0)
                msg = pl.get("message", "")
                parts = [x for x in msg.split(",") if x]
                print("[hb] count=%s  %s" % (self.last_hb, ",".join(parts[:3])))
        srv = await asyncio.start_server(handle, "0.0.0.0", 55556)
        async with srv:
            await srv.serve_forever()

    # ---------------- 收：UDP 遥测 (8889)
    async def udp_loop(self):
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", 8889))
            mreq = struct.pack("4s4s", socket.inet_aton("224.0.0.88"),
                               socket.inet_aton("0.0.0.0"))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            print("[udp] joined 224.0.0.88:8889")
        except OSError as e:
            print("[udp] bind/join warn:", e)
            sock.bind(("0.0.0.0", 8889))
        sock.setblocking(False)

        while True:
            data, _ = await loop.sock_recvfrom(sock, 1048576)
            try:
                mid, sid, pl = P.decode(data)
            except P.ProtocolError as e:
                print("[udp] bad frame:", e)
                continue
            self.telemetry[mid] = pl
            if mid == P.MsgId.UAVSTATE:
                print("[state] t=%s.%s pos=%s vel=%s att=%s mode=%s armed=%s batt=%.2f loc=%s"
                      % (pl.get("secs"), pl.get("nsecs"),
                         [round(v, 2) for v in pl.get("position", [])],
                         [round(v, 2) for v in pl.get("velocity", [])],
                         [round(v, 2) for v in pl.get("attitude", [])],
                         pl.get("mode"), pl.get("armed"),
                         pl.get("battery_percetage", 0.0), pl.get("location_source")))
            elif mid == P.MsgId.UAVCONTROLSTATE:
                print("[ctl ] control_state=%s pos_controller=%s failsafe=%s"
                      % (pl.get("control_state"), pl.get("pos_controller"), pl.get("failsafe")))
            elif mid == P.MsgId.TEXTINFO:
                print("[text] type=%s %s" % (pl.get("MessageType"), pl.get("Message")))

    # ---------------- 业务动作
    async def connect_uav(self):
        """模式切换=1(UAVBASIC)+create。机载端收到后才创建 UAVBasic、开心跳、回传参数表。"""
        n = await self.send(P.MsgId.MODESELECTION,
                            P.p_mode_selection(mode=1, select_id=[self.uav_id]))
        print("[tx ] MODESELECTION mode=1 selectId=[%d] (%d B)" % (self.uav_id, n))

    async def arm_and_offboard(self, arm=True):
        await self.send(P.MsgId.UAVSETUP, P.p_uav_setup(0, arming=arm))
        await self.send(P.MsgId.UAVSETUP, P.p_uav_setup(1, px4_mode="OFFBOARD"))

    async def enter_command_control(self):
        # 必须已解锁（uav_controller.cpp:1095 要求 uav_state.armed）
        await self.send(P.MsgId.UAVSETUP, P.p_uav_setup(3, control_state="COMMAND_CONTROL"))

    async def goto_xyz(self, x, y, z, yaw=0.0):
        pl = P.p_uav_command(agent_cmd=4, move_mode=0, pos=(x, y, z), yaw=yaw)
        n = await self.send(P.MsgId.UAVCOMMAND, pl)
        print("[tx ] UAVCOMMAND XYZ_POS (%.2f,%.2f,%.2f) yaw=%.2f (%d B)" % (x, y, z, yaw, n))

    async def send_goal(self, x, y, z, yaw=0.0):
        """MSG 255 Goal = 2D Nav Goal。当前 main 分支机载端为空实现；旧固件会转成
        geometry_msgs/PoseStamped 发到 /uav<id>/prometheus/motion_planning/goal。"""
        qz, qw = __import__("math").sin(yaw / 2), __import__("math").cos(yaw / 2)
        n = await self.send(P.MsgId.GOAL, P.p_goal(x, y, z, qz=qz, qw=qw))
        print("[tx ] GOAL (%.2f,%.2f,%.2f) yaw=%.2f (%d B)" % (x, y, z, yaw, n))

    async def run_script(self, cmd):
        """功能脚本 = CUSTOMMODE(8) + cmd 字符串。
        机载: modeSwitch->createMode->UAVBasic::loadCmdPub -> StartScript(/uav1/prometheus/load_cmd)
              -> switch_location_source 节点 system(cmd) 执行。"""
        n = await self.send(P.MsgId.MODESELECTION,
                            P.p_mode_selection(mode=8, select_id=[self.uav_id], cmd=cmd))
        print("[tx ] MODESELECTION mode=8 cmd=%r (%d B)" % (cmd, n))

    async def load_param_table(self):
        """请求参数表：param_module=5(SEARCH) + 关键字，结果以 110 消息从 UDP 回传。"""
        await self.send(P.MsgId.PARAMSETTINGS,
                        {"param_module": 5, "params_num": 1,
                         "params[0].type": 5,
                         "params[0].param_name": "/communication_bridge/load_functional_script/btn",
                         "params[0].param_value": ""})


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default="192.168.1.88")
    ap.add_argument("--uav-id", type=int, default=1)
    ap.add_argument("--xyz", nargs=3, type=float, metavar=("X", "Y", "Z"))
    ap.add_argument("--goal", nargs=3, type=float, metavar=("X", "Y", "Z"))
    ap.add_argument("--script", type=str)
    ap.add_argument("--arm", action="store_true")
    ap.add_argument("--listen-only", action="store_true")
    a = ap.parse_args()

    c = PromClient(a.ip, a.uav_id, ROBOT_ID)
    tasks = [asyncio.create_task(c.heartbeat_server()),
             asyncio.create_task(c.udp_loop())]
    await asyncio.sleep(0.5)

    if not a.listen_only:
        await c.connect_uav()          # 握手：必须最先发
        await asyncio.sleep(0.3)
        await c.load_param_table()     # 拉功能脚本按钮表/参数
        if a.arm:
            await c.arm_and_offboard(True)
            await asyncio.sleep(1.0)
            await c.enter_command_control()
            await asyncio.sleep(0.5)
        if a.xyz:
            await c.goto_xyz(*a.xyz)
        if a.script:
            await c.run_script(a.script)
        if a.goal:
            await c.send_goal(*a.goal)

    print("watching telemetry, Ctrl-C to quit ...")
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("bye")
