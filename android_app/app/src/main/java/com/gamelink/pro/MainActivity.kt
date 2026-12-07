package com.gamelink.pro

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

class MainActivity : AppCompatActivity() {

    private lateinit var tvStatus: TextView
    private lateinit var tvPermInfo: TextView
    private lateinit var etServerUrl: EditText
    private lateinit var etPin: EditText
    private lateinit var spResolution: Spinner
    private lateinit var spBitrate: Spinner
    private lateinit var spFps: Spinner

    private val resValues = intArrayOf(1280, 1920, 960)
    private val resLabels = arrayOf("1280p (HD - Siêu mượt)", "1920p (Full HD)", "960p (Siêu nhẹ)")

    private val bitrateValues = intArrayOf(6_000_000, 10_000_000, 14_000_000, 4_000_000)
    private val bitrateLabels = arrayOf("6 Mbps (Ổn định)", "10 Mbps (Nét HD)", "14 Mbps (Cực nét)", "4 Mbps (Mạng yếu)")

    private val fpsValues = intArrayOf(60, 30)
    private val fpsLabels = arrayOf("60 FPS (Mượt chơi game)", "30 FPS (Tiết kiệm băng thông)")

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK && result.data != null) {
            val url = etServerUrl.text.toString().trim()
            val pin = etPin.text.toString().trim()
            savePrefs(url, pin)

            val resIdx = spResolution.selectedItemPosition.coerceIn(0, resValues.lastIndex)
            val bitIdx = spBitrate.selectedItemPosition.coerceIn(0, bitrateValues.lastIndex)
            val fpsIdx = spFps.selectedItemPosition.coerceIn(0, fpsValues.lastIndex)

            val svc = Intent(this, ScreenStreamService::class.java).apply {
                action = ScreenStreamService.ACTION_START
                putExtra(ScreenStreamService.EXTRA_RESULT_CODE, result.resultCode)
                putExtra(ScreenStreamService.EXTRA_DATA, result.data)
                putExtra(ScreenStreamService.EXTRA_URL, url)
                putExtra(ScreenStreamService.EXTRA_PIN, pin)
                putExtra(ScreenStreamService.EXTRA_MAX_SIZE, resValues[resIdx])
                putExtra(ScreenStreamService.EXTRA_BITRATE, bitrateValues[bitIdx])
                putExtra(ScreenStreamService.EXTRA_FPS, fpsValues[fpsIdx])
            }
            ContextCompat.startForegroundService(this, svc)
        } else {
            Toast.makeText(this, "Bạn đã hủy quyền chiếu màn hình.", Toast.LENGTH_SHORT).show()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        tvStatus = findViewById(R.id.tvStatus)
        tvPermInfo = findViewById(R.id.tvPermInfo)
        etServerUrl = findViewById(R.id.etServerUrl)
        etPin = findViewById(R.id.etPin)
        spResolution = findViewById(R.id.spResolution)
        spBitrate = findViewById(R.id.spBitrate)
        spFps = findViewById(R.id.spFps)

        setupSpinner(spResolution, resLabels)
        setupSpinner(spBitrate, bitrateLabels)
        setupSpinner(spFps, fpsLabels)

        val prefs = getSharedPreferences("gamelink_prefs", Context.MODE_PRIVATE)
        etServerUrl.setText(prefs.getString("url", ""))
        etPin.setText(prefs.getString("pin", ""))

        findViewById<Button>(R.id.btnAccessibility).setOnClickListener {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }

        findViewById<Button>(R.id.btnWriteSettings).setOnClickListener {
            val i = Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS, Uri.parse("package:$packageName"))
            startActivity(i)
        }

        findViewById<Button>(R.id.btnStart).setOnClickListener {
            val url = etServerUrl.text.toString().trim()
            val pin = etPin.text.toString().trim()
            if (url.isEmpty()) {
                Toast.makeText(this, "Hãy nhập IP PC hoặc link Tunnel trước!", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            if (pin.length != 6) {
                Toast.makeText(this, "Hãy nhập đủ 6 chữ số mã PIN hiển thị trên PC!", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            projectionLauncher.launch(mpm.createScreenCaptureIntent())
        }

        findViewById<Button>(R.id.btnStop).setOnClickListener {
            val svc = Intent(this, ScreenStreamService::class.java).apply {
                action = ScreenStreamService.ACTION_STOP
            }
            startService(svc)
        }

        ScreenStreamService.onStatusChanged = { msg ->
            runOnUiThread { tvStatus.text = "Trạng thái: $msg" }
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED
            ) {
                ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 100)
            }
        }
    }

    private fun setupSpinner(spinner: Spinner, items: Array<String>) {
        val adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, items)
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        spinner.adapter = adapter
    }

    private fun savePrefs(url: String, pin: String) {
        getSharedPreferences("gamelink_prefs", Context.MODE_PRIVATE)
            .edit()
            .putString("url", url)
            .putString("pin", pin)
            .apply()
    }

    override fun onResume() {
        super.onResume()
        val accOn = GameInputService.instance != null
        val writeOn = Settings.System.canWrite(this)
        tvPermInfo.text = "Quyền chạm (Trợ năng): ${if (accOn) "ĐÃ BẬT ✓" else "Chưa bật"}  |  Quyền xoay ĐT: ${if (writeOn) "ĐÃ BẬT ✓" else "Chưa bật"}"
        tvStatus.text = "Trạng thái: ${ScreenStreamService.statusText}"
    }

    override fun onDestroy() {
        super.onDestroy()
        ScreenStreamService.onStatusChanged = null
    }
}
