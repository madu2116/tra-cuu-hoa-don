import os
from dotenv import load_dotenv

load_dotenv()

# Website
LOGIN_URL = os.getenv("LOGIN_URL", "")

# Paths
OUTPUT_DIR = os.getenv("OUTPUT_DIR", "output")
MERGED_OUTPUT = os.getenv("MERGED_OUTPUT", "merged_output.pdf")

# Playwright
HEADLESS = os.getenv("HEADLESS", "false").lower() == "true"
SLOW_MO = int(os.getenv("SLOW_MO", "100"))

# Browser channel — để rỗng = dùng Chromium riêng của Playwright (mặc định, dùng
# trong Docker). Đặt "chrome" để dùng Google Chrome đã cài sẵn trên máy (bản
# portable Windows) — bỏ qua việc phải tải/đóng gói Chromium riêng (~300MB).
BROWSER_CHANNEL = os.getenv("BROWSER_CHANNEL", "").strip() or None

# CAPTCHA retry
CAPTCHA_MAX_RETRY = 3

