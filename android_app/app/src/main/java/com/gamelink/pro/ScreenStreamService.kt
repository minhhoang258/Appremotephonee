package com.gamelink.pro

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.DisplayMetrics
import android.view.Display
import android.view.Surface
import android.view.WindowManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class ScreenStreamService : Service() {

    companion object {
        const val ACTION_START = "com.gamelink.pro.ACTION_START"
        const val ACTION_STOP = "com.gamelink.pro.ACTION_STOP"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_DATA = "data"
        const val EXTRA_URL = "url"
        const val EXTRA_PIN = "pin"
        const val EXTRA_MAX_SIZE = "max_size"
        const val EXTRA_BITRATE = "bitrate"
        const val EXTRA_FPS = "fps"

        private const val CHANNEL_ID = "gamelink_stream_channel"
        private const val NOTIF_ID = 2026

        @Volatile
        var isRunning = false
            private set

        @Volatile
        var statusText = "Chưa kết nối"
            private set

        @Volatile
        var onStatusChanged: ((String) -> Unit)? = null
    }

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var mediaCodec: MediaCodec? = null
    private var inputSurface: Surface? = null

    private var encoderThread: HandlerThread? = null
    private var encoderHandler: Handler? = null
    private var drainThread: Thread? = null

    private var wsClient: OkHttpClient? = null
    private var webSocket: WebSocket? = null

    private val running = AtomicBoolean(false)
    private val wsOpen = AtomicBoolean(false)

    private var serverUrl = ""
    private var pinCode = ""
    private var maxSize = 1280
    private var bitrateBps = 8_000_000
    private var targetFps = 60

    private var lastRotation = -1
    private var encWidth = 720
    private var encHeight = 1280
    @Volatile
    private var codecConfigBytes: ByteArray? = null

    private var displayManager: DisplayManager? = null
    private val displayListener = object : DisplayManager.DisplayListener {
        override fun onDisplayAdded(displayId: Int) {}
        override fun onDisplayRemoved(displayId: Int) {}
        override fun onDisplayChanged(displayId: Int) {
            if (displayId == Display.DEFAULT_DISPLAY && running.get()) {
                val rot = currentDisplayRotation()
                if (rot != lastRotation) {
                    lastRotation = rot
                    encoderHandler?.post { restartEncoderForNewOrientation() }
                }
            }
        }
    }

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            updateStatus("Hệ thống đã dừng chia sẻ màn hình")
            stopEverything()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopEverything()
                return START_NOT_STICKY
            }
            ACTION_START -> {
                val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
                val data: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(EXTRA_DATA, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(EXTRA_DATA)
                }
                if (resultCode != Activity.RESULT_OK || data == null) {
                    updateStatus("Chưa được cấp quyền ghi màn hình")
                    stopSelf()
                    return START_NOT_STICKY
                }

                serverUrl = intent.getStringExtra(EXTRA_URL) ?: ""
                pinCode = intent.getStringExtra(EXTRA_PIN) ?: ""
                maxSize = intent.getIntExtra(EXTRA_MAX_SIZE, 1280)
                bitrateBps = intent.getIntExtra(EXTRA_BITRATE, 8_000_000)
                targetFps = intent.getIntExtra(EXTRA_FPS, 60)

                startForegroundNotification()
                startSession(resultCode, data)
            }
        }
        return START_NOT_STICKY
    }

    private fun startForegroundNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "GameLink Pro Streaming",
                NotificationManager.IMPORTANCE_LOW
            )
            nm.createNotificationChannel(ch)
        }

        val stopIntent = Intent(this, ScreenStreamService::class.java).apply { action = ACTION_STOP }
        val stopPending = PendingIntent.getService(
            this, 0, stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val openIntent = Intent(this, MainActivity::class.java)
        val openPending = PendingIntent.getActivity(
            this, 1, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notif: Notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("GameLink Pro đang chiếu màn hình")
            .setContentText("Đang kết nối tới PC — Bấm 'Dừng' để ngắt ngay")
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setOngoing(true)
            .setContentIntent(openPending)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Dừng", stopPending)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ServiceCompat.startForeground(
                this,
                NOTIF_ID,
                notif,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
            )
        } else {
            startForeground(NOTIF_ID, notif)
        }
    }

    private fun startSession(resultCode: Int, data: Intent) {
        stopEncoderOnly(releaseDisplay = true)
        running.set(true)
        isRunning = true

        encoderThread = HandlerThread("GameLinkEncoder").apply { start() }
        encoderHandler = Handler(encoderThread!!.looper)

        val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        mediaProjection = mpm.getMediaProjection(resultCode, data)
        mediaProjection?.registerCallback(projectionCallback, encoderHandler)

        displayManager = getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
        lastRotation = currentDisplayRotation()
        displayManager?.registerDisplayListener(displayListener, encoderHandler)

        connectWebSocket()
    }

    private fun buildWsUrl(raw: String, pin: String): String {
        var u = raw.trim().removeSuffix("/")
        u = when {
            u.startsWith("https://", true) -> "wss://" + u.substring(8)
            u.startsWith("http://", true) -> "ws://" + u.substring(7)
            u.startsWith("wss://", true) || u.startsWith("ws://", true) -> u
            else -> "ws://$u"
        }
        return "$u/ws/phone?pin=$pin"
    }

    private fun connectWebSocket() {
        val fullUrl = buildWsUrl(serverUrl, pinCode)
        updateStatus("Đang kết nối tới PC...")

        wsClient = OkHttpClient.Builder()
            .pingInterval(10, TimeUnit.SECONDS)
            .connectTimeout(12, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .build()

        val req = Request.Builder().url(fullUrl).build()
        webSocket = wsClient!!.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                wsOpen.set(true)
                updateStatus("Đã kết nối PC! Đang phát HD ${targetFps}fps...")
                encoderHandler?.post { startEncoderAndVirtualDisplay() }
            }

            override fun onMessage(ws: WebSocket, text: String) {
                try {
                    val obj = JSONObject(text)
                    when (obj.optString("type")) {
                        "request_keyframe" -> requestSyncFrame()
                        "ping" -> {
                            val pong = JSONObject().put("type", "pong").put("t", obj.optLong("t"))
                            ws.send(pong.toString())
                        }
                        "error" -> {
                            updateStatus("Lỗi từ PC: ${obj.optString("msg")}")
                        }
                        else -> {
                            GameInputService.instance?.handleCommand(obj)
                        }
                    }
                } catch (_: Exception) {
                }
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                wsOpen.set(false)
                updateStatus("Mất kết nối: ${t.message ?: "Không tới được PC"}")
                stopEverything()
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                wsOpen.set(false)
                updateStatus("Đã ngắt kết nối ($reason)")
                stopEverything()
            }
        })
    }

    private fun currentDisplayRotation(): Int {
        val dm = displayManager ?: (getSystemService(Context.DISPLAY_SERVICE) as DisplayManager)
        return dm.getDisplay(Display.DEFAULT_DISPLAY)?.rotation ?: Surface.ROTATION_0
    }

    private fun computeEncoderDimensions(): Pair<Int, Int> {
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val rawW: Int
        val rawH: Int
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val b = wm.maximumWindowMetrics.bounds
            rawW = b.width()
            rawH = b.height()
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(dm)
            rawW = dm.widthPixels
            rawH = dm.heightPixels
        }

        val rot = currentDisplayRotation()
        val isLandscape = (rot == Surface.ROTATION_90 || rot == Surface.ROTATION_270)
        val minDim = minOf(rawW, rawH)
        val maxDim = maxOf(rawW, rawH)
        val realW = if (isLandscape) maxDim else minDim
        val realH = if (isLandscape) minDim else maxDim

        val longEdge = maxOf(realW, realH)
        val scale = if (maxSize > 0 && longEdge > maxSize) maxSize.toFloat() / longEdge else 1f
        val w = (((realW * scale).toInt() + 8) / 16) * 16
        val h = (((realH * scale).toInt() + 8) / 16) * 16
        return Pair(w.coerceAtLeast(320), h.coerceAtLeast(320))
    }

    private fun startEncoderAndVirtualDisplay() {
        if (!running.get() || mediaProjection == null) return
        stopEncoderOnly(releaseDisplay = false)

        val (w, h) = computeEncoderDimensions()
        encWidth = w
        encHeight = h
        codecConfigBytes = null

        val meta = JSONObject()
            .put("type", "meta")
            .put("width", encWidth)
            .put("height", encHeight)
            .put("fps", targetFps)
            .put("rotation", currentDisplayRotation())
            .put("model", Build.MODEL)
        webSocket?.send(meta.toString())

        val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, encWidth, encHeight).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, bitrateBps)
            setInteger(MediaFormat.KEY_FRAME_RATE, targetFps)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2)
            setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_VBR)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
            }
            setInteger(MediaFormat.KEY_PRIORITY, 0)
            setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100_000L)
        }

        try {
            val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            val surface = codec.createInputSurface()
            codec.start()

            mediaCodec = codec
            inputSurface = surface

            val dpi = resources.displayMetrics.densityDpi
            if (virtualDisplay == null) {
                virtualDisplay = mediaProjection!!.createVirtualDisplay(
                    "GameLinkDisplay",
                    encWidth,
                    encHeight,
                    dpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                    surface,
                    null,
                    encoderHandler
                )
            } else {
                virtualDisplay!!.resize(encWidth, encHeight, dpi)
                virtualDisplay!!.surface = surface
            }

            startDrainLoop(codec)
        } catch (e: Exception) {
            updateStatus("Lỗi khởi tạo bộ nén H.264: ${e.message}")
            stopEverything()
        }
    }

    private fun restartEncoderForNewOrientation() {
        if (!running.get() || !wsOpen.get()) return
        startEncoderAndVirtualDisplay()
    }

    private fun requestSyncFrame() {
        try {
            val b = Bundle().apply { putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0) }
            mediaCodec?.setParameters(b)
        } catch (_: Exception) {
        }
    }

    private fun startDrainLoop(codec: MediaCodec) {
        val t = Thread {
            val info = MediaCodec.BufferInfo()
            while (running.get() && mediaCodec === codec) {
                try {
                    val outIdx = codec.dequeueOutputBuffer(info, 25_000L)
                    if (outIdx >= 0) {
                        val buf = codec.getOutputBuffer(outIdx)
                        if (buf != null && info.size > 0 && wsOpen.get()) {
                            buf.position(info.offset)
                            buf.limit(info.offset + info.size)
                            val raw = ByteArray(info.size)
                            buf.get(raw)

                            val isConfig = (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0
                            val isKey = (info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0

                            if (isConfig) {
                                codecConfigBytes = raw
                                sendVideoPacket(0x01, raw)
                            } else {
                                val queueSize = webSocket?.queueSize() ?: 0L
                                if (isKey) {
                                    val cfg = codecConfigBytes
                                    val payload = if (cfg != null) cfg + raw else raw
                                    sendVideoPacket(0x02, payload)
                                } else if (queueSize < 1_500_000L) {
                                    sendVideoPacket(0x03, raw)
                                }
                            }
                        }
                        codec.releaseOutputBuffer(outIdx, false)
                    }
                } catch (_: Exception) {
                    break
                }
            }
        }
        drainThread = t
        t.start()
    }

    private fun sendVideoPacket(packetType: Int, data: ByteArray) {
        val ts = System.currentTimeMillis()
        val packet = ByteArray(9 + data.size)
        packet[0] = packetType.toByte()
        ByteBuffer.wrap(packet, 1, 8).order(ByteOrder.BIG_ENDIAN).putLong(ts)
        System.arraycopy(data, 0, packet, 9, data.size)
        webSocket?.send(packet.toByteString())
    }

    private fun stopEncoderOnly(releaseDisplay: Boolean) {
        if (releaseDisplay) {
            try { virtualDisplay?.release() } catch (_: Exception) {}
            virtualDisplay = null
        } else {
            try { virtualDisplay?.surface = null } catch (_: Exception) {}
        }
        val oldCodec = mediaCodec
        mediaCodec = null
        try { oldCodec?.stop() } catch (_: Exception) {}
        try { oldCodec?.release() } catch (_: Exception) {}
        try { inputSurface?.release() } catch (_: Exception) {}
        inputSurface = null
        try { drainThread?.join(200) } catch (_: Exception) {}
        drainThread = null
    }

    private fun stopEverything() {
        if (!running.getAndSet(false)) {
            isRunning = false
            stopSelf()
            return
        }
        isRunning = false
        wsOpen.set(false)

        try { displayManager?.unregisterDisplayListener(displayListener) } catch (_: Exception) {}
        stopEncoderOnly(releaseDisplay = true)
        try { mediaProjection?.unregisterCallback(projectionCallback) } catch (_: Exception) {}
        try { mediaProjection?.stop() } catch (_: Exception) {}
        mediaProjection = null

        try { webSocket?.close(1000, "User stopped") } catch (_: Exception) {}
        webSocket = null
        try { wsClient?.dispatcher?.executorService?.shutdown() } catch (_: Exception) {}
        wsClient = null

        try { encoderThread?.quitSafely() } catch (_: Exception) {}
        encoderThread = null
        encoderHandler = null

        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun updateStatus(msg: String) {
        statusText = msg
        onStatusChanged?.invoke(msg)
    }

    override fun onDestroy() {
        super.onDestroy()
        stopEverything()
    }
}
