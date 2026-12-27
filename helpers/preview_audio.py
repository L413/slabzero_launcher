import av


def decode_audio(container, stream, duration, mixer_format, stopped):
    rate, sample_format, channels = mixer_format
    if sample_format != -16 or channels not in (1, 2):
        raise ValueError("Preview audio requires a signed 16-bit mono or stereo mixer")
    if stream.codec_context is None:
        raise ValueError("MP4 audio codec is unsupported")
    layout = "mono" if channels == 1 else "stereo"
    resampler = av.AudioResampler(format="s16", layout=layout, rate=rate)
    sample_bytes = channels * 2
    limit = round(duration * rate) * sample_bytes
    data = bytearray()

    def append_frames(frames):
        for frame in frames:
            remaining = limit - len(data)
            if remaining <= 0:
                break
            data.extend(bytes(frame.planes[0])[:min(remaining, frame.samples * sample_bytes)])

    for frame in container.decode(stream):
        if stopped.is_set():
            return None
        append_frames(resampler.resample(frame))
        if len(data) >= limit:
            break
    if len(data) < limit:
        append_frames(resampler.resample(None))
    if not data:
        raise ValueError("MP4 contains no decodable audio")
    data.extend(bytes(limit - len(data)))
    return data
