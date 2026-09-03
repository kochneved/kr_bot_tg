import ffmpeg
import os
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def process_video_to_circle(input_path: str, output_path: str, resolution: int = 640, crf: int = 20, preset: str = 'fast', max_duration: int = 60):
    """
    Конвертирует видео в кружок, автоматически обрезая центр.
    Повышено качество (640x640, CRF 20, Lanczos) и нормализован/усилен звук (EBU R128 loudnorm, 192k AAC).
    При превышении max_duration (по умолчанию 60 сек) автоматически обрезает первые 60 секунд.
    Корректно обрабатывает файлы без звуковой дорожки.
    """
    if not os.path.exists(input_path):
        logging.error(f"Файл не найден: {input_path}")
        return False

    logging.info(f"Начинаю обработку видео: {input_path} (качество: {resolution}x{resolution}, crf: {crf})")
    try:
        # Узнаем размеры видео и проверяем наличие аудио
        probe = ffmpeg.probe(input_path)
        video_info = next(s for s in probe['streams'] if s['codec_type'] == 'video')
        # Проверяем, есть ли в файле аудиопоток
        has_audio = any(s['codec_type'] == 'audio' for s in probe['streams'])
        
        # Длительность видео
        duration_val = 0.0
        try:
            if 'duration' in video_info:
                duration_val = float(video_info['duration'])
            elif 'duration' in probe.get('format', {}):
                duration_val = float(probe['format']['duration'])
        except Exception:
            duration_val = 0.0

        # Ограничение длительности для Telegram Video Note (макс 60 секунд)
        duration_limit_kwargs = {'t': max_duration} if (max_duration > 0 and duration_val > max_duration) else {}

        # Размер стороны квадрата равен меньшей из сторон видео
        side = min(int(video_info['width']), int(video_info['height']))

        stream = ffmpeg.input(input_path)
        
        video = (
            stream.video
            # Формула FFmpeg идеально вырезает квадрат из центра любого видео
            .crop('(in_w-min(in_w,in_h))/2', '(in_h-min(in_w,in_h))/2', side, side)
            .filter('scale', width=resolution, height=resolution, flags='lanczos')
        )
        
        logging.info("Запуск FFmpeg для конвертации...")

        if has_audio:
            logging.info("Обнаружена аудиодорожка. Применяю нормализацию и усиление звука (loudnorm)...")
            try:
                # loudnorm выравнивает громкость под мобильные стандарты (-14 LUFS) и защищает от клиппинга
                audio = stream.audio.filter('loudnorm', I=-14, TP=-1.5, LRA=11)
                (
                    ffmpeg
                    .output(
                        video, audio, output_path,
                        vcodec='libx264', acodec='aac', pix_fmt='yuv420p',
                        crf=crf, preset=preset, maxrate='2500k', bufsize='5000k',
                        movflags='+faststart', **{'b:a': '192k', 'ar': '48000', 'shortest': None, **duration_limit_kwargs}
                    )
                    .overwrite_output()
                    .run(capture_stdout=True, capture_stderr=True)
                )
            except ffmpeg.Error as norm_err:
                logging.warning(f"Ошибка применения loudnorm ({norm_err}), выполняю без нормализации звука...")
                audio = stream.audio
                (
                    ffmpeg
                    .output(
                        video, audio, output_path,
                        vcodec='libx264', acodec='aac', pix_fmt='yuv420p',
                        crf=crf, preset=preset, maxrate='2500k', bufsize='5000k',
                        movflags='+faststart', **{'b:a': '192k', 'ar': '48000', 'shortest': None, **duration_limit_kwargs}
                    )
                    .overwrite_output()
                    .run(capture_stdout=True, capture_stderr=True)
                )
        else:
            logging.info("Аудиодорожка не найдена. Конвертирую только видео.")
            (
                ffmpeg
                .output(
                    video, output_path,
                    vcodec='libx264', pix_fmt='yuv420p',
                    crf=crf, preset=preset, maxrate='2500k', bufsize='5000k',
                    movflags='+faststart', an=None,
                    **duration_limit_kwargs
                )
                .overwrite_output()
                .run(capture_stdout=True, capture_stderr=True)
            )

        logging.info(f"Видео успешно сконвертировано и сохранено в: {output_path}")
        return True

    except ffmpeg.Error as e:
        err_msg = e.stderr.decode('utf-8') if e.stderr else str(e)
        logging.error("Ошибка FFmpeg:\n" + err_msg)
        return False
    except Exception as e:
        logging.error(f"Произошла непредвиденная ошибка: {e}", exc_info=True)
        return False
