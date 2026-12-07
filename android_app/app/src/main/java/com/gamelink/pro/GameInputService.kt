package com.gamelink.pro

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.graphics.Path
import android.hardware.display.DisplayManager
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.DisplayMetrics
import android.view.Display
import android.view.Surface
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import org.json.JSONArray
import org.json.JSONObject

class GameInputService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: GameInputService? = null
            private set
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private var activeStroke: GestureDescription.StrokeDescription? = null
    private var lastX = 0f
    private var lastY = 0f

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Used exclusively for user-authorized remote touch gestures.
    }

    override fun onInterrupt() {
        activeStroke = null
    }

    override fun onDestroy() {
        super.onDestroy()
        if (instance === this) {
            instance = null
        }
    }

    private fun getScreenSize(): Pair<Int, Int> {
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val rawW: Int
        val rawH: Int
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.maximumWindowMetrics.bounds
            rawW = bounds.width()
            rawH = bounds.height()
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(dm)
            rawW = dm.widthPixels
            rawH = dm.heightPixels
        }
        val dmgr = getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
        val rot = dmgr.getDisplay(Display.DEFAULT_DISPLAY)?.rotation ?: Surface.ROTATION_0
        val isLandscape = (rot == Surface.ROTATION_90 || rot == Surface.ROTATION_270)
        val minDim = minOf(rawW, rawH)
        val maxDim = maxOf(rawW, rawH)
        return if (isLandscape) Pair(maxDim, minDim) else Pair(minDim, maxDim)
    }

    fun handleCommand(json: JSONObject) {
        mainHandler.post {
            try {
                when (json.optString("type")) {
                    "tap" -> {
                        val (w, h) = getScreenSize()
                        val x = (json.optDouble("x", 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
                        val y = (json.optDouble("y", 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
                        val dur = json.optLong("dur", 28L).coerceIn(15L, 2000L)
                        dispatchTap(x, y, dur)
                    }
                    "swipe" -> {
                        val (w, h) = getScreenSize()
                        val pts = json.optJSONArray("points")
                        val dur = json.optLong("dur", 120L).coerceIn(30L, 1500L)
                        if (pts != null && pts.length() >= 2) {
                            dispatchPolySwipe(pts, w, h, dur)
                        } else {
                            val x1 = (json.optDouble("x1", 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
                            val y1 = (json.optDouble("y1", 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
                            val x2 = (json.optDouble("x2", 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
                            val y2 = (json.optDouble("y2", 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
                            dispatchLinearSwipe(x1, y1, x2, y2, dur)
                        }
                    }
                    "touch_down" -> {
                        val (w, h) = getScreenSize()
                        val x = (json.optDouble("x", 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
                        val y = (json.optDouble("y", 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
                        startLiveStroke(x, y)
                    }
                    "touch_move" -> {
                        val (w, h) = getScreenSize()
                        val x = (json.optDouble("x", 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
                        val y = (json.optDouble("y", 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
                        moveLiveStroke(x, y)
                    }
                    "touch_up" -> {
                        val (w, h) = getScreenSize()
                        val x = (json.optDouble("x", 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
                        val y = (json.optDouble("y", 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
                        endLiveStroke(x, y)
                    }
                    "key" -> {
                        when (json.optString("action")) {
                            "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
                            "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
                            "recents" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
                            "vol_up" -> adjustVolume(AudioManager.ADJUST_RAISE)
                            "vol_down" -> adjustVolume(AudioManager.ADJUST_LOWER)
                        }
                    }
                    "rotate" -> {
                        val mode = json.optInt("mode", -1)
                        applySystemRotation(mode)
                    }
                }
            } catch (_: Exception) {
                activeStroke = null
            }
        }
    }

    private fun dispatchTap(x: Float, y: Float, durationMs: Long) {
        activeStroke = null
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0, durationMs)
        dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    private fun dispatchLinearSwipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long) {
        activeStroke = null
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0, durationMs)
        dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    private fun dispatchPolySwipe(pts: JSONArray, w: Int, h: Int, durationMs: Long) {
        activeStroke = null
        val path = Path()
        for (i in 0 until pts.length()) {
            val p = pts.optJSONArray(i) ?: continue
            val x = (p.optDouble(0, 0.5) * w).toFloat().coerceIn(1f, (w - 1).toFloat())
            val y = (p.optDouble(1, 0.5) * h).toFloat().coerceIn(1f, (h - 1).toFloat())
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0, durationMs)
        dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    private fun startLiveStroke(x: Float, y: Float) {
        lastX = x
        lastY = y
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0, 25, true)
        activeStroke = stroke
        dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    private fun moveLiveStroke(x: Float, y: Float) {
        val prev = activeStroke ?: return
        val path = Path().apply {
            moveTo(lastX, lastY)
            lineTo(x, y)
        }
        lastX = x
        lastY = y
        try {
            val next = prev.continueStroke(path, 0, 25, true)
            activeStroke = next
            dispatchGesture(GestureDescription.Builder().addStroke(next).build(), null, null)
        } catch (_: Exception) {
            activeStroke = null
        }
    }

    private fun endLiveStroke(x: Float, y: Float) {
        val prev = activeStroke ?: return
        activeStroke = null
        val path = Path().apply {
            moveTo(lastX, lastY)
            lineTo(x, y)
        }
        try {
            val finalStroke = prev.continueStroke(path, 0, 20, false)
            dispatchGesture(GestureDescription.Builder().addStroke(finalStroke).build(), null, null)
        } catch (_: Exception) {
        }
    }

    private fun adjustVolume(direction: Int) {
        val audio = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, direction, AudioManager.FLAG_SHOW_UI)
    }

    private fun applySystemRotation(mode: Int) {
        if (!Settings.System.canWrite(this)) return
        try {
            if (mode == -1) {
                Settings.System.putInt(contentResolver, Settings.System.ACCELEROMETER_ROTATION, 1)
            } else {
                Settings.System.putInt(contentResolver, Settings.System.ACCELEROMETER_ROTATION, 0)
                Settings.System.putInt(contentResolver, Settings.System.USER_ROTATION, mode.coerceIn(0, 3))
            }
        } catch (_: Exception) {
        }
    }
}
