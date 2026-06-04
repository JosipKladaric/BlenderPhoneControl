bl_info = {
    "name": "Phone Web Controller (Motion + Rotation)",
    "author": "Josip Kladaric",
    "version": (2, 2),
    "blender": (5, 1, 0),
    "location": "3D View > Sidebar > Phone Controller",
    "description": "Control object rotation (gyro) and location (accelerometer) using your phone's sensors via a local webpage",
    "category": "3D View",
}

import bpy
import socket
import threading
import webbrowser
import os
import json
import subprocess
import sys
import hashlib
import base64
from math import radians
from http.server import HTTPServer, BaseHTTPRequestHandler

# Try to import QR code generator (optional)
try:
    import qrcode
    QR_AVAILABLE = True
except ImportError:
    QR_AVAILABLE = False

# Global state
ws_server = None
http_server = None
sensor_data = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0,
               "accelX": 0.0, "accelY": 0.0, "accelZ": 0.0}
server_running = False
threads = []

# ---------- WebSocket Server ----------
class WebSocketServer:
    def __init__(self, port):
        self.port = port
        self.socket = None
        self.running = False
        self.clients = []

    def start(self):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(('0.0.0.0', self.port))
        self.socket.listen(5)
        self.socket.settimeout(0.5)
        self.running = True
        thread = threading.Thread(target=self._run, daemon=True)
        thread.start()
        return thread

    def _run(self):
        while self.running:
            try:
                client, addr = self.socket.accept()
                handshake = client.recv(1024).decode()
                if "Upgrade: websocket" in handshake:
                    key = None
                    for line in handshake.split('\n'):
                        if 'Sec-WebSocket-Key' in line:
                            key = line.split(':')[1].strip()
                            break
                    if key:
                        magic = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                        accept = base64.b64encode(hashlib.sha1((key + magic).encode()).digest()).decode()
                        response = (
                            "HTTP/1.1 101 Switching Protocols\r\n"
                            "Upgrade: websocket\r\n"
                            "Connection: Upgrade\r\n"
                            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                        )
                        client.send(response.encode())
                        self.clients.append(client)
                        threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()
            except socket.timeout:
                continue
            except:
                if self.running:
                    pass

    def _handle_client(self, client):
        while self.running:
            try:
                data = client.recv(4096)
                if not data:
                    break
                if len(data) >= 2:
                    opcode = data[0] & 0x0F
                    if opcode == 0x08:
                        break
                    masked = (data[1] & 0x80) != 0
                    length = data[1] & 0x7F
                    offset = 2
                    if length == 126:
                        length = int.from_bytes(data[2:4], 'big')
                        offset = 4
                    elif length == 127:
                        length = int.from_bytes(data[2:10], 'big')
                        offset = 10
                    if masked:
                        mask = data[offset:offset+4]
                        payload = bytearray(data[offset+4:offset+4+length])
                        for i in range(len(payload)):
                            payload[i] ^= mask[i % 4]
                        msg = payload.decode('utf-8')
                        self._process_message(msg)
            except:
                break
        if client in self.clients:
            self.clients.remove(client)
        try:
            client.close()
        except:
            pass

    def _process_message(self, msg):
        global sensor_data
        try:
            data = json.loads(msg)
            if "roll" in data:
                sensor_data["roll"] = data["roll"]
            if "pitch" in data:
                sensor_data["pitch"] = data["pitch"]
            if "yaw" in data:
                sensor_data["yaw"] = data["yaw"]
            if "accelX" in data:
                sensor_data["accelX"] = data["accelX"]
            if "accelY" in data:
                sensor_data["accelY"] = data["accelY"]
            if "accelZ" in data:
                sensor_data["accelZ"] = data["accelZ"]
        except:
            pass

    def stop(self):
        self.running = False
        for client in self.clients:
            try:
                client.close()
            except:
                pass
        if self.socket:
            self.socket.close()

# ---------- HTTP Server with HTML page ----------
HTML_PAGE = '''<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=no">
    <title>Blender Phone Controller - Motion + Rotation</title>
    <style>
        body { font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; text-align: center; padding: 20px; background: #2c3e50; color: white; margin: 0; }
        .container { max-width: 400px; margin: 0 auto; background: #34495e; padding: 20px; border-radius: 20px; box-shadow: 0 8px 16px rgba(0,0,0,0.3); }
        h1 { margin-top: 0; color: #f1c40f; font-size: 1.8em; }
        .info { background: #1e2a36; padding: 15px; border-radius: 12px; margin: 15px 0; text-align: left; font-size: 0.9em; }
        .status { padding: 12px; margin: 15px 0; border-radius: 12px; font-weight: bold; background: #e74c3c; }
        .connected { background: #27ae60; }
        .data { background: #2c3e50; padding: 15px; border-radius: 12px; font-family: monospace; font-size: 1em; margin: 15px 0; text-align: left; }
        button { background: #3498db; color: white; border: none; padding: 14px 28px; border-radius: 30px; font-size: 1.1em; font-weight: bold; cursor: pointer; margin: 8px; transition: all 0.2s; width: 80%; }
        button:active { transform: scale(0.97); }
        button:disabled { opacity: 0.5; transform: none; }
        .note { font-size: 0.8em; margin-top: 20px; color: #bdc3c7; }
        .footer { margin-top: 20px; font-size: 0.7em; color: #7f8c8d; }
    </style>
</head>
<body>
<div class="container">
    <h1>🎮 Blender Controller</h1>
    <div class="info">
        <strong>📱 How to use:</strong><br>
        1. Tap <strong>Connect to Blender</strong> below.<br>
        2. If asked for sensor permission, allow it.<br>
        3. Rotate your phone → rotates object.<br>
        4. Shake/move your phone → moves object!
    </div>
    <div class="status" id="statusMsg">⚪ Not connected</div>
    <button id="connectBtn">🔌 Connect to Blender</button>
    <button id="disconnectBtn" disabled>❌ Disconnect</button>
    <div class="data">
        <strong>🔄 Orientation</strong><br>
        Roll: <span id="rollVal">0.0</span>° &nbsp; Pitch: <span id="pitchVal">0.0</span>° &nbsp; Yaw: <span id="yawVal">0.0</span>°<br>
        <strong>📳 Acceleration (m/s²)</strong><br>
        X: <span id="accelX">0.0</span> &nbsp; Y: <span id="accelY">0.0</span> &nbsp; Z: <span id="accelZ">0.0</span>
    </div>
    <div class="note">
        ℹ️ Keep this tab active. On iOS, you may need to tap Connect twice (first for permission, then to connect).
    </div>
    <div class="footer">Blender Add-on • Real-time Rotation + Motion</div>
</div>

<script>
    let ws = null;
    let sensorActive = false;

    const statusDiv = document.getElementById('statusMsg');
    const connectBtn = document.getElementById('connectBtn');
    const disconnectBtn = document.getElementById('disconnectBtn');
    const rollSpan = document.getElementById('rollVal');
    const pitchSpan = document.getElementById('pitchVal');
    const yawSpan = document.getElementById('yawVal');
    const accelXSpan = document.getElementById('accelX');
    const accelYSpan = document.getElementById('accelY');
    const accelZSpan = document.getElementById('accelZ');

    function updateStatus(text, isConnected) {
        statusDiv.textContent = text;
        statusDiv.className = 'status ' + (isConnected ? 'connected' : '');
    }

    function handleOrientation(event) {
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        const roll = (event.gamma || 0).toFixed(1);
        const pitch = (event.beta || 0).toFixed(1);
        const yaw = (event.alpha || 0).toFixed(1);
        rollSpan.textContent = roll;
        pitchSpan.textContent = pitch;
        yawSpan.textContent = yaw;
        ws.send(JSON.stringify({ roll: parseFloat(roll), pitch: parseFloat(pitch), yaw: parseFloat(yaw) }));
    }

    function handleMotion(event) {
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        const accel = event.accelerationIncludingGravity;
        if (accel) {
            const ax = (accel.x || 0).toFixed(2);
            const ay = (accel.y || 0).toFixed(2);
            const az = (accel.z || 0).toFixed(2);
            accelXSpan.textContent = ax;
            accelYSpan.textContent = ay;
            accelZSpan.textContent = az;
            ws.send(JSON.stringify({ accelX: parseFloat(ax), accelY: parseFloat(ay), accelZ: parseFloat(az) }));
        }
    }

    function startSensors() {
        if (sensorActive) return;
        window.addEventListener('deviceorientation', handleOrientation);
        window.addEventListener('devicemotion', handleMotion);
        sensorActive = true;
        updateStatus('✅ Connected & streaming', true);
    }

    function stopSensors() {
        if (sensorActive) {
            window.removeEventListener('deviceorientation', handleOrientation);
            window.removeEventListener('devicemotion', handleMotion);
            sensorActive = false;
        }
    }

    function connectWebSocket() {
        if (ws && ws.readyState === WebSocket.OPEN) return;
        const wsPort = {{WS_PORT}};
        const wsUrl = `ws://${window.location.hostname}:${wsPort}`;
        updateStatus('🔄 Connecting...', false);
        ws = new WebSocket(wsUrl);
        ws.onopen = () => {
            updateStatus('✅ Connected, starting sensors...', true);
            connectBtn.disabled = true;
            disconnectBtn.disabled = false;
            startSensors();
        };
        ws.onerror = () => {
            updateStatus('❌ Connection failed. Check that Blender addon is running.', false);
            disconnect();
        };
        ws.onclose = () => {
            if (connectBtn.disabled === true) {
                updateStatus('⚠️ Disconnected. Tap Connect again.', false);
            }
            disconnect();
        };
    }

    function disconnect() {
        if (ws) {
            ws.close();
            ws = null;
        }
        stopSensors();
        connectBtn.disabled = false;
        disconnectBtn.disabled = true;
        updateStatus('⚪ Not connected', false);
    }

    function requestSensorPermissionAndConnect() {
        if (typeof DeviceOrientationEvent !== 'undefined' && typeof DeviceOrientationEvent.requestPermission === 'function') {
            DeviceOrientationEvent.requestPermission()
                .then(permissionState => {
                    if (permissionState === 'granted') {
                        if (typeof DeviceMotionEvent !== 'undefined' && typeof DeviceMotionEvent.requestPermission === 'function') {
                            return DeviceMotionEvent.requestPermission();
                        }
                        return true;
                    } else {
                        throw new Error('Permission denied');
                    }
                })
                .then(() => {
                    connectWebSocket();
                })
                .catch(err => {
                    console.error(err);
                    updateStatus('❌ Sensor permission denied', false);
                });
        } else {
            connectWebSocket();
        }
    }

    connectBtn.addEventListener('click', requestSensorPermissionAndConnect);
    disconnectBtn.addEventListener('click', disconnect);
    updateStatus('⚪ Tap Connect', false);
</script>
</body>
</html>
'''

class CustomHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/':
            self.send_response(200)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            ws_port = bpy.context.scene.phone_web_ws_port
            html = HTML_PAGE.replace('{{WS_PORT}}', str(ws_port))
            self.wfile.write(html.encode('utf-8'))
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass

def start_http_server(port):
    server = HTTPServer(('0.0.0.0', port), CustomHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread

# ---------- Helper functions ----------
def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
    except:
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip

def show_qr_code(url):
    if QR_AVAILABLE:
        qr = qrcode.make(url)
        temp_path = os.path.join(bpy.app.tempdir, "blender_phone_qr.png")
        qr.save(temp_path)
        webbrowser.open(temp_path)
        return f"QR code opened in browser (saved to {temp_path})"
    else:
        return f"QR module not installed. Open URL manually: {url}"

def install_qrcode_module():
    """Install qrcode into Blender's Python environment (Blender 5.1 compatible)"""
    python_exe = sys.executable
    try:
        subprocess.check_call([python_exe, "-m", "ensurepip"])
        subprocess.check_call([python_exe, "-m", "pip", "install", "--upgrade", "qrcode[pil]"])
        return True, "qrcode installed. Please restart Blender or reload the add‑on."
    except Exception as e:
        return False, f"Installation failed: {str(e)}. You may need to install 'qrcode[pil]' manually."

# ---------- Blender Operators ----------
class PHONE_OT_install_qrcode(bpy.types.Operator):
    bl_idname = "phone_web.install_qrcode"
    bl_label = "Install QR Code Module"
    bl_description = "Install the 'qrcode' Python module into Blender (requires restart)"
    
    def execute(self, context):
        success, msg = install_qrcode_module()
        self.report({'INFO' if success else 'ERROR'}, msg)
        return {'FINISHED'}

class PHONE_OT_start_server(bpy.types.Operator):
    bl_idname = "phone_web.start_server"
    bl_label = "Start Web & WebSocket Servers"
    
    def execute(self, context):
        global ws_server, http_server, server_running, threads
        if server_running:
            self.report({'WARNING'}, "Servers already running")
            return {'CANCELLED'}
        
        prefs = context.scene.phone_web_prefs
        http_port = prefs.http_port
        ws_port = context.scene.phone_web_ws_port
        
        ws_server = WebSocketServer(ws_port)
        ws_thread = ws_server.start()
        threads.append(ws_thread)
        
        http_server, http_thread = start_http_server(http_port)
        threads.append(http_thread)
        
        server_running = True
        ip = get_local_ip()
        url = f"http://{ip}:{http_port}"
        qr_msg = show_qr_code(url)
        self.report({'INFO'}, f"Servers started at {url} | {qr_msg}")
        return {'FINISHED'}

class PHONE_OT_stop_server(bpy.types.Operator):
    bl_idname = "phone_web.stop_server"
    bl_label = "Stop Servers"
    
    def execute(self, context):
        global ws_server, http_server, server_running
        if ws_server:
            ws_server.stop()
            ws_server = None
        if http_server:
            http_server.shutdown()
            http_server = None
        server_running = False
        self.report({'INFO'}, "Servers stopped")
        return {'FINISHED'}

class PHONE_OT_toggle_control(bpy.types.Operator):
    bl_idname = "phone_web.toggle_control"
    bl_label = "Enable / Disable Object Control"
    
    def execute(self, context):
        context.scene.phone_web_control_enabled = not context.scene.phone_web_control_enabled
        status = "ON" if context.scene.phone_web_control_enabled else "OFF"
        self.report({'INFO'}, f"Phone control {status}")
        return {'FINISHED'}

def update_object_timer():
    if not bpy.context.scene.phone_web_control_enabled:
        return 0.05
    
    obj = bpy.context.scene.phone_web_target_object
    if obj is None:
        return 0.05
    
    prefs = bpy.context.scene.phone_web_prefs
    
    if prefs.enable_rotation:
        rot = obj.rotation_euler.copy()
        if prefs.map_roll:
            rot.x += radians(sensor_data["roll"] * prefs.sensitivity_roll)
        if prefs.map_pitch:
            rot.y += radians(sensor_data["pitch"] * prefs.sensitivity_pitch)
        if prefs.map_yaw:
            rot.z += radians(sensor_data["yaw"] * prefs.sensitivity_yaw)
        obj.rotation_euler = rot
    
    if prefs.enable_motion:
        loc = obj.location.copy()
        if prefs.map_accel_x:
            loc.x += sensor_data["accelX"] * prefs.sensitivity_accel * 0.05
        if prefs.map_accel_y:
            loc.y += sensor_data["accelY"] * prefs.sensitivity_accel * 0.05
        if prefs.map_accel_z:
            loc.z += sensor_data["accelZ"] * prefs.sensitivity_accel * 0.05
        obj.location = loc
    
    return 0.05

# ---------- UI Panel ----------
class PHONE_WEB_PT_panel(bpy.types.Panel):
    bl_label = "Phone Web Controller"
    bl_idname = "PHONE_WEB_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Phone Controller"
    
    def draw(self, context):
        layout = self.layout
        scene = context.scene
        prefs = scene.phone_web_prefs
        
        layout.prop(scene, "phone_web_target_object")
        
        row = layout.row(align=True)
        row.operator("phone_web.start_server", icon='PLAY')
        row.operator("phone_web.stop_server", icon='CANCEL')
        
        if not QR_AVAILABLE:
            layout.operator("phone_web.install_qrcode", icon='PACKAGE')
        
        layout.separator()
        layout.prop(scene, "phone_web_control_enabled", toggle=True)
        
        layout.separator()
        box = layout.box()
        box.label(text="Rotation Control")
        box.prop(prefs, "enable_rotation")
        if prefs.enable_rotation:
            col = box.column(align=True)
            col.prop(prefs, "map_roll")
            col.prop(prefs, "sensitivity_roll")
            col.prop(prefs, "map_pitch")
            col.prop(prefs, "sensitivity_pitch")
            col.prop(prefs, "map_yaw")
            col.prop(prefs, "sensitivity_yaw")
        
        box = layout.box()
        box.label(text="Motion Control (Accelerometer)")
        box.prop(prefs, "enable_motion")
        if prefs.enable_motion:
            col = box.column(align=True)
            col.prop(prefs, "map_accel_x")
            col.prop(prefs, "map_accel_y")
            col.prop(prefs, "map_accel_z")
            col.prop(prefs, "sensitivity_accel")
        
        layout.separator()
        layout.prop(prefs, "http_port")
        layout.label(text=f"WebSocket port: {scene.phone_web_ws_port}")

# ---------- Property Groups ----------
class PhoneWebPrefs(bpy.types.PropertyGroup):
    http_port: bpy.props.IntProperty(name="HTTP Port", default=8000, min=8000, max=9000)
    
    enable_rotation: bpy.props.BoolProperty(name="Enable Rotation", default=True)
    map_roll: bpy.props.BoolProperty(name="Map Roll (X)", default=True)
    sensitivity_roll: bpy.props.FloatProperty(name="Roll Sensitivity", default=0.5, min=0.0, max=3.0, step=0.1)
    map_pitch: bpy.props.BoolProperty(name="Map Pitch (Y)", default=True)
    sensitivity_pitch: bpy.props.FloatProperty(name="Pitch Sensitivity", default=0.5, min=0.0, max=3.0, step=0.1)
    map_yaw: bpy.props.BoolProperty(name="Map Yaw (Z)", default=True)
    sensitivity_yaw: bpy.props.FloatProperty(name="Yaw Sensitivity", default=0.5, min=0.0, max=3.0, step=0.1)
    
    enable_motion: bpy.props.BoolProperty(name="Enable Motion", default=True)
    map_accel_x: bpy.props.BoolProperty(name="Map X Acceleration", default=True)
    map_accel_y: bpy.props.BoolProperty(name="Map Y Acceleration", default=True)
    map_accel_z: bpy.props.BoolProperty(name="Map Z Acceleration", default=True)
    sensitivity_accel: bpy.props.FloatProperty(name="Motion Sensitivity", default=0.2, min=0.0, max=2.0, step=0.01)

classes = [
    PhoneWebPrefs,
    PHONE_OT_install_qrcode,
    PHONE_OT_start_server,
    PHONE_OT_stop_server,
    PHONE_OT_toggle_control,
    PHONE_WEB_PT_panel,
]

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.phone_web_prefs = bpy.props.PointerProperty(type=PhoneWebPrefs)
    bpy.types.Scene.phone_web_target_object = bpy.props.PointerProperty(type=bpy.types.Object)
    bpy.types.Scene.phone_web_control_enabled = bpy.props.BoolProperty(default=False)
    bpy.types.Scene.phone_web_ws_port = bpy.props.IntProperty(default=8001, min=8001, max=9001)
    bpy.app.timers.register(update_object_timer, persistent=True)

def unregister():
    bpy.app.timers.unregister(update_object_timer)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.phone_web_prefs
    del bpy.types.Scene.phone_web_target_object
    del bpy.types.Scene.phone_web_control_enabled
    del bpy.types.Scene.phone_web_ws_port
    if ws_server:
        ws_server.stop()
    if http_server:
        http_server.shutdown()

if __name__ == "__main__":
    register()