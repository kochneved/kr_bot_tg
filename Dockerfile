FROM python:3.11-slim

# Установка ffmpeg для обработки видео и звука
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Отключаем буферизацию вывода python для своевременного отображения логов
ENV PYTHONUNBUFFERED=1

# Копируем и устанавливаем зависимости Python
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копируем исходный код приложения
COPY . .

# Создаем директории для монтирования БД и временных файлов конвертации
RUN mkdir -p /app/data /app/temp

CMD ["python", "bot.py"]
