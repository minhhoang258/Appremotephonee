============================================================
  GAMELINK PRO v2.1 — BỘ APP CHƠI GAME RIÊNG (KHÔNG CẦN ADB)
============================================================

ĐÃ SỬA TOÀN BỘ LỖI BIÊN DỊCH & TỐI ƯU ANDROID 14 / HYPEROS:
- Sửa lỗi biên dịch Kotlin Okio ByteString (toByteString) để GitHub Actions build ra tích xanh.
- Tối ưu giữ nguyên VirtualDisplay khi xoay ngang/dọc (tránh văng trên Android 14 / Redmi Note 13 Pro).
- Đồng bộ chuẩn tọa độ cảm ứng khi xoay màn hình trong Service.
- Đính kèm sẵn file COPY_VAO_GITHUB_WORKFLOW.txt ngay ngoài cùng để dán lên GitHub trong 10 giây.

CÁCH TẠO KHO CHỨA MỚI & XUẤT FILE .APK (3 BƯỚC):
------------------------------------------------------------
1. Tạo 1 kho chứa mới (New repository) trên github.com (VD: gamelink-v21).
2. Bấm "uploading an existing file" -> kéo thả 2 thư mục "android_app" và
   "pc_client" vào -> bấm "Commit changes".
   (Không cần kéo .github vì web GitHub chặn kéo thả thư mục ẩn).
3. Bấm "Add file" -> "Create new file":
   - Gõ tên file: .github/workflows/build_apk.yml
   - Mở file "COPY_VAO_GITHUB_WORKFLOW.txt" trên máy, copy toàn bộ dán vào.
   - Bấm "Commit changes..." -> "Commit changes".
4. Chuyển sang tab "Actions" -> chờ 2-3 phút hiện tích xanh -> bấm vào dòng đó
   -> kéo xuống cuối mục "Artifacts" tải "GameLinkPro-Android-APK" -> giải nén
   lấy app-debug.apk gửi sang điện thoại cài đặt.

CÁCH CHẠY TRÊN PC:
------------------------------------------------------------
- Vào thư mục pc_client/ -> nhấp đúp "Chay_GameLink_PC.bat".
- Nếu ở mạng công ty chặn LAN: bấm "Bật Tunnel" trên giao diện PC để lấy link
  trycloudflare.com, rồi nhập link đó + Mã PIN 6 số vào app GameLink Pro trên ĐT.
