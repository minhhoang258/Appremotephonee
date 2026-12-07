# -*- coding: utf-8 -*-
# GameLink Pro v2.1 — PC Gaming Receiver & Controller
# - Compatible with Python 3.8+ (including Embeddable/Portable Python, NO pip, NO tkinter)
# - ZERO ADB, ZERO USB Drivers, ZERO Windows Admin rights!
# - Hardware GPU H.264 decoding in Edge/Chrome (WebCodecs VideoDecoder)
# - C-speed WebSocket frame unmasking (<0.1ms per 100KB frame)
# - Built-in 1-click Cloudflare Quick Tunnel + Live Rotation + Keymapper

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional, Set

APP_VERSION = "2.1"
PORT = 8766
BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
CLOUDFLARED_EXE = BIN_DIR / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")
PIN_FILE = BASE_DIR / "pin.txt"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def fast_unmask(data: bytes, mask_key: bytes) -> bytes:
    """C-speed XOR unmasking using Python big-int (~0.05ms for 100KB H.264 frames)."""
    n = len(data)
    if n == 0:
        return b""
    full_mask = (mask_key * ((n // 4) + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(full_mask, "big")).to_bytes(n, "big")


def get_or_create_pin() -> str:
    if PIN_FILE.exists():
        val = re.sub(r"\D", "", PIN_FILE.read_text(encoding="utf-8", errors="ignore"))
        if len(val) == 6:
            return val
    pin = f"{random.randint(100000, 999999)}"
    try:
        PIN_FILE.write_text(pin, encoding="utf-8")
    except Exception:
        pass
    return pin


def get_local_ips():
    ips = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip not in ips and not ip.startswith("127."):
            ips.insert(0, ip)
    except Exception:
        pass
    return ips or ["127.0.0.1"]


class WebSocketConn:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.closed = False
        self._write_lock = asyncio.Lock()

    async def recv_frame(self):
        fragments = bytearray()
        frag_opcode = None
        while True:
            try:
                hdr = await self.reader.readexactly(2)
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                return None, None

            b1, b2 = hdr[0], hdr[1]
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F

            try:
                if length == 126:
                    length = struct.unpack("!H", await self.reader.readexactly(2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", await self.reader.readexactly(8))[0]

                mask_key = await self.reader.readexactly(4) if masked else None
                raw_payload = await self.reader.readexactly(length) if length > 0 else b""
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                return None, None

            payload = fast_unmask(raw_payload, mask_key) if (masked and mask_key and length > 0) else raw_payload

            if opcode == 0x8:  # Close
                await self.close()
                return None, None
            elif opcode == 0x9:  # Ping
                await self.send_raw(0xA, payload)
                continue
            elif opcode == 0xA:  # Pong
                continue
            elif opcode in (0x1, 0x2):
                if fin and frag_opcode is None:
                    return opcode, payload
                frag_opcode = opcode
                fragments.extend(payload)
            elif opcode == 0x0:  # Continuation
                fragments.extend(payload)
                if fin and frag_opcode is not None:
                    res = (frag_opcode, bytes(fragments))
                    fragments.clear()
                    frag_opcode = None
                    return res

    async def send_raw(self, opcode: int, data: bytes):
        if self.closed:
            return
        n = len(data)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(n)
        elif n < 65536:
            header.append(126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", n))
        try:
            async with self._write_lock:
                self.writer.write(header)
                self.writer.write(data)
                await self.writer.drain()
        except Exception:
            self.closed = True

    async def send_text(self, text: str):
        await self.send_raw(0x1, text.encode("utf-8"))

    async def send_binary(self, data: bytes):
        await self.send_raw(0x2, data)

    async def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.close()
        except Exception:
            pass


class TunnelManager:
    def __init__(self):
        self.proc = None
        self.url = ""
        self.status = "Chưa bật (Dùng mạng LAN/USB nếu cùng mạng)"
        self.busy = False

    def start(self, port: int):
        if self.busy:
            return
        if self.proc and self.proc.poll() is None:
            return
        self.busy = True
        self.url = ""
        threading.Thread(target=self._worker, args=(port,), daemon=True).start()

    def _worker(self, port: int):
        try:
            if not CLOUDFLARED_EXE.exists():
                self.status = "Đang tải cloudflared portable (~30MB, không cần Admin)..."
                BIN_DIR.mkdir(parents=True, exist_ok=True)
                dl_url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
                req = urllib.request.Request(dl_url, headers={"User-Agent": "GameLinkPro/2.0"})
                tmp = CLOUDFLARED_EXE.with_suffix(".tmp")
                with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(131072)
                        if not chunk:
                            break
                        f.write(chunk)
                tmp.replace(CLOUDFLARED_EXE)

            self.status = "Đang mở đường hầm Cloudflare Tunnel..."
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            self.proc = subprocess.Popen(
                [str(CLOUDFLARED_EXE), "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=flags,
            )
            url_re = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
            for line in self.proc.stdout:
                m = url_re.search(line)
                if m:
                    self.url = m.group(0)
                    self.status = "Tunnel đang hoạt động!"
                    self.busy = False
            if not self.url:
                self.status = "Tunnel đã dừng."
        except Exception as e:
            self.status = f"Lỗi Tunnel: {e}"
        finally:
            self.busy = False

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None
        self.url = ""
        self.status = "Đã tắt Tunnel."


PIN_CODE = get_or_create_pin()
tunnel = TunnelManager()
phone_ws: Optional[WebSocketConn] = None
pc_clients: Set[WebSocketConn] = set()
last_meta_json: Optional[str] = None
last_config_packet: Optional[bytes] = None


async def broadcast_pc_text(text: str):
    dead = []
    for ws in list(pc_clients):
        if ws.closed:
            dead.append(ws)
        else:
            await ws.send_text(text)
    for ws in dead:
        pc_clients.discard(ws)


async def broadcast_pc_binary(data: bytes):
    dead = []
    for ws in list(pc_clients):
        if ws.closed:
            dead.append(ws)
        else:
            await ws.send_binary(data)
    for ws in dead:
        pc_clients.discard(ws)


def build_info_payload():
    ips = get_local_ips()
    return {
        "version": APP_VERSION,
        "pin": PIN_CODE,
        "port": PORT,
        "local_urls": [f"{ip}:{PORT}" for ip in ips],
        "phone_connected": phone_ws is not None and not phone_ws.closed,
        "tunnel_url": tunnel.url,
        "tunnel_status": tunnel.status,
        "tunnel_busy": tunnel.busy,
    }


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>GameLink Pro v2.1 — PC Gaming Controller (Zero-ADB)</title>
<style>
  :root {
    --bg: #0b0e17;
    --panel: #141927;
    --input: #1e2538;
    --border: #2a3450;
    --text: #eef2ff;
    --muted: #94a3b8;
    --accent: #3b82f6;
    --green: #10b981;
    --purple: #8b5cf6;
    --red: #ef4444;
    --amber: #f59e0b;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: 'Segoe UI', system-ui, sans-serif; user-select: none; }
  body { background: var(--bg); color: var(--text); height: 100vh; display: flex; overflow: hidden; }

  .sidebar {
    width: 315px; min-width: 315px; background: var(--panel); border-right: 1px solid var(--border);
    display: flex; flex-direction: column; gap: 10px; padding: 14px; overflow-y: auto;
  }
  .brand { display: flex; justify-content: space-between; align-items: center; }
  .brand h1 { font-size: 17px; }
  .pill { font-size: 11px; font-weight: 700; padding: 4px 9px; border-radius: 99px; background: var(--input); border: 1px solid var(--border); }
  .pill.on { color: var(--green); border-color: #065f46; }
  .pill.off { color: var(--amber); border-color: #78350f; }

  .card { background: #101522; border: 1px solid var(--border); border-radius: 10px; padding: 11px; }
  .ctitle { font-size: 11px; font-weight: 700; color: #60a5fa; text-transform: uppercase; letter-spacing: 0.4px; margin-bottom: 8px; }
  .pin-box {
    font-family: Consolas, monospace; font-size: 26px; font-weight: 800; letter-spacing: 6px;
    color: var(--green); background: #090d16; border: 1px dashed #065f46; border-radius: 8px;
    text-align: center; padding: 7px; margin-bottom: 8px;
  }
  .addr-line {
    font-family: Consolas, monospace; font-size: 12px; background: var(--input);
    padding: 6px 8px; border-radius: 6px; color: #e2e8f0; word-break: break-all; margin-bottom: 6px;
    user-select: text;
  }
  .muted { font-size: 11.5px; color: var(--muted); line-height: 1.45; }

  .row { display: flex; gap: 6px; margin-top: 6px; }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  button {
    background: var(--input); color: var(--text); border: 1px solid var(--border);
    border-radius: 7px; padding: 7px 9px; font-size: 12px; font-weight: 600; cursor: pointer;
    transition: 0.15s;
  }
  button:hover { background: #293352; }
  .btn-purple { background: var(--purple); border-color: var(--purple); color: #fff; }
  .btn-purple:hover { background: #7c3aed; }
  .btn-blue { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn-blue:hover { background: #2563eb; }
  .btn-red { background: var(--red); border-color: var(--red); color: #fff; }
  button.active { background: var(--accent); border-color: #93c5fd; color: #fff; }

  .stage-wrap {
    flex: 1; display: flex; flex-direction: column; position: relative; background: #05070c;
  }
  .topbar {
    height: 40px; background: #0f1320; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; padding: 0 14px; font-size: 12px;
  }
  .stats { display: flex; gap: 14px; font-family: Consolas, monospace; color: #cbd5e1; }
  .stats b { color: var(--green); }

  .canvas-host {
    flex: 1; display: flex; align-items: center; justify-content: center;
    position: relative; overflow: hidden; padding: 12px;
  }
  #screenWrap {
    position: relative; display: flex; align-items: center; justify-content: center;
    max-width: 100%; max-height: 100%; box-shadow: 0 0 40px rgba(0,0,0,0.85);
    border-radius: 10px; overflow: hidden; background: #000;
  }
  #videoCanvas {
    display: block; max-width: 100%; max-height: calc(100vh - 68px);
    cursor: crosshair; touch-action: none;
  }
  #placeholder {
    position: absolute; inset: 0; display: flex; flex-direction: column;
    align-items: center; justify-content: center; text-align: center; padding: 24px;
    color: var(--muted); pointer-events: none;
  }
  #placeholder h2 { color: var(--text); font-size: 18px; margin-bottom: 8px; }

  #keymapLayer { position: absolute; inset: 0; pointer-events: none; }
  .km-node {
    position: absolute; transform: translate(-50%, -50%);
    width: 38px; height: 38px; border-radius: 50%;
    background: rgba(59, 130, 246, 0.55); border: 2px solid #93c5fd;
    color: #fff; font-weight: 800; font-size: 13px;
    display: flex; align-items: center; justify-content: center;
    pointer-events: none;
  }
  .km-node.editing { pointer-events: auto; cursor: pointer; background: rgba(245, 158, 11, 0.7); border-color: #fde68a; }
  .km-node.pressed { transform: translate(-50%, -50%) scale(0.85); background: rgba(16, 185, 129, 0.85); }
</style>
</head>
<body>
  <aside class="sidebar">
    <div class="brand">
      <h1>🎮 GameLink Pro v2</h1>
      <span id="connPill" class="pill off">Chờ ĐT...</span>
    </div>

    <div class="card">
      <div class="ctitle">1. Mã PIN &amp; Địa chỉ nhập trên ĐT</div>
      <div id="pinBox" class="pin-box">------</div>
      <div class="muted" style="margin-bottom:4px;">Mạng LAN / USB Tethering (~15ms):</div>
      <div id="localUrls" class="addr-line">Đang lấy IP...</div>

      <div class="muted" style="margin-top:8px;margin-bottom:4px;">Vượt mạng công ty (Cloudflare Tunnel):</div>
      <div id="tunnelBox" class="addr-line" style="color:#c4b5fd;">Chưa bật Tunnel</div>
      <div class="row">
        <button id="btnTunnelStart" class="btn-purple" style="flex:1" onclick="startTunnel()">🌐 Bật Tunnel</button>
        <button class="btn-red" onclick="stopTunnel()">Tắt</button>
      </div>
    </div>

    <div class="card">
      <div class="ctitle">2. Xoay màn hình theo ý (PC + ĐT)</div>
      <div class="grid2">
        <button id="rot0" class="active" onclick="setViewRotate(0)">📱 Dọc (0°)</button>
        <button id="rot90" onclick="setViewRotate(90)">📺 Ngang Trái (90°)</button>
        <button id="rot180" onclick="setViewRotate(180)">🔄 Ngược (180°)</button>
        <button id="rot270" onclick="setViewRotate(270)">📺 Ngang Phải (270°)</button>
      </div>
      <div class="row">
        <button style="flex:1" onclick="sendPhoneRotate(-1)">⚡ Tự xoay ĐT (Auto)</button>
        <button style="flex:1" onclick="sendPhoneRotate(1)">Ép ĐT Ngang</button>
      </div>
    </div>

    <div class="card">
      <div class="ctitle">3. Phím điều khiển nhanh</div>
      <div class="row">
        <button style="flex:1" onclick="sendKey('back')">◀ Back</button>
        <button style="flex:1" onclick="sendKey('home')">● Home</button>
        <button style="flex:1" onclick="sendKey('recents')">■ Đa nhiệm</button>
      </div>
      <div class="row">
        <button style="flex:1" onclick="sendKey('vol_up')">🔊 Vol+</button>
        <button style="flex:1" onclick="sendKey('vol_down')">🔉 Vol-</button>
        <button style="flex:1" class="btn-blue" onclick="toggleFullscreen()">⛶ Full</button>
      </div>
    </div>

    <div class="card">
      <div class="ctitle">4. Gán phím chơi game (Keymap)</div>
      <div class="muted">Bật chế độ chỉnh sửa → bấm lên màn hình game rồi gõ 1 phím bàn phím để gán nút bấm cảm ứng. Chuột phải lên nút để xóa.</div>
      <div class="row">
        <button id="btnKmEdit" style="flex:1" onclick="toggleKeymapEdit()">✏ Chỉnh phím: TẮT</button>
        <button onclick="clearKeymap()">Xóa hết</button>
      </div>
    </div>
  </aside>

  <main class="stage-wrap">
    <div class="topbar">
      <div class="stats">
        <span>Trạng thái: <b id="stState">Chờ điện thoại</b></span>
        <span>Độ phân giải: <b id="stRes">--</b></span>
        <span>FPS: <b id="stFps">0</b></span>
        <span>Ping: <b id="stPing">-- ms</b></span>
      </div>
      <div class="stats">
        <span style="color:var(--muted);">Chuột trái: Chạm/Vuốt • Chuột phải: Back • Chuột giữa: Home</span>
      </div>
    </div>

    <div class="canvas-host" id="canvasHost">
      <div id="screenWrap">
        <canvas id="videoCanvas" width="720" height="1280"></canvas>
        <div id="keymapLayer"></div>
      </div>
      <div id="placeholder">
        <h2>📱 Mở app GameLink Pro trên điện thoại</h2>
        <p style="max-width:460px;line-height:1.55;">
          Nhập <b>Địa chỉ PC</b> (hoặc bật <b>Tunnel</b> nếu khác mạng / mạng công ty) và <b>Mã PIN 6 số</b> ở cột bên trái, sau đó bấm <b>BẮT ĐẦU KẾT NỐI</b> trên điện thoại.
        </p>
      </div>
    </div>
  </main>

<script>
const canvas = document.getElementById('videoCanvas');
const ctx = canvas.getContext('2d', { alpha: false, desynchronized: true });
const placeholder = document.getElementById('placeholder');
const keymapLayer = document.getElementById('keymapLayer');

let ws = null;
let decoder = null;
let decoderConfigured = false;
let waitingForKey = true;

let srcW = 720, srcH = 1280;
let viewRot = 0;

let frameCount = 0;
let lastFpsTick = performance.now();

let kmEdit = false;
let keymap = JSON.parse(localStorage.getItem('gamelink_keymap') || '[]');
renderKeymap();

async function pollInfo() {
  try {
    const r = await fetch('/api/info');
    const info = await r.json();
    document.getElementById('pinBox').textContent = info.pin;
    document.getElementById('localUrls').textContent = (info.local_urls || []).join('\n');
    const tBox = document.getElementById('tunnelBox');
    tBox.textContent = info.tunnel_url ? info.tunnel_url : info.tunnel_status;
    document.getElementById('btnTunnelStart').disabled = info.tunnel_busy;

    const pill = document.getElementById('connPill');
    if (info.phone_connected) {
      pill.textContent = 'ĐT Đã kết nối ✓';
      pill.className = 'pill on';
      placeholder.style.display = 'none';
    } else {
      pill.textContent = 'Chờ ĐT...';
      pill.className = 'pill off';
      placeholder.style.display = 'flex';
      document.getElementById('stState').textContent = 'Chờ điện thoại';
    }
  } catch (e) {}
}

async function startTunnel() {
  await fetch('/api/tunnel/start', { method: 'POST' });
  pollInfo();
}
async function stopTunnel() {
  await fetch('/api/tunnel/stop', { method: 'POST' });
  pollInfo();
}

function extractAvcCodecString(bytes) {
  for (let i = 0; i < bytes.length - 7; i++) {
    let startLen = 0;
    if (bytes[i] === 0 && bytes[i+1] === 0 && bytes[i+2] === 1) startLen = 3;
    else if (bytes[i] === 0 && bytes[i+1] === 0 && bytes[i+2] === 0 && bytes[i+3] === 1) startLen = 4;
    if (startLen > 0) {
      const nalType = bytes[i + startLen] & 0x1F;
      if (nalType === 7 && i + startLen + 3 < bytes.length) {
        const p = bytes[i + startLen + 1].toString(16).padStart(2, '0');
        const c = bytes[i + startLen + 2].toString(16).padStart(2, '0');
        const l = bytes[i + startLen + 3].toString(16).padStart(2, '0');
        return `avc1.${p}${c}${l}`.toUpperCase();
      }
    }
  }
  return 'avc1.42E028';
}

function resetDecoder(codecStr) {
  if (typeof VideoDecoder === 'undefined') {
    document.getElementById('stState').textContent = 'Trình duyệt không hỗ trợ WebCodecs!';
    return;
  }
  if (decoder) {
    try { decoder.close(); } catch (e) {}
  }
  decoder = new VideoDecoder({
    output: (frame) => {
      drawFrame(frame);
      frame.close();
      frameCount++;
      const now = performance.now();
      if (now - lastFpsTick >= 1000) {
        document.getElementById('stFps').textContent = frameCount;
        frameCount = 0;
        lastFpsTick = now;
      }
    },
    error: (err) => {
      console.error('VideoDecoder error:', err);
      decoderConfigured = false;
      waitingForKey = true;
      sendControl({ type: 'request_keyframe' });
    }
  });
  decoder.configure({
    codec: codecStr,
    optimizeForLatency: true,
    hardwareAcceleration: 'prefer-hardware'
  });
  decoderConfigured = true;
  waitingForKey = true;
}

function updateCanvasDimensions() {
  if (viewRot === 90 || viewRot === 270) {
    canvas.width = srcH;
    canvas.height = srcW;
  } else {
    canvas.width = srcW;
    canvas.height = srcH;
  }
  document.getElementById('stRes').textContent = `${srcW}×${srcH}`;
}

function drawFrame(frame) {
  if (frame.displayWidth !== srcW || frame.displayHeight !== srcH) {
    srcW = frame.displayWidth;
    srcH = frame.displayHeight;
    updateCanvasDimensions();
  }
  ctx.save();
  if (viewRot === 0) {
    ctx.drawImage(frame, 0, 0, canvas.width, canvas.height);
  } else if (viewRot === 90) {
    ctx.translate(canvas.width, 0);
    ctx.rotate(Math.PI / 2);
    ctx.drawImage(frame, 0, 0, srcW, srcH);
  } else if (viewRot === 180) {
    ctx.translate(canvas.width, canvas.height);
    ctx.rotate(Math.PI);
    ctx.drawImage(frame, 0, 0, srcW, srcH);
  } else if (viewRot === 270) {
    ctx.translate(0, canvas.height);
    ctx.rotate(-Math.PI / 2);
    ctx.drawImage(frame, 0, 0, srcW, srcH);
  }
  ctx.restore();
}

function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/pc`);
  ws.binaryType = 'arraybuffer';

  ws.onopen = () => {
    sendControl({ type: 'request_keyframe' });
  };

  ws.onmessage = (ev) => {
    if (typeof ev.data === 'string') {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'meta') {
          srcW = msg.width || 720;
          srcH = msg.height || 1280;
          updateCanvasDimensions();
          document.getElementById('stState').textContent = `Đang chơi (${msg.model || 'Android'})`;
          placeholder.style.display = 'none';
          waitingForKey = true;
        } else if (msg.type === 'pong') {
          const rtt = Math.round(performance.now() - msg.t);
          document.getElementById('stPing').textContent = `${Math.max(1, Math.round(rtt / 2))} ms`;
        } else if (msg.type === 'phone_disconnected') {
          document.getElementById('stState').textContent = 'Điện thoại đã ngắt';
          placeholder.style.display = 'flex';
        }
      } catch (e) {}
      return;
    }

    const buf = new Uint8Array(ev.data);
    if (buf.length <= 9) return;
    const pktType = buf[0];
    const nalBytes = buf.subarray(9);

    if (pktType === 0x01) {
      const codecStr = extractAvcCodecString(nalBytes);
      resetDecoder(codecStr);
      return;
    }

    if (!decoderConfigured) {
      if (pktType === 0x02) {
        const codecStr = extractAvcCodecString(nalBytes);
        resetDecoder(codecStr);
      } else {
        sendControl({ type: 'request_keyframe' });
        return;
      }
    }

    const isKey = (pktType === 0x02);
    if (waitingForKey && !isKey) return;
    if (isKey) waitingForKey = false;

    if (decoder && decoder.state === 'configured') {
      if (!isKey && decoder.decodeQueueSize > 3) return;
      try {
        decoder.decode(new EncodedVideoChunk({
          type: isKey ? 'key' : 'delta',
          timestamp: Math.round(performance.now() * 1000),
          data: nalBytes
        }));
      } catch (e) {
        waitingForKey = true;
        sendControl({ type: 'request_keyframe' });
      }
    }
  };

  ws.onclose = () => {
    setTimeout(connectWS, 1200);
  };
}

function sendControl(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
  }
}

setInterval(() => {
  sendControl({ type: 'ping', t: performance.now() });
}, 2000);

function canvasPointToPhoneNorm(clientX, clientY) {
  const rect = canvas.getBoundingClientRect();
  const nx = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
  const ny = Math.min(1, Math.max(0, (clientY - rect.top) / rect.height));
  if (viewRot === 0) return { x: nx, y: ny };
  if (viewRot === 90) return { x: ny, y: 1 - nx };
  if (viewRot === 180) return { x: 1 - nx, y: 1 - ny };
  if (viewRot === 270) return { x: 1 - ny, y: nx };
  return { x: nx, y: ny };
}

let pointerDown = false;
let downTime = 0;
let downPt = null;
let liveStarted = false;
let lastMoveSent = 0;

canvas.addEventListener('contextmenu', e => e.preventDefault());

canvas.addEventListener('pointerdown', (e) => {
  if (kmEdit) {
    addKeymapAt(e.clientX, e.clientY);
    return;
  }
  if (e.button === 2) { sendKey('back'); return; }
  if (e.button === 1) { e.preventDefault(); sendKey('home'); return; }
  if (e.button !== 0) return;

  canvas.setPointerCapture(e.pointerId);
  pointerDown = true;
  downTime = performance.now();
  downPt = canvasPointToPhoneNorm(e.clientX, e.clientY);
  liveStarted = false;
});

canvas.addEventListener('pointermove', (e) => {
  if (!pointerDown) return;
  const pt = canvasPointToPhoneNorm(e.clientX, e.clientY);
  const now = performance.now();
  const dist = Math.hypot(pt.x - downPt.x, pt.y - downPt.y);

  if (!liveStarted && dist > 0.015) {
    liveStarted = true;
    sendControl({ type: 'touch_down', x: downPt.x, y: downPt.y });
  }
  if (liveStarted && now - lastMoveSent >= 28) {
    lastMoveSent = now;
    sendControl({ type: 'touch_move', x: pt.x, y: pt.y });
  }
});

canvas.addEventListener('pointerup', (e) => {
  if (!pointerDown) return;
  pointerDown = false;
  const pt = canvasPointToPhoneNorm(e.clientX, e.clientY);
  const elapsed = Math.round(performance.now() - downTime);
  if (liveStarted) {
    sendControl({ type: 'touch_up', x: pt.x, y: pt.y });
  } else {
    sendControl({ type: 'tap', x: pt.x, y: pt.y, dur: Math.min(1200, Math.max(25, elapsed)) });
  }
});

function setViewRotate(deg) {
  viewRot = deg;
  [0, 90, 180, 270].forEach(d => {
    document.getElementById('rot' + d).classList.toggle('active', d === deg);
  });
  updateCanvasDimensions();
}

function sendPhoneRotate(mode) {
  sendControl({ type: 'rotate', mode });
}

function sendKey(action) {
  sendControl({ type: 'key', action });
}

function toggleFullscreen() {
  const el = document.getElementById('canvasHost');
  if (!document.fullscreenElement) el.requestFullscreen();
  else document.exitFullscreen();
}

function toggleKeymapEdit() {
  kmEdit = !kmEdit;
  const btn = document.getElementById('btnKmEdit');
  btn.textContent = kmEdit ? '✏ Chỉnh phím: ĐANG BẬT' : '✏ Chỉnh phím: TẮT';
  btn.classList.toggle('active', kmEdit);
  renderKeymap();
}

function addKeymapAt(clientX, clientY) {
  const rect = canvas.getBoundingClientRect();
  const lx = (clientX - rect.left) / rect.width;
  const ly = (clientY - rect.top) / rect.height;
  const k = prompt('Nhập 1 phím trên bàn phím (VD: Q, E, R, Space, 1, 2...):');
  if (!k) return;
  const normKey = k.trim().toUpperCase();
  keymap = keymap.filter(item => item.key !== normKey);
  keymap.push({ key: normKey, lx, ly });
  localStorage.setItem('gamelink_keymap', JSON.stringify(keymap));
  renderKeymap();
}

function clearKeymap() {
  keymap = [];
  localStorage.setItem('gamelink_keymap', '[]');
  renderKeymap();
}

function renderKeymap() {
  keymapLayer.innerHTML = '';
  keymap.forEach(item => {
    const el = document.createElement('div');
    el.className = 'km-node' + (kmEdit ? ' editing' : '');
    el.id = 'km_' + item.key;
    el.style.left = (item.lx * 100) + '%';
    el.style.top = (item.ly * 100) + '%';
    el.textContent = item.key === 'SPACE' ? '␣' : item.key;
    el.oncontextmenu = (e) => {
      e.preventDefault();
      if (!kmEdit) return;
      keymap = keymap.filter(x => x.key !== item.key);
      localStorage.setItem('gamelink_keymap', JSON.stringify(keymap));
      renderKeymap();
    };
    keymapLayer.appendChild(el);
  });
}

window.addEventListener('keydown', (e) => {
  if (kmEdit || e.repeat || e.target.tagName === 'INPUT') return;
  const k = e.code === 'Space' ? 'SPACE' : e.key.toUpperCase();
  const node = keymap.find(x => x.key === k);
  if (node) {
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const pt = canvasPointToPhoneNorm(rect.left + node.lx * rect.width, rect.top + node.ly * rect.height);
    sendControl({ type: 'tap', x: pt.x, y: pt.y, dur: 35 });
    const el = document.getElementById('km_' + node.key);
    if (el) {
      el.classList.add('pressed');
      setTimeout(() => el.classList.remove('pressed'), 120);
    }
  }
});

connectWS();
pollInfo();
setInterval(pollInfo, 1500);
</script>
</body>
</html>
"""


async def send_http(writer: asyncio.StreamWriter, status: str, content_type: str, body: bytes):
    resp = (
        f"HTTP/1.1 {status}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n"
        f"Cache-Control: no-store\r\n\r\n"
    ).encode("utf-8") + body
    writer.write(resp)
    await writer.drain()
    writer.close()


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    global phone_ws, last_meta_json, last_config_packet
    try:
        raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
    except Exception:
        writer.close()
        return

    lines = raw_head.decode("utf-8", errors="ignore").split("\r\n")
    if not lines:
        writer.close()
        return
    req_parts = lines[0].split(" ")
    if len(req_parts) < 2:
        writer.close()
        return
    method, raw_path = req_parts[0], req_parts[1]
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    parsed = urllib.parse.urlsplit(raw_path)
    path = parsed.path
    query = urllib.parse.parse_qs(parsed.query)

    if headers.get("upgrade", "").lower() == "websocket" and "sec-websocket-key" in headers:
        accept = base64.b64encode(
            hashlib.sha1((headers["sec-websocket-key"] + WS_GUID).encode("utf-8")).digest()
        ).decode("utf-8")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("utf-8")
        writer.write(handshake)
        await writer.drain()

        ws = WebSocketConn(reader, writer)

        if path == "/ws/phone":
            given_pin = (query.get("pin", [""])[0]).strip()
            if given_pin != PIN_CODE:
                await ws.send_text(json.dumps({"type": "error", "msg": "Sai mã PIN 6 số!"}))
                await ws.close()
                return

            if phone_ws and not phone_ws.closed:
                await phone_ws.close()
            phone_ws = ws
            last_config_packet = None
            print("[GameLink] Điện thoại đã kết nối!", flush=True)

            try:
                while True:
                    op, payload = await ws.recv_frame()
                    if op is None:
                        break
                    if op == 0x2:
                        if payload and payload[0] == 0x01:
                            last_config_packet = payload
                        await broadcast_pc_binary(payload)
                    elif op == 0x1:
                        text = payload.decode("utf-8", errors="ignore")
                        if '"type":"meta"' in text or '"type": "meta"' in text:
                            last_meta_json = text
                        await broadcast_pc_text(text)
            finally:
                if phone_ws is ws:
                    phone_ws = None
                    print("[GameLink] Điện thoại đã ngắt kết nối.", flush=True)
                    await broadcast_pc_text(json.dumps({"type": "phone_disconnected"}))
                await ws.close()
            return

        elif path == "/ws/pc":
            pc_clients.add(ws)
            if last_meta_json and phone_ws and not phone_ws.closed:
                await ws.send_text(last_meta_json)
            if last_config_packet and phone_ws and not phone_ws.closed:
                await ws.send_binary(last_config_packet)
            if phone_ws and not phone_ws.closed:
                await phone_ws.send_text(json.dumps({"type": "request_keyframe"}))

            try:
                while True:
                    op, payload = await ws.recv_frame()
                    if op is None:
                        break
                    if op == 0x1 and phone_ws and not phone_ws.closed:
                        await phone_ws.send_text(payload.decode("utf-8", errors="ignore"))
            finally:
                pc_clients.discard(ws)
                await ws.close()
            return

        await ws.close()
        return

    if path == "/" and method == "GET":
        await send_http(writer, "200 OK", "text/html; charset=utf-8", HTML_PAGE.encode("utf-8"))
    elif path == "/api/info" and method == "GET":
        body = json.dumps(build_info_payload(), ensure_ascii=False).encode("utf-8")
        await send_http(writer, "200 OK", "application/json; charset=utf-8", body)
    elif path == "/api/tunnel/start" and method == "POST":
        tunnel.start(PORT)
        await send_http(writer, "200 OK", "application/json", b'{"ok":true}')
    elif path == "/api/tunnel/stop" and method == "POST":
        tunnel.stop()
        await send_http(writer, "200 OK", "application/json", b'{"ok":true}')
    else:
        await send_http(writer, "404 Not Found", "text/plain", b"Not Found")


def open_app_window(url: str):
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        ]
        for exe in candidates:
            if exe.exists():
                try:
                    subprocess.Popen([str(exe), f"--app={url}", "--window-size=1180,800"])
                    return
                except Exception:
                    pass
    webbrowser.open(url)


async def run_server():
    server = await asyncio.start_server(handle_client, "0.0.0.0", PORT)
    url = f"http://127.0.0.1:{PORT}"
    ips = get_local_ips()
    print("============================================================", flush=True)
    print(f"  GAMELINK PRO v{APP_VERSION} (ZERO-ADB) DANG CHAY TAI: {url}", flush=True)
    print(f"  MA PIN 6 SO: {PIN_CODE}", flush=True)
    print(f"  DIA CHI LAN: {', '.join(f'{ip}:{PORT}' for ip in ips)}", flush=True)
    print("  Giu cua so den nay mo trong luc choi game.", flush=True)
    print("============================================================", flush=True)
    threading.Timer(0.6, lambda: open_app_window(url)).start()
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(run_server())
    except KeyboardInterrupt:
        tunnel.stop()
