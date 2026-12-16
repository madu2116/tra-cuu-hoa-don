# Base image có sẵn Python + Chromium cho Playwright
FROM mcr.microsoft.com/playwright/python:v1.50.0-jammy

WORKDIR /app

# Cài font Times New Roman thật (Microsoft core fonts) — invoice.html chỉ định
# font-family: "Times New Roman", nhưng Linux không có font này mặc định nên
# Chromium tự thay bằng font serif khác (Liberation Serif/DejaVu Serif), khác
# hẳn giao diện gốc (thiết kế cho Windows có Times New Roman thật).
RUN echo "ttf-mscorefonts-installer msttcorefonts/accepted-mscorefonts-eula select true" | debconf-set-selections \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ttf-mscorefonts-installer \
    && fc-cache -f -v \
    && rm -rf /var/lib/apt/lists/*

# Cài dependencies Python trước (cache layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Cài Chromium cho Playwright
RUN playwright install chromium

# Copy toàn bộ source
COPY . .

# Tạo thư mục output
RUN mkdir -p output

EXPOSE 8000

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
