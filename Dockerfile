FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 HF_HOME=/models OMP_NUM_THREADS=4
WORKDIR /app
COPY requirements.txt .
# PyPI supplies the CUDA build on Linux. The smaller CPU image uses the CPU wheel index.
ARG TORCH_BUILD=cpu
RUN if [ "$TORCH_BUILD" = "cpu" ]; then pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu 'torch==2.14.1+cpu'; else test "$TORCH_BUILD" = "cuda"; fi \
    && pip install --no-cache-dir -r requirements.txt
COPY src/ src/
COPY data/ data/
COPY web/ web/
CMD ["python", "src/web_server.py"]
