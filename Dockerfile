FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 HF_HOME=/models OMP_NUM_THREADS=4
WORKDIR /app
COPY requirements.txt .
# Install CPU PyTorch first so a standard Docker host can run the text encoder.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu 'torch==2.14.1+cpu' \
    && pip install --no-cache-dir -r requirements.txt
COPY src/ src/
COPY data/ data/
COPY web/ web/
CMD ["python", "src/web_server.py"]
