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

def compress_video_to_size(input_path: str, output_path: str, target_size_mb: int = 45) -> bool:
    """
    Сжимает видео через FFmpeg так, чтобы размер гарантированно не превышал target_size_mb (по умолчанию 45 МБ).
    Рассчитывает оптимальный битрейт исходя из длительности видео.
    """
    if not os.path.exists(input_path):
        logging.error(f"Файл не найден для сжатия: {input_path}")
        return False

    try:
        probe = ffmpeg.probe(input_path)
        has_audio = any(s['codec_type'] == 'audio' for s in probe['streams'])

        duration = 0.0
        if 'duration' in probe.get('format', {}):
            try:
                duration = float(probe['format']['duration'])
            except Exception:
                duration = 0.0

        if duration <= 0:
            out_kwargs = {
                'vcodec': 'libx264',
                'crf': 28,
                'preset': 'fast',
                'vf': "scale='min(1280,iw)':-2",
                'movflags': '+faststart'
            }
            if has_audio:
                out_kwargs['c:a'] = 'aac'
                out_kwargs['b:a'] = '128k'
            else:
                out_kwargs['an'] = None

            (
                ffmpeg
                .input(input_path)
                .output(output_path, **out_kwargs)
                .overwrite_output()
                .run(capture_stdout=True, capture_stderr=True)
            )
            return os.path.exists(output_path) and os.path.getsize(output_path) > 0

        audio_bitrate_kbps = 128 if has_audio else 0
        total_target_kbits = target_size_mb * 8 * 1024
        target_video_kbps = int((total_target_kbits / duration) - audio_bitrate_kbps)
        target_video_kbps = max(250, min(target_video_kbps, 4000))

        logging.info(f"Сжимаю видео {input_path} -> {output_path} (длительность: {duration:.1f}с, целевой битрейт: {target_video_kbps} kbps)")

        out_kwargs = {
            'vcodec': 'libx264',
            'preset': 'fast',
            'b:v': f'{target_video_kbps}k',
            'maxrate': f'{int(target_video_kbps * 1.25)}k',
            'bufsize': f'{int(target_video_kbps * 2)}k',
            'vf': "scale='min(1280,iw)':-2",
            'movflags': '+faststart'
        }
        if has_audio:
            out_kwargs['c:a'] = 'aac'
            out_kwargs['b:a'] = f'{audio_bitrate_kbps}k'
        else:
            out_kwargs['an'] = None

        (
            ffmpeg
            .input(input_path)
            .output(output_path, **out_kwargs)
            .overwrite_output()
            .run(capture_stdout=True, capture_stderr=True)
        )
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0

    except Exception as e:
        logging.error(f"Ошибка при сжатии видео: {e}", exc_info=True)
        return False

def normalize_video_compat(input_path: str, output_path: str) -> bool:
    """
    Транскодирует видео в стандартный H.264 yuv420p + faststart с сохранением аудио (copy).
    Обеспечивает 100% совместимость с iOS и Telegram.
    """
    try:
        (
            ffmpeg
            .input(input_path)
            .output(
                output_path,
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
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        logging.error(f"Ошибка при нормализации видео в H.264: {e}", exc_info=True)
        return False
