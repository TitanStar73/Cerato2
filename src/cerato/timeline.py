"""
Manages the main timeline
"""
from .source import *
from .effects import *

import numpy as np
import numpy as np
from moviepy import AudioFileClip, CompositeAudioClip, VideoClip, ColorClip, CompositeVideoClip, VideoFileClip
from functools import lru_cache
import cv2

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

    def _build(self, preview=True):
        self.audio._download(not preview)
        self.clip = AudioFileClip(self.audio.filepath)
        for binding in self.bindings:
            binding._build(preview, self)
        self.clip = self.clip.subclipped(0, min(self.end - self.start, self.clip.duration)).with_start(self.start)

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


    def _build(self, preview=True):
        self.video._download(not preview)
        self.clip = VideoFileClip(self.video.filepath,audio = False)
        for binding in self.bindings:
            binding._build(preview, self)

    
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

    def render(self, filepath, preview=True):
        W, H = self.preview_resolution if preview else self.resolution
        FPS = self.preview_fps if preview else self.fps
        DURATION = self.end - self.start

        for x in self.audio_timeline:
            x._build(preview)
        
        audio = CompositeAudioClip([x.clip for x in self.audio_timeline]) if self.audio_timeline else None


        for x in self.video_timeline:
            x._build(preview)

        def create_clip(vt):
            duration = min(vt.end - vt.start, vt.clip.duration) #the clip may be shorter than its slot, e.g. after VideoTrim

            @lru_cache(maxsize=1)
            def make_frame(t):
                return vt._get_frame(t, (W,H))

            rgb = VideoClip(lambda t: make_frame(t)[:,:,:3], duration=duration)
            mask = VideoClip(lambda t: make_frame(t)[:,:,3]/255, is_mask=True, duration=duration)
            return rgb.with_mask(mask).with_start(vt.start)

        layers = [create_clip(vt) for vt in sorted(self.video_timeline, key=lambda x:x.z)]

        bg = ColorClip((W,H), duration=DURATION)
        video = CompositeVideoClip([bg]+layers).with_audio(audio)
        video.write_videofile(filepath, fps=FPS, codec="libx264", audio_codec="aac")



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
