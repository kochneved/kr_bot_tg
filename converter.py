import ffmpeg
import os
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def process_video_to_circle(input_path: str, output_path: str, resolution: int = 400):
    """
    Конвертирует видео в кружок, автоматически обрезая центр.
    Корректно обрабатывает файлы без звуковой дорожки.
    """
    if not os.path.exists(input_path):
        logging.error(f"Файл не найден: {input_path}")
        return False

    logging.info(f"Начинаю обработку видео: {input_path}")
    try:
        # Узнаем размеры видео и проверяем наличие аудио
        probe = ffmpeg.probe(input_path)
        video_info = next(s for s in probe['streams'] if s['codec_type'] == 'video')
        # Проверяем, есть ли в файле аудиопоток
        has_audio = any(s['codec_type'] == 'audio' for s in probe['streams'])
        
        # Размер стороны квадрата равен меньшей из сторон видео
        side = min(int(video_info['width']), int(video_info['height']))

        stream = ffmpeg.input(input_path)
        
        video = (
            stream.video
            # Эта формула FFmpeg идеально вырезает квадрат из центра любого видео
            .crop('(in_w-min(in_w,in_h))/2', '(in_h-min(in_w,in_h))/2', side, side)
            .filter('scale', width=resolution, height=resolution)
        )
        
        logging.info("Запуск FFmpeg для конвертации...")

        if has_audio:
            logging.info("Обнаружена аудиодорожка. Конвертирую вместе с аудио.")
            audio = stream.audio
            (
                ffmpeg
                .output(video, audio, output_path,
                        vcodec='libx264', acodec='aac', pix_fmt='yuv420p',
                        crf=23, preset='medium', shortest=None)
                .overwrite_output()
                .run(capture_stdout=True, capture_stderr=True)
            )
        else:
            logging.info("Аудиодорожка не найдена. Конвертирую только видео.")
            (
                ffmpeg
                .output(video, output_path,
                        vcodec='libx264', pix_fmt='yuv420p',
                        crf=23, preset='medium', an=None) # an=None отключает аудио в выводе
                .overwrite_output()
                .run(capture_stdout=True, capture_stderr=True)
            )

        logging.info(f"Видео успешно сконвертировано и сохранено в: {output_path}")
        return True

    except ffmpeg.Error as e:
        logging.error("Ошибка FFmpeg:\n" + e.stderr.decode('utf-8'))
        return False
    except Exception as e:
        logging.error(f"Произошла непредвиденная ошибка: {e}", exc_info=True)
        return False
