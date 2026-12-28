"""
Manages the main timeline
"""
from .source import *
from .source import _file_id
from .effects import *
from .effects import _hash_binding
from .cache import ChunkCache

import hashlib
import json
import os
import subprocess
import tempfile
from functools import lru_cache

import cv2
import moviepy
import numpy as np
from moviepy import AudioFileClip, CompositeAudioClip, VideoClip, ColorClip, CompositeVideoClip, VideoFileClip
from moviepy.config import FFMPEG_BINARY
from moviepy.video.io.ffmpeg_reader import ffmpeg_parse_infos

CHUNK_SECONDS = 2 #longest chunk
CHUNK_FOLDER = "chunk_cache"
CHUNK_KEEP = 4 #delete chunks which aren't used for this many renders

def _code_version():
    """Changes with anything that can make the same timeline render differently, so that chunks from older code aren't reused"""
    folder = os.path.dirname(os.path.abspath(__file__))
    code = [moviepy.__version__, cv2.__version__]
    for name in ("effects.py", "timeline.py"):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            code.append(f.read().split('\nif __name__ == "__main__":')[0]) #the demo doesn't matter
    return code

_CODE_VERSION = _code_version()

def _digest(value):
    """The same value always gives the same name"""
    def plain(v):
        if isinstance(v, (np.ndarray, np.generic)):
            return v.tolist()
        raise TypeError(f"_hash can't contain a {type(v).__name__}: {v!r}")

    return hashlib.sha256(json.dumps([_CODE_VERSION, value], default=plain).encode()).hexdigest()

def _hash_bindings(bindings, durations, *args):
    """List of the hash of each binding, or None if any of them has no hash"""
    hashes = [_hash_binding(binding, *args, duration) for binding, duration in zip(bindings, durations)]
    return None if None in hashes else hashes

def _to_frame(t, fps):
    """The frame closest to t seconds. Halfway always rounds up, even if t is slightly off"""
    return int(np.floor(t * fps + 0.5 + 1e-6))

class _VideoReader:
    """An open file is a running ffmpeg using a lot of memory. So only open it once a frame is needed, and close it when done"""
    def __init__(self, filepath):
        self.filepath = filepath
        self.file = None

    def get_frame(self, t):
        if self.file is None: #also opens it again if a frame is needed after closing
            self.file = VideoFileClip(self.filepath, audio=False)
        return self.file.get_frame(t)

    def close(self):
        if self.file is not None:
            self.file.close()
            self.file = None

class _LazyClip(VideoClip):
    """moviepy reads a frame after every change (trim, speed...) to find the new size, which opens the file. This only does so if the size is needed"""
    @property
    def size(self):
        if self._size is None:
            self._size = self.get_frame(0).shape[:2][::-1]
        return self._size

    @size.setter
    def size(self, size):
        self._size = size

    def with_updated_frame_function(self, frame_function):
        clip = self.copy()
        clip.frame_function = frame_function
        clip.size = None
        return clip

def _open_video(filepath):
    """Same as VideoFileClip, but lazy. Returns the clip and its reader"""
    infos = ffmpeg_parse_infos(filepath)
    reader = _VideoReader(filepath)
    clip = _LazyClip(duration=infos["video_duration"])
    clip.fps = infos["video_fps"]
    clip.size = None
    clip.frame_function = reader.get_frame
    return clip, reader

def _cover(frame, W, H):
    h, w = frame.shape[:2]
    scale = max(W / w, H / h)

    # crop the source to the target proportions
    cw, ch = min(w, max(1, round(W / scale))), min(h, max(1, round(H / scale)))
    x, y = (w - cw) // 2, (h - ch) // 2
    frame = frame[y:y + ch, x:x + cw]

    # then resize
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    return cv2.resize(frame, (W, H), interpolation=interp)


class AudioTimeline:
    def __init__(self, audio: AudioFile | AudioLink, start = 0, end = 0):
        """
        Holds an audio file in the timeline
        """
        self.audio = audio
        self.start = start
        self.end = end
        self.bindings = []
        self.clip = None
        self._durations = [] #of self.clip, before each binding
        self._reader = None #the open file

    def _build(self, preview=True):
        self.audio._download(not preview)
        self._close()
        self.clip = self._reader = AudioFileClip(self.audio.filepath)
        self._durations = []
        for binding in self.bindings:
            self._durations.append(self.clip.duration)
            binding._build(preview, self)
        self.clip = self.clip.subclipped(0, min(self.end - self.start, self.clip.duration)).with_start(self.start)

    def _close(self):
        if self._reader is not None:
            self._reader.close()

    def _hash(self):
        """Same hash = sounds the same. None if any binding has no hash. Must be built first"""
        bindings = _hash_bindings(self.bindings, self._durations, self)
        return None if bindings is None else [_file_id(self.audio.filepath), self.start, self.end, bindings]

    def bind(self, binding):
        self.bindings.append(binding)

    def __add__(self, other):
        self.bindings.append(other)
        return self


class VideoTimeline:
    def __init__(self, video: VideoLink | VideoFile, start = 0, end = 0, z = 0):
        """
        Holds a video file in the timeline
        - start: Time in the timeline when it should start
        - end: Time in the timeline when it should end
        - z: z-value (higher = in front)
        """
        self.video = video
        self.start = start
        self.end = end
        self.z = z
        self.bindings = []
        self.clip = None
        self._durations = [] #of self.clip, before each binding
        self._reader = None #the open file


    def _build(self, preview=True):
        self.video._download(not preview)
        self._close()
        self.clip, self._reader = _open_video(self.video.filepath)
        self._durations = []
        for binding in self.bindings:
            self._durations.append(self.clip.duration)
            binding._build(preview, self)

    def _close(self):
        if self._reader is not None:
            self._reader.close()

    def _frames(self, fps):
        """First and last (not included) frame in the timeline. Must be built first"""
        first = _to_frame(self.start, fps)
        length = int(np.ceil(self.clip.duration * fps - 1e-5)) #the clip may be shorter than its slot, e.g. after VideoTrim
        return first, min(first + length, _to_frame(self.end, fps))

    def _hash(self, ts):
        """Same hash = looks the same at each of ts (seconds since start). None if any binding has no hash. Must be built first"""
        bindings = _hash_bindings(self.bindings, self._durations, ts, self)
        return None if bindings is None else [_file_id(self.video.filepath), ts, bindings]

    def _get_frame(self, t, res):
        W,H = res
        rgb = self.clip.get_frame(t)
        hh,ww = rgb.shape[:2]
        frame = np.empty((hh,ww,4), dtype=np.uint8)
        frame[:,:,:3] = rgb
        frame[:,:,3] = 255

        for binding in self.bindings:
            frame = binding._get_frame(t, res, frame, self)

        return _cover(frame,W,H)

    def bind(self, binding):
        self.bindings.append(binding)

    def __add__(self, other):
        self.bindings.append(other)
        return self


class Timeline:
    def __init__(self, resolution = (1080,1080), preview_resolution = (480,480), fps = 60, preview_fps = 30):
        self.video_timeline = []
        self.audio_timeline = []
        self.resolution = resolution
        self.preview_resolution = preview_resolution
        self.fps = fps
        self.preview_fps = preview_fps
        self.filepath = None

        self.start = 0
        self.end = 0
        self.duration = 0
    
    def append_video(self, item):
        self.video_timeline.append(item)
        self.end = max(self.end, self.video_timeline[-1].end)
    
    def append_audio(self, item):
        self.audio_timeline.append(item)
        self.end = max(self.end, self.audio_timeline[-1].end)

    def _output(self, preview):
        return (self.preview_resolution, self.preview_fps) if preview else (self.resolution, self.fps)

    def _build(self, preview):
        for x in self.audio_timeline + self.video_timeline:
            x._build(preview)

    def _close(self):
        for x in self.audio_timeline + self.video_timeline:
            x._close()

    def _layers(self, fps):
        """List of (VideoTimeline, first frame, last frame (not included)), from back to front. Must be built first"""
        layers = [(vt, *vt._frames(fps)) for vt in sorted(self.video_timeline, key=lambda x:x.z)]
        return [(vt, first, last) for vt, first, last in layers if first < last]

    def _audio(self, start, end):
        """The audio from start to end, or None if there isn't any. Must be built first"""
        if not self.audio_timeline:
            return None
        audio = CompositeAudioClip([x.clip for x in self.audio_timeline])
        if start >= audio.duration:
            return None
        return audio.subclipped(start, min(end, audio.duration))

    def _chunks(self, fps):
        """
        List of (first frame, last frame (not included)), which cover the whole timeline. Must be built first
        Splits wherever a clip starts or ends, and every CHUNK_SECONDS within a clip. If clips overlap, the seconds are counted from the start of the one at the back
        """
        start, end = _to_frame(self.start, fps), _to_frame(self.end, fps)
        layers = self._layers(fps)
        step = max(1, _to_frame(CHUNK_SECONDS, fps))

        edges = {start, end}
        for _, first, last in layers:
            edges.update(x for x in (first, last) if start < x < end)
        edges = sorted(edges)

        splits = set(edges)
        for a, b in zip(edges, edges[1:]):
            origin = next((first for _, first, last in layers if first <= a < last), a)
            splits.update(range(a + (origin - a) % step, b, step))
        splits = sorted(splits)
        return list(zip(splits, splits[1:]))

    def _hash(self, first, last, res, fps):
        """Same hash = the frames from first to last (not included) look the same. None if any binding has no hash. Must be built first"""
        layers = []
        for vt, vt_first, vt_last in self._layers(fps):
            a, b = max(first, vt_first), min(last, vt_last)
            if a < b:
                layers.append([a - first, vt._hash([(i - vt_first) / fps for i in range(a, b)])])
        if any(layer is None for _, layer in layers):
            return None
        return _digest([res, fps, last - first, layers]) #nothing here depends on where the chunk is, so it can be moved

    def _complete_render(self, filepath, preview=True, start=0, end=None, is_chunk=False):
        """
        Renders everything from start to end (in seconds, None = until the end), without reusing anything
        - is_chunk: Used by render(), which has already built the timeline and adds the audio itself
        """
        (W, H), FPS = self._output(preview)
        end = self.end if end is None else end
        first, last = _to_frame(start, FPS), _to_frame(end, FPS)
        if first >= last:
            raise ValueError(f"Nothing to render from {start}s to {end}s")

        if not is_chunk:
            self._build(preview)

        # Half a frame is added or removed below so that all times are in the middle of a frame, and never round to the wrong one
        def create_clip(vt, vt_first, vt_last):
            a, b = max(first, vt_first), min(last, vt_last)

            @lru_cache(maxsize=1)
            def make_frame(i):
                frame = vt._get_frame(i / FPS, (W,H))
                if vt_first + i == vt_last - 1: #that was its last frame
                    vt._close()
                return frame

            def part(get, is_mask):
                clip = VideoClip(is_mask=is_mask, duration=(b - a) / FPS)
                clip.size = (W, H)
                clip.frame_function = lambda t: get(make_frame(int(t * FPS) + a - vt_first))
                return clip

            rgb = part(lambda frame: frame[:,:,:3], False)
            mask = part(lambda frame: frame[:,:,3]/255, True)
            return rgb.with_mask(mask).with_start((a - first - 0.5) / FPS)

        layers = [create_clip(*layer) for layer in self._layers(FPS) if layer[1] < last and layer[2] > first]

        bg = ColorClip((W,H), duration=(last - first + 0.5) / FPS)
        video = CompositeVideoClip([bg]+layers)
        if not is_chunk:
            video = video.with_audio(self._audio(start, end))

        # ffmpeg defaults to the colors of SD video without saying so, which players then show as HD
        colors = ["-vf", "scale=out_color_matrix=bt709:out_range=tv,setparams=color_primaries=bt709:color_trc=bt709", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
        try:
            video.write_videofile(filepath, fps=FPS, codec="libx264", audio_codec="aac", ffmpeg_params=colors, logger=None if is_chunk else "bar")
        finally:
            if not is_chunk:
                self._close()

    def render(self, filepath, preview=True):
        """
        Renders the timeline in chunks, reusing the ones that haven't changed since an earlier render
        - Chunks are stored in the folder chunk_cache, and deleted once they aren't used for a few renders
        - Chunks with a binding that has no _hash are always rendered again
        """
        try:
            self._render_chunks(filepath, preview)
        finally:
            self._close()

    def _render_chunks(self, filepath, preview):
        res, FPS = self._output(preview)
        self._build(preview)
        chunks = self._chunks(FPS)
        if not chunks:
            raise ValueError("The timeline is empty")

        cache = ChunkCache(CHUNK_FOLDER, CHUNK_KEEP)
        used = set()
        rendered = 0

        # Files are made in a temporary folder and then moved, so that the cache never has a half rendered one
        with tempfile.TemporaryDirectory(prefix="partial_", dir=cache.folder) as folder:
            def get_file(key, extension, create):
                """Finds the file in the cache, or creates it. Returns its path relative to folder, and if it was created"""
                name = f"{key}.{extension}"
                if key is not None and cache.has(name):
                    used.add(name)
                    return f"../{name}", False

                path = os.path.join(folder, f"{len(os.listdir(folder))}.{extension}")
                create(path)
                if key is None:
                    return os.path.basename(path), True
                os.replace(path, cache.path(name))
                used.add(name)
                return f"../{name}", True

            files = []
            for n, (first, last) in enumerate(chunks):
                start, end = first / FPS, last / FPS

                def create(path):
                    print(f"Rendering chunk {n + 1}/{len(chunks)}: {start:.2f}s - {end:.2f}s")
                    self._complete_render(filepath=path, preview=preview, start=start, end=end, is_chunk=True)

                file, created = get_file(self._hash(first, last, res, FPS), "mp4", create)
                files.append(file)
                rendered += created

            # The audio is quick, and joining pieces of it leaves gaps. So it is not split into chunks
            inputs = []
            audio = self._audio(self.start, self.end)
            if audio is not None:
                hashes = [x._hash() for x in self.audio_timeline]
                key = None if None in hashes else _digest([self.start, self.end, hashes])
                file, _ = get_file(key, "m4a", lambda path: audio.write_audiofile(path, fps=44100, nbytes=4, codec="aac", logger=None))
                inputs = ["-i", os.path.join(folder, file)]

            with open(os.path.join(folder, "chunks.txt"), "w") as f:
                # the length is given as files only store it in whole milliseconds, which adds up over many chunks
                f.writelines(f"file '{file}'\nduration {(last - first) / FPS:.6f}\n" for file, (first, last) in zip(files, chunks))
            subprocess.run(
                [FFMPEG_BINARY, "-v", "error", "-xerror", "-y", "-f", "concat", "-safe", "0", "-i", f.name, *inputs, "-c", "copy", os.path.abspath(filepath)],
                stdin=subprocess.DEVNULL, check=True,
            )

        cache.retire(used, preview)
        print(f"Saved {filepath}: rendered {rendered} chunks, reused {len(chunks) - rendered}")


if __name__ == "__main__":
    # Showcases every binding, one after another. P1.mp4 is ~1.5s long and song.wav is ~8s long
    tl = Timeline()

    # name, length in seconds, bindings, bindings for a second copy behind it (None = nothing behind)
    behind = [VideoZoom(-1, 1), VideoColor(saturation=0)]
    video_scenes = [
        ("Original", 1.5, [], None),
        ("VideoTrim", 0.75, [VideoTrim(0.5, -0.25)], None),
        ("VideoSpeed: reverse", 1.5, [VideoSpeed(-1)], None),
        ("VideoSpeed: 2x", 0.75, [VideoSpeed(2)], None),
        ("VideoSpeed: 0.5x", 3, [VideoSpeed(0.5)], None),
        ("VideoSpeed: freeze", 1, [VideoTrim(0.5), VideoSpeed(0)], None),
        ("VideoCrop", 1.5, [VideoCrop(lambda t: 0.15*t**2, lambda t: 0.15*t**2, lambda t: 1 - 0.15*t**2, lambda t: 1 - 0.15*t**2)], None),
        ("VideoCrop: fill, top left to bottom right", 1.5, [VideoCrop(lambda t: 0.2*t**2, lambda t: 0.2*t**2, lambda t: 0.5 + 0.2*t**2, lambda t: 0.5 + 0.2*t**2, fill=True)], None),
        ("VideoZoom: in", 1.5, [VideoZoom(lambda t: 1 + t**2)], None),
        ("VideoZoom: flips over as x goes -ve", 1.5, [VideoZoom(lambda t: 1 - t**2, 1)], None),
        ("VideoPosition: bottom left to top right", 1.5, [VideoZoom(0.5), VideoPosition(lambda t: 0.25*t**2 - 0.25, lambda t: 0.25 - 0.25*t**2)], None),
        ("VideoRotate: 90 clockwise", 1.5, [VideoRotate(90)], None),
        ("VideoRotate: full spin", 1.5, [VideoZoom(0.45), VideoRotate(lambda t: 160*t**2, expand=False)], None),
        ("VideoOpacity", 1.5, [VideoOpacity(lambda t: t**2 / 2.25)], behind),
        ("VideoFade", 1.5, [VideoFade(0.5, 0.5)], behind),
        ("VideoColor: brightness", 1.5, [VideoColor(brightness=lambda t: t**2)], None),
        ("VideoColor: contrast", 1.5, [VideoColor(contrast=lambda t: t**2)], None),
        ("VideoColor: saturation", 1.5, [VideoColor(saturation=lambda t: t**2)], None),
        ("VideoBlur", 1.5, [VideoBlur(lambda t: 0.02*t**2)], None),
        ("Everything together", 1.5, [
            VideoSpeed(-1),
            VideoCrop(0.1, 0.1, -0.1, -0.1),
            VideoColor(saturation=lambda t: 1 + t**2),
            VideoZoom(lambda t: 0.2 + 0.1*t**2),
            VideoRotate(lambda t: 160*t**2, expand=False),
            VideoPosition(lambda t: 0.25 - 0.2*t**2, -0.2),
            VideoOpacity(0.9),
            VideoFade(0.25, 0.25),
        ], [VideoBlur(lambda t: 0.02*t**2)]),
    ]

    audio_scenes = [
        ("Original", 3, []),
        ("AudioVolume", 3, [AudioVolume(lambda t: t**2 / 9)]),
        ("AudioTrim", 3, [AudioTrim(2, 5)]),
        ("AudioSpeed: 2x", 3, [AudioSpeed(2)]),
        ("AudioSpeed: 2x, pitch follows", 3, [AudioSpeed(2, keep_pitch=False)]),
        ("AudioSpeed: 0.5x", 3, [AudioSpeed(0.5)]),
        ("AudioSpeed: reverse", 3, [AudioSpeed(-1)]),
        ("AudioFade", 3, [AudioFade(1, 1)]),
        ("Everything together", 4, [AudioTrim(1, -1), AudioSpeed(-1.5), AudioVolume(lambda t: 1 - t**2 / 32), AudioFade(0.5, 1)]),
    ]

    start = 0
    for name, length, bindings, background in video_scenes:
        print(f"Video {start:5.2f}s - {start + length:5.2f}s  {name}")
        layers = [bindings] if background is None else [background, bindings]
        for z, layer in enumerate(layers):
            v = VideoTimeline(VideoFile("P1.mp4"), start=start, end=start + length, z=z)
            for binding in layer:
                v += binding
            tl.append_video(v)
        start += length

    start = 0
    for name, length, bindings in audio_scenes:
        print(f"Audio {start:5.2f}s - {start + length:5.2f}s  {name}")
        a = AudioTimeline(AudioFile("song.wav"), start=start, end=start + length)
        for binding in bindings:
            a += binding
        tl.append_audio(a)
        start += length

    tl.render("output.mp4")
