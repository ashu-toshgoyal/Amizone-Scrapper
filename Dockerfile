FROM mcr.microsoft.com/playwright/python:v1.50.0-noble

WORKDIR /app

COPY requirement.txt .
RUN python3 -m pip install --no-cache-dir --break-system-packages -r requirement.txt

COPY . .

EXPOSE 10000

CMD ["sh", "-c", "xvfb-run --auto-servernum --server-args='-screen 0 1280x800x24' python3 -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-10000}"]