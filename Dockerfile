FROM python:3.13-slim

WORKDIR /app

# 安装系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# 先复制依赖文件，利用Docker缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 设置HuggingFace镜像
ENV HF_ENDPOINT=https://hf-mirror.com

# 复制项目代码
COPY . .

# 暴露端口
EXPOSE 8000 7860

# 默认启动API服务
CMD ["python", "api.py"]
