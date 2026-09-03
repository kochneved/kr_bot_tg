import os
import uuid
import re
import logging
import asyncio
import yt_dlp

logger = logging.getLogger(__name__)

# Регулярное выражение для извлечения HTTP/HTTPS ссылок
URL_REGEX = re.compile(r'https?://[^\s<>"]+')

# Поддерживаемые платформы видео
VIDEO_DOMAINS = [
    'tiktok.com',
    'instagram.com',
    'youtube.com',
    'youtu.be',
    'vk.com',
    'vkvideo.ru',
    'x.com',
    'twitter.com',
    'pinterest.com',
    'pin.it'
]

def extract_video_url(text: str) -> str | None:
    """Ищет первую подходящую ссылку на поддерживаемый видео-сервис."""
    if not text:
        return None
    matches = URL_REGEX.findall(text)
    for match in matches:
        clean_url = match.strip()
        lower_url = clean_url.lower()
        if any(domain in lower_url for domain in VIDEO_DOMAINS):
            return clean_url
    return None

def _sync_download(url: str, output_path: str) -> dict:
    """
    Синхронное скачивание видео через yt-dlp с контролем размера.
    Для TikTok автоматически забирает видео без водяных знаков.
    """
    ydl_opts = {
        'format': 'bestvideo[filesize<48M][ext=mp4]+bestaudio[ext=m4a]/best[filesize<48M]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'outtmpl': output_path,
        'merge_output_format': 'mp4',
        'max_filesize': 150 * 1024 * 1024,  # скачиваем до 150 МБ, более 50 МБ сожмем на лету
        'quiet': True,
        'no_warnings': True,
        'noplaylist': True,
        'socket_timeout': 30,
    }
    # Проверяем наличие файла cookies для обхода блокировок Instagram
    cookie_paths = [
        os.getenv('COOKIES_PATH', ''),
        'data/cookies.txt',
        '/app/data/cookies.txt',
        'cookies.txt'
    ]
    for cp in cookie_paths:
        if cp and os.path.exists(cp):
            ydl_opts['cookiefile'] = cp
            break

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                return {'success': False, 'error': 'Не удалось получить информацию о видео'}
            
            # yt-dlp может добавить расширение к шаблону
            actual_file = output_path
            if not os.path.exists(actual_file):
                for ext in ['mp4', 'mkv', 'webm', 'mov']:
                    candidate = f"{output_path}.{ext}"
                    if os.path.exists(candidate):
                        actual_file = candidate
                        break
            
            if not os.path.exists(actual_file) or os.path.getsize(actual_file) == 0:
                return {'success': False, 'error': 'Файл не был сохранен'}
            
            title = info.get('title') or 'Видео'
            duration = int(info.get('duration') or 0)
            width = info.get('width')
            height = info.get('height')

            # Проверяем совместимость с Telegram / iOS (требуется H.264 и yuv420p)
            try:
                import ffmpeg
                probe = ffmpeg.probe(actual_file)
                video_stream = next((s for s in probe.get('streams', []) if s.get('codec_type') == 'video'), None)
                if video_stream:
                    vcodec = video_stream.get('codec_name', '').lower()
                    pix_fmt = video_stream.get('pix_fmt', '')
                    width = int(video_stream.get('width', 0)) or width
                    height = int(video_stream.get('height', 0)) or height
                    if not duration and 'duration' in video_stream:
                        try:
                            duration = int(float(video_stream['duration']))
                        except Exception:
                            pass

                    # Если кодек не H.264 (например, VP9 или AV1) — транскодируем для гарантированной работы на iOS / Telegram
                    if vcodec != 'h264' or pix_fmt != 'yuv420p':
                        logger.info(f"Обнаружен кодек {vcodec} ({pix_fmt}). Конвертирую в совместимый H.264 для iOS...")
                        transcoded_file = f"{actual_file}_compat.mp4"
                        (
                            ffmpeg
                            .input(actual_file)
                            .output(
                                transcoded_file,
                                vcodec='libx264',
                                pix_fmt='yuv420p',
                                preset='fast',
                                crf=20,
                                acodec='copy',
                                movflags='+faststart'
                            )
                            .overwrite_output()
                            .run(capture_stdout=True, capture_stderr=True)
                        )
                        if os.path.exists(transcoded_file) and os.path.getsize(transcoded_file) > 0:
                            if os.path.exists(actual_file):
                                os.remove(actual_file)
                            actual_file = transcoded_file
            except Exception as e:
                logger.warning(f"Ошибка при проверке/нормализации видеоформата: {e}")

            return {
                'success': True,
                'filepath': actual_file,
                'title': title,
                'duration': duration,
                'width': width,
                'height': height
            }
    except yt_dlp.utils.DownloadError as e:
        err_str = str(e)
        logger.warning(f"Ошибка yt-dlp при скачивании {url}: {err_str}")
        if 'instagram.com' in url.lower() and ('429' in err_str or 'login' in err_str.lower() or 'checkpoint' in err_str.lower()):
            return {
                'success': False,
                'error': 'Instagram заблокировал анонимный запрос с сервера (HTTP 429). Нужен файл cookies или прокси. TikTok и Shorts работают стабильно.'
            }
        return {'success': False, 'error': 'Не удалось скачать видео. Возможно, профиль приватный или видео удалено.'}
    except Exception as e:
        logger.error(f"Непредвиденная ошибка при скачивании {url}: {e}", exc_info=True)
        return {'success': False, 'error': str(e)}

async def download_video(url: str, temp_dir: str = "temp") -> dict:
    """Асинхронная обертка для скачивания видео."""
    os.makedirs(temp_dir, exist_ok=True)
    out_file = os.path.join(temp_dir, f"dl_{uuid.uuid4()}.mp4")
    return await asyncio.to_thread(_sync_download, url, out_file)
