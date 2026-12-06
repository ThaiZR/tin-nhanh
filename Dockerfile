# Chạy "Tin Nhanh Chính Thống" trên máy chủ đám mây (Render, Koyeb, VPS...).
# Bản chạy trên máy tính cá nhân không cần tệp này. Máy chủ tự đọc cổng từ biến PORT.
FROM python:3.12-slim

# ICT-7 = giờ Việt Nam (UTC+7), chỉ dùng cho mốc giờ trong nhật ký.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=7860 \
    TZ=ICT-7

# Chạy bằng người dùng thường (không dùng root) cho an toàn.
RUN useradd -m -u 1000 user
USER user
WORKDIR /home/user/app

COPY --chown=user:user server.py sources.json ./
COPY --chown=user:user public ./public

EXPOSE 7860
CMD ["python", "server.py", "--no-browser"]
