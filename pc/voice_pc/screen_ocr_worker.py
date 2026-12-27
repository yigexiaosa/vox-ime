import argparse
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter

if __name__ == '__main__':
    raw_in, raw_out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr

import numpy as np

from .screen_ocr import (configure_det_max_side, read_frame, run_near_caret_ocr,
                         select_screen_content, write_frame)

CUDA_PROVIDER = 'CUDAExecutionProvider'


def build_cuda_ocr(mem_limit_mb):
    import onnxruntime as ort

    ort.preload_dlls(cuda=True, cudnn=True, msvc=True)
    if CUDA_PROVIDER not in ort.get_available_providers():
        raise RuntimeError('CUDA provider unavailable')

    from rapidocr_onnxruntime import RapidOCR
    from rapidocr_onnxruntime.utils.infer_engine import OrtInferSession

    cuda_options = {
        'device_id': 0,
        'gpu_mem_limit': max(128, mem_limit_mb // 2) * 1024 * 1024,
        'arena_extend_strategy': 'kSameAsRequested',
        'cudnn_conv_algo_search': 'HEURISTIC',
        'do_copy_in_default_stream': True,
    }

    def providers(session):
        session.use_cuda = session._check_cuda()
        session.use_directml = False
        result = [('CPUExecutionProvider', {'arena_extend_strategy': 'kSameAsRequested'})]
        if session.use_cuda:
            result.insert(0, (CUDA_PROVIDER, cuda_options))
        return result

    # RapidOCR 1.4.4 hardcodes exhaustive cuDNN tuning for each new line width.
    original = OrtInferSession._get_ep_list
    OrtInferSession._get_ep_list = providers
    try:
        ocr = RapidOCR(det_use_cuda=True, rec_use_cuda=True, cls_use_cuda=False, use_cls=False,
                       det_limit_type='max', det_limit_side_len=960, rec_batch_num=6,
                       intra_op_num_threads=2, inter_op_num_threads=1)
    finally:
        OrtInferSession._get_ep_list = original
    for session in (ocr.text_det.infer.session, ocr.text_rec.session.session):
        if session.get_providers()[0] != CUDA_PROVIDER:
            raise RuntimeError('CUDA session initialization failed')
    configure_det_max_side(ocr)
    return ocr


def recognize(engine, stream, header):
    height, width, channels = header['h'], header['w'], header['c']
    if not (0 < height <= 1200 and 0 < width <= 1300 and channels == 3):
        raise ValueError('Invalid OCR frame dimensions')
    image = np.frombuffer(stream.read(height * width * channels), dtype=np.uint8).reshape(height, width, channels)
    started = perf_counter()
    geometry = header['crop_rect'], header['caret_pos'], header['scale']
    items = run_near_caret_ocr(engine, image, *geometry, header['max_boxes'])
    text, terms = select_screen_content(items, *geometry, header['max_chars'])
    return {'ok': True, 'pid': os.getpid(), 'text': text, 'terms': terms, 'provider': CUDA_PROVIDER,
            'elapsed_ms': round((perf_counter() - started) * 1000, 1)}


def main(source, destination):
    parser = argparse.ArgumentParser()
    parser.add_argument('--mem-limit-mb', type=int, required=True)
    args = parser.parse_args()
    with ExitStack() as libraries:
        nvidia = Path(sys.prefix) / 'Lib' / 'site-packages' / 'nvidia'
        for folder in nvidia.glob('*/bin'):
            libraries.enter_context(os.add_dll_directory(str(folder)))
        try:
            engine = build_cuda_ocr(args.mem_limit_mb)
            while (header := read_frame(source)) is not None:
                write_frame(destination, recognize(engine, source, header))
        except (EOFError, BrokenPipeError):
            return
        except Exception as error:
            write_frame(destination, {'ok': False, 'error': type(error).__name__})


if __name__ == '__main__':
    main(raw_in, raw_out)
